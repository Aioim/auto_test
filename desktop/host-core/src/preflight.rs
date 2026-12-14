//! Runtime tool preflight (`runtime.tools`).
//!
//! The manifest declares tools with a `probe` argv and an optional
//! `minVersion`. A missing or too-old tool is `E_TOOLCHAIN` before any process
//! is started, matching the Python sidecar's `engines/preflight.py`.

use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

use serde_json::{json, Value};

use super::manifest::EngineManifest;

#[derive(Debug, Clone)]
pub struct ToolCheck {
    pub name: String,
    pub ok: bool,
    pub message: String,
    pub detail: Option<String>,
    pub version: Option<String>,
}

impl ToolCheck {
    /// Shape used in the `E_TOOLCHAIN` `detail[]` array.
    pub fn as_value(&self) -> Value {
        json!({
            "name": format!("tool:{}", self.name),
            "ok": self.ok,
            "message": self.message,
            "detail": self.detail,
        })
    }
}

fn which(name: &str) -> Option<PathBuf> {
    if name.trim().is_empty() {
        return None;
    }
    let path = Path::new(name);
    if path.is_absolute() || name.contains('/') || name.contains('\\') {
        if path.is_file() {
            return Some(
                crate::paths::canonicalize_lenient(path).unwrap_or_else(|_| path.to_path_buf()),
            );
        }
    }
    let Some(path_env) = std::env::var_os("PATH") else {
        return None;
    };
    for directory in std::env::split_paths(&path_env) {
        let candidate = directory.join(name);
        if candidate.is_file() {
            return Some(crate::paths::canonicalize_lenient(&candidate).unwrap_or(candidate));
        }
        #[cfg(windows)]
        {
            for suffix in crate::run::pathext() {
                let candidate = directory.join(format!("{name}{suffix}"));
                if candidate.is_file() {
                    return Some(
                        crate::paths::canonicalize_lenient(&candidate).unwrap_or(candidate),
                    );
                }
            }
        }
    }
    None
}

fn parse_version(text: &str) -> Option<String> {
    let chars: Vec<char> = text.chars().collect();
    let mut index = 0;
    while index < chars.len() {
        if !chars[index].is_ascii_digit() {
            index += 1;
            continue;
        }
        let start = index;
        while index < chars.len() && chars[index].is_ascii_digit() {
            index += 1;
        }
        let major: String = chars[start..index].iter().collect();
        let mut minor = "0".to_string();
        if index + 1 < chars.len() && chars[index] == '.' && chars[index + 1].is_ascii_digit() {
            index += 1;
            let minor_start = index;
            while index < chars.len() && chars[index].is_ascii_digit() {
                index += 1;
            }
            minor = chars[minor_start..index].iter().collect();
        }
        return Some(format!("{major}.{minor}"));
    }
    None
}

fn version_tuple(value: &str) -> (u64, u64) {
    let mut parts = value.split('.');
    let major = parts.next().and_then(|part| part.parse().ok()).unwrap_or(0);
    let minor = parts.next().and_then(|part| part.parse().ok()).unwrap_or(0);
    (major, minor)
}

