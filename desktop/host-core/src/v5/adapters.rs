//! Host-owned runner files released into the V5 state directory.
//!
//! These are application code, not engine packages. They are written under
//! `adapters/pytest/<version>` and loaded by absolute path, so a project cannot
//! shadow the plugin modules through its own files.

use std::fs;
use std::path::{Path, PathBuf};

use crate::error::HostError;
use super::state::V5State;

pub const ADAPTER_VERSION: &str = "v5-pytest-6";
const RUNNER: &str = include_str!("adapters/pytest/pytest_runner.py");
const BUILTIN_PLUGIN: &str = include_str!("adapters/pytest/pytest_builtin_plugin.py");
const RESOLVE_PLUGIN: &str = include_str!("adapters/pytest/pytest_resolve_plugin.py");
const EVENT_PLUGIN: &str = include_str!("adapters/pytest/pytest_event_plugin.py");
const ANALYZE_SCRIPT: &str = include_str!("adapters/pytest/pytest_analyze.py");
const VALIDATE_SCRIPT: &str = include_str!("adapters/pytest/pytest_validate.py");
const SUPERVISOR_SCRIPT: &str = include_str!("adapters/pytest/pytest_supervisor.py");
const SEMANTIC_FILES: &[(&str, &str)] = &[
    ("semantic/__init__.py", include_str!("adapters/pytest/semantic/__init__.py")),
    ("semantic/cache.py", include_str!("adapters/pytest/semantic/cache.py")),
    ("semantic/cases.py", include_str!("adapters/pytest/semantic/cases.py")),
    ("semantic/data.py", include_str!("adapters/pytest/semantic/data.py")),
    ("semantic/model.py", include_str!("adapters/pytest/semantic/model.py")),
    ("semantic/yaml_min.py", include_str!("adapters/pytest/semantic/yaml_min.py")),
];

#[derive(Debug, Clone)]
pub struct PytestAdapterFiles {
    pub directory: PathBuf,
    pub runner: PathBuf,
    pub builtin_plugin: PathBuf,
    pub resolve_plugin: PathBuf,
    pub event_plugin: PathBuf,
    pub analyze_script: PathBuf,
    pub validate_script: PathBuf,
    pub supervisor_script: PathBuf,
}

pub fn ensure_pytest(state: &V5State) -> Result<PytestAdapterFiles, HostError> {
    let directory = state
        .root()
        .join("adapters")
        .join("pytest")
        .join(ADAPTER_VERSION);
    fs::create_dir_all(&directory).map_err(|error| {
        HostError::new(
            "E_V5_STATE",
            format!("无法释放 pytest 适配器：{error}"),
        )
    })?;
    let runner = directory.join("pytest_runner.py");
    let builtin_plugin = directory.join("pytest_builtin_plugin.py");
    let resolve_plugin = directory.join("pytest_resolve_plugin.py");
    let event_plugin = directory.join("pytest_event_plugin.py");
    let analyze_script = directory.join("pytest_analyze.py");
    let validate_script = directory.join("pytest_validate.py");
    let supervisor_script = directory.join("pytest_supervisor.py");
    write_if_changed(&runner, RUNNER)?;
    write_if_changed(&builtin_plugin, BUILTIN_PLUGIN)?;
    write_if_changed(&resolve_plugin, RESOLVE_PLUGIN)?;
    write_if_changed(&event_plugin, EVENT_PLUGIN)?;
    write_if_changed(&analyze_script, ANALYZE_SCRIPT)?;
    write_if_changed(&validate_script, VALIDATE_SCRIPT)?;
    write_if_changed(&supervisor_script, SUPERVISOR_SCRIPT)?;
    let semantic_dir = directory.join("semantic");
    fs::create_dir_all(&semantic_dir).map_err(|error| {
        HostError::new(
            "E_V5_STATE",
            format!("无法创建 semantic 适配器目录：{error}"),
        )
    })?;
    for (relative, content) in SEMANTIC_FILES {
        write_if_changed(&directory.join(relative), content)?;
    }
    prune_old_versions(state, &directory);
    Ok(PytestAdapterFiles {
        directory,
        runner,
        builtin_plugin,
        resolve_plugin,
        event_plugin,
        analyze_script,
        validate_script,
        supervisor_script,
    })
}

/// Remove adapter releases older than `ADAPTER_VERSION`.
///
/// The host embeds and releases its own adapter files; an old version directory
/// is dead weight and can only cause confusion when debugging. Only directories
/// matching the adapter naming scheme are touched; failures are ignored because
/// cleanup must never block a run.
fn prune_old_versions(state: &V5State, current: &Path) {
    let base = state.root().join("adapters").join("pytest");
    let Ok(entries) = fs::read_dir(&base) else {
        return;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        if path == current || !path.is_dir() {
            continue;
        }
        let Some(name) = path.file_name().and_then(|value| value.to_str()) else {
            continue;
        };
        if name.starts_with("v5-pytest-") {
            let _ = fs::remove_dir_all(&path);
        }
    }
}

fn write_if_changed(path: &Path, content: &str) -> Result<(), HostError> {
    if fs::read(path).ok().as_deref() == Some(content.as_bytes()) {
        return Ok(());
    }
    crate::fs::atomic_write(path, content.as_bytes()).map_err(|error| {
        HostError::new(
            "E_V5_STATE",
            format!("无法写入适配器文件 {}：{error}", path.display()),
        )
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicU64, Ordering};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_dir(label: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!(
            "autotest-v5-adapters-{label}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::SeqCst)
        ));
        fs::create_dir_all(&path).expect("temp dir");
        path
    }

    #[test]
    fn adapter_release_contains_the_builtin_plugin() {
        let root = temp_dir("release");
        let state = V5State::new(&root);
        let files = ensure_pytest(&state).expect("ensure");
        assert_eq!(ADAPTER_VERSION, "v5-pytest-6");
        assert!(files.builtin_plugin.is_file());
        let plugin = fs::read_to_string(&files.builtin_plugin).expect("plugin");
        assert!(plugin.contains("pytest_generate_tests"));
        assert!(plugin.contains("yaml_data"));
        assert!(files.runner.is_file());
        let runner = fs::read_to_string(&files.runner).expect("runner");
        assert!(runner.contains("AUTOTEST_V5_BUILTIN_PLUGIN"));
        let _ = fs::remove_dir_all(&root);
    }
}
