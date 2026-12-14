//! Resolve the interpreter used for `{python}` in engine commands.
//!
//! Order (mirrors the sidecar's toolchain rules): `AUTOTEST_PYTHON`, the
//! project's `.venv/venv/env`, the engine's `.venv`, then `python` on `PATH`.
//! An explicit project-level choice (the desktop "项目配置" page) will plug in
//! here once project configuration moves to the host.

use std::path::{Path, PathBuf};

use super::appdata::expand_user;

/// Resolve the interpreter for `project_root`/`engine_root`, if any exists.
pub fn resolve_python(project_root: &Path, engine_root: Option<&Path>) -> Option<PathBuf> {
    if let Ok(raw) = std::env::var("AUTOTEST_PYTHON") {
        if !raw.trim().is_empty() {
            let candidate = expand_user(&raw);
            if candidate.is_file() {
                return Some(candidate);
            }
        }
    }

    for base in [Some(project_root), engine_root].into_iter().flatten() {
        for directory in [".venv", "venv", "env"] {
            if let Some(candidate) = venv_python(&base.join(directory)) {
                return Some(candidate);
            }
        }
    }

    which("python")
}

fn venv_python(directory: &Path) -> Option<PathBuf> {
    #[cfg(windows)]
    let candidate = directory.join("Scripts").join("python.exe");
    #[cfg(not(windows))]
    let candidate = directory.join("bin").join("python");
    candidate.is_file().then_some(candidate)
}

/// Find an executable on `PATH` (Windows also tries the `.exe` suffix).
fn which(name: &str) -> Option<PathBuf> {
    let path = std::env::var_os("PATH")?;
    for directory in std::env::split_paths(&path) {
        let candidate = directory.join(name);
        if candidate.is_file() {
            return Some(candidate);
        }
        #[cfg(windows)]
        {
            let with_suffix = directory.join(format!("{name}.exe"));
            if with_suffix.is_file() {
                return Some(with_suffix);
            }
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_project_virtualenv_wins_over_the_engine() {
        let base = std::env::temp_dir().join(format!(
            "autotest-host-python-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|duration| duration.as_nanos())
                .unwrap_or(0)
        ));
        let project = base.join("project");
        let engine = base.join("engine");
        let venv = project.join(".venv");
        std::fs::create_dir_all(&venv).expect("venv");
        #[cfg(windows)]
        let exe = venv.join("Scripts").join("python.exe");
        #[cfg(not(windows))]
        let exe = venv.join("bin").join("python");
        std::fs::create_dir_all(exe.parent().expect("parent")).expect("bin");
        std::fs::write(&exe, b"#!fake").expect("fake python");
        let resolved = resolve_python(&project, Some(&engine)).expect("project venv");
        assert_eq!(resolved, exe);
        let _ = std::fs::remove_dir_all(&base);
    }
}