fn check_one(tool: &super::manifest::ToolProbe, python: &str, timeout: Duration) -> ToolCheck {
    if tool.probe.is_empty() {
        return ToolCheck {
            name: tool.name.clone(),
            ok: false,
            message: format!("{} 没有 probe", tool.name),
            detail: Some("probe 为空".to_string()),
            version: None,
        };
    }
    let probe: Vec<String> = tool
        .probe
        .iter()
        .map(|item| item.replace("{python}", python))
        .collect();
    let Some(found) = which(&probe[0]) else {
        let message = if Path::new(&probe[0]).is_absolute() {
            format!("{} 解释器路径不存在", tool.name)
        } else {
            format!("缺少 {}（不在 PATH 中）", tool.name)
        };
        return ToolCheck {
            name: tool.name.clone(),
            ok: false,
            message,
            detail: Some(probe[0].clone()),
            version: None,
        };
    };

    let mut command = Command::new(&found);
    command
        .args(&probe[1..])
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
            return ToolCheck {
                name: tool.name.clone(),
                ok: false,
                message: format!("{} 无法执行", tool.name),
                detail: Some(error.to_string()),
                version: None,
            };
        }
    };
    let started = Instant::now();
    let timed_out = loop {
        match child.try_wait() {
            Ok(Some(_)) => break false,
            Ok(None) => {
                if started.elapsed() >= timeout {
                    break true;
                }
                std::thread::sleep(Duration::from_millis(20));
            }
            Err(_) => break false,
        }
    };
    if timed_out {
        crate::run::kill_tree(child.id());
        let _ = child.wait();
        return ToolCheck {
            name: tool.name.clone(),
            ok: false,
            message: format!("{} 探针超时", tool.name),
            detail: Some(found.to_string_lossy().into_owned()),
            version: None,
        };
    }
    let output = match child.wait_with_output() {
        Ok(output) => output,
        Err(error) => {
            return ToolCheck {
                name: tool.name.clone(),
                ok: false,
                message: format!("{} 无法执行", tool.name),
                detail: Some(error.to_string()),
                version: None,
            };
        }
    };
    let text = format!(
        "{}\n{}",
        String::from_utf8_lossy(&output.stdout),
        String::from_utf8_lossy(&output.stderr)
    );
    let code = output.status.code();
    if !matches!(code, Some(0) | Some(1)) {
        return ToolCheck {
            name: tool.name.clone(),
            ok: false,
            message: format!(
                "{} 探针退出码 {}",
                tool.name,
                code.map(|value| value.to_string())
                    .unwrap_or_else(|| "signal".to_string())
            ),
            detail: Some(text.trim().chars().take(500).collect()),
            version: None,
        };
    }
    let version = parse_version(&text);
    if let Some(required) = tool.min_version.as_deref() {
        let Some(actual) = version.as_deref() else {
            return ToolCheck {
                name: tool.name.clone(),
                ok: false,
                message: format!("{} 版本无法识别（要求 ≥ {required}）", tool.name),
                detail: Some(text.trim().chars().take(500).collect()),
                version: None,
            };
        };
        if version_tuple(actual) < version_tuple(required) {
            return ToolCheck {
                name: tool.name.clone(),
                ok: false,
                message: format!("{} {actual} < {required}", tool.name),
                detail: Some(found.to_string_lossy().into_owned()),
                version: Some(actual.to_string()),
            };
        }
    }
    ToolCheck {
        name: tool.name.clone(),
        ok: true,
        message: format!("{} {}", tool.name, version.as_deref().unwrap_or(""))
            .trim()
            .to_string(),
        detail: Some(found.to_string_lossy().into_owned()),
        version,
    }
}

/// Probe every declared tool; `{python}` is resolved before the probe runs.
pub fn check_tools(manifest: &EngineManifest, python: &str, timeout: Duration) -> Vec<ToolCheck> {
    manifest
        .runtime
        .tools
        .iter()
        .map(|tool| check_one(tool, python, timeout))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn manifest(tools: &str) -> EngineManifest {
        let text = format!(
            r#"schemaVersion: 2
id: "preflight-demo"
kind: "installed"
protocol: "2.1"
language: {{ id: "python", extensions: [".py"] }}
runtime:
  kind: "python"
  tools:
{tools}
execution:
  mode: "command"
  argv: ["{{python}}", "-c", "print(1)"]
authoring:
  roots:
    - rootKind: "testCase"
"#
        );
        crate::manifest::parse_manifest_text(&text, Path::new("autotest.engine.yaml"))
            .expect("manifest")
    }

    #[test]
    fn a_passing_probe_reports_its_version() {
        let manifest = manifest(
            r#"    - name: "python"
      probe: ["{python}", "-c", "print('9.9.1')"]
      minVersion: "3.0"
"#,
        );
        let checks = check_tools(&manifest, "python", Duration::from_secs(8));
        assert_eq!(checks.len(), 1);
        assert!(checks[0].ok, "{}", checks[0].message);
        assert_eq!(checks[0].version.as_deref(), Some("9.9"));
    }

    #[test]
    fn a_failing_probe_is_reported() {
        let manifest = manifest(
            r#"    - name: "python"
      probe: ["{python}", "-c", "import sys; sys.exit(2)"]
"#,
        );
        let checks = check_tools(&manifest, "python", Duration::from_secs(8));
        assert!(!checks[0].ok);
        assert!(
            checks[0].message.contains("退出码 2"),
            "{}",
            checks[0].message
        );
    }

    #[test]
    fn an_old_or_unparseable_version_fails_the_minimum() {
        let manifest = manifest(
            r#"    - name: "python"
      probe: ["{python}", "-c", "print('2.7')"]
      minVersion: "3.10"
"#,
        );
        let checks = check_tools(&manifest, "python", Duration::from_secs(8));
        assert!(!checks[0].ok);
        assert!(
            checks[0].message.contains("2.7 < 3.10"),
            "{}",
            checks[0].message
        );
    }
}
