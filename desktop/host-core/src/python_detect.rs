//! Probe candidate Python interpreters for a project.
//!
//! Mirrors the sidecar's `detect_project_python`: candidate order is configured
//! override → `AUTOTEST_PYTHON` → project venvs → engine venv → current/PATH.
//! Each candidate is probed with a short script that prints its version and
//! whether pytest is importable.

use std::collections::HashSet;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

use serde_json::{json, Value};

const PROBE: &str = "import sys, importlib.util as u; print(sys.version.split()[0]); print(__import__('pytest').__version__ if u.find_spec('pytest') else '-')";
const PROBE_TIMEOUT: Duration = Duration::from_secs(4);
const VENV_DIRS: [&str; 3] = [".venv", "venv", "env"];

struct Candidate {
    path: PathBuf,
    source: &'static str,
}

fn venv_python(base: &Path, name: &str) -> Option<PathBuf> {
    #[cfg(windows)]
    let candidate = base.join(name).join("Scripts").join("python.exe");
    #[cfg(not(windows))]
    let candidate = base.join(name).join("bin").join("python");
    candidate.is_file().then_some(candidate)
}

fn which_python() -> Option<PathBuf> {
    let names: [&str; 2] = if cfg!(windows) {
        ["python", "py"]
    } else {
        ["python3", "python"]
    };
    let path = std::env::var_os("PATH")?;
    for name in names {
        for directory in std::env::split_paths(&path) {
            let candidate = directory.join(name);
            if candidate.is_file() {
                return Some(candidate);
            }
            #[cfg(windows)]
            {
                let with_exe = directory.join(format!("{name}.exe"));
                if with_exe.is_file() {
                    return Some(with_exe);
                }
            }
        }
    }
    None
}

fn candidates(
    project_root: &Path,
    engine_root: Option<&Path>,
    configured: Option<&str>,
) -> Vec<Candidate> {
    let mut found = Vec::new();
    if let Some(configured) = configured.filter(|value| !value.trim().is_empty()) {
        found.push(Candidate {
            path: PathBuf::from(configured),
            source: "项目配置",
        });
    }
    if let Ok(explicit) = std::env::var("AUTOTEST_PYTHON") {
        if !explicit.trim().is_empty() {
            found.push(Candidate {
                path: PathBuf::from(explicit),
                source: "AUTOTEST_PYTHON",
            });
        }
    }
    for name in VENV_DIRS {
        if let Some(path) = venv_python(project_root, name) {
            found.push(Candidate {
                path,
                source: match name {
                    ".venv" => "项目 .venv",
                    "venv" => "项目 venv",
                    _ => "项目 env",
                },
            });
        }
    }
    if let Some(engine_root) = engine_root.filter(|root| *root != project_root) {
        for name in VENV_DIRS {
            if let Some(path) = venv_python(engine_root, name) {
                found.push(Candidate {
                    path,
                    source: match name {
                        ".venv" => "引擎 .venv",
                        "venv" => "引擎 venv",
                        _ => "引擎 env",
                    },
                });
            }
        }
    }
    if let Some(path) = which_python() {
        found.push(Candidate {
            path: path.clone(),
            source: "当前解释器",
        });
        found.push(Candidate {
            path,
            source: "PATH",
        });
    }
    let mut seen = HashSet::new();
    found
        .into_iter()
        .filter(|candidate| {
            let key = candidate.path.to_string_lossy().to_lowercase();
            seen.insert(key)
        })
        .collect()
}

fn probe(candidate: &Candidate) -> Value {
    let mut command = Command::new(&candidate.path);
    command
        .args(["-c", PROBE])
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0800_0000);
    }
    let mut child = match command.spawn() {
        Ok(child) => child,
        Err(error) => {
            return json!({
                "path": candidate.path.to_string_lossy(),
                "ok": false,
                "version": null,
                "pytest": null,
                "error": error.to_string(),
                "source": candidate.source,
            });
        }
    };
    let started = Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(_)) => break,
            Ok(None) => {
                if started.elapsed() >= PROBE_TIMEOUT {
                    crate::run::kill_tree(child.id());
                    let _ = child.wait();
                    return json!({
                        "path": candidate.path.to_string_lossy(),
                        "ok": false,
                        "version": null,
                        "pytest": null,
                        "error": "探针超时",
                        "source": candidate.source,
                    });
                }
                std::thread::sleep(Duration::from_millis(20));
            }
            Err(error) => {
                return json!({
                    "path": candidate.path.to_string_lossy(),
                    "ok": false,
                    "version": null,
                    "pytest": null,
                    "error": error.to_string(),
                    "source": candidate.source,
                });
            }
        }
    }
    let output = match child.wait_with_output() {
        Ok(output) => output,
        Err(error) => {
            return json!({
                "path": candidate.path.to_string_lossy(),
                "ok": false,
                "version": null,
                "pytest": null,
                "error": error.to_string(),
                "source": candidate.source,
            });
        }
    };
    let text = String::from_utf8_lossy(&output.stdout);
    let lines: Vec<&str> = text
        .lines()
        .map(str::trim)
        .filter(|line| !line.is_empty())
        .collect();
    let version = lines.first().map(|line| line.to_string());
    let pytest = lines
        .get(1)
        .filter(|line| **line != "-")
        .map(|line| line.to_string());
    let ok = output.status.success() && version.is_some();
    json!({
        "path": candidate.path.to_string_lossy(),
        "ok": ok,
        "version": version,
        "pytest": pytest,
        "error": if ok {
            Value::Null
        } else {
            json!(String::from_utf8_lossy(&output.stderr).trim())
        },
        "source": candidate.source,
    })
}

/// `{configured, effective, candidates}` for one project.
pub fn detect(project_root: &Path, engine_root: Option<&Path>, configured: Option<&str>) -> Value {
    let found = candidates(project_root, engine_root, configured);
    let effective = found
        .first()
        .map(|candidate| candidate.path.to_string_lossy().into_owned())
        .or_else(|| configured.map(str::to_string))
        .unwrap_or_else(|| "python".to_string());
    let probes: Vec<Value> = found.iter().map(probe).collect();
    json!({
        "configured": configured,
        "effective": effective,
        "candidates": probes,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn probes_the_path_python() {
        let result = detect(Path::new("."), None, None);
        let candidates = result["candidates"].as_array().expect("candidates");
        assert!(!candidates.is_empty());
        assert!(candidates.iter().any(|candidate| candidate["ok"] == true));
    }
}
