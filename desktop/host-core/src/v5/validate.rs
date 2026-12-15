//! V5 editor-buffer syntax validation.
//!
//! Python buffers are compiled but never imported or executed. YAML uses the
//! same pinned provider as semantic analysis; JSON uses the stdlib parser.
//! The selected project runtime is used so Python-version-specific syntax is
//! checked against the runtime that will actually run the tests.

use std::fs;
use std::path::Path;
use std::time::Duration;

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use crate::error::HostError;
use crate::textio;
use crate::time::{now_iso8601, now_iso8601_ms};
use super::adapters;
use super::fileops;
use super::model::Workspace;
use super::process::{run_with_timeout, supervisor_command};
use super::runtime;
use super::semantic;
use super::state::V5State;

pub const VALIDATION_SCHEMA_VERSION: u32 = 1;
const VALIDATION_TIMEOUT: Duration = Duration::from_secs(30);

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct FileValidationDiagnostic {
    #[serde(default)]
    pub line: u32,
    #[serde(default)]
    pub column: u32,
    #[serde(default)]
    pub severity: String,
    #[serde(default)]
    pub code: String,
    #[serde(default)]
    pub message: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct FileValidation {
    pub schema_version: u32,
    pub path: String,
    pub kind: String,
    pub version: String,
    pub diagnostics: Vec<FileValidationDiagnostic>,
    pub checked_at: String,
}

fn kind_of(path: &str) -> &'static str {
    let lower = path.to_ascii_lowercase();
    if lower.ends_with(".py") {
        "python"
    } else if lower.ends_with(".yaml") || lower.ends_with(".yml") {
        "yaml"
    } else if lower.ends_with(".json") {
        "json"
    } else {
        "text"
    }
}

fn display_path(path: &Path) -> String {
    path.to_string_lossy().replace('\\', "/")
}

/// Validate an in-memory text buffer for `path` without requiring the file to
/// exist on disk. Python is only compiled, never imported or executed.
pub fn validate_text(
    state: &V5State,
    workspace: &Workspace,
    scope_id: &str,
    path: &str,
    text: &str,
) -> Result<FileValidation, HostError> {
    let (_, scope) = workspace.find_scope(scope_id).ok_or_else(|| {
        HostError::new(
            "E_V5_SCOPE_NOT_FOUND",
            format!("测试作用域 {scope_id} 不在当前工作区模型中，请重新扫描。"),
        )
    })?;
    let normalized = fileops::normalize_relative(path)?;
    if text.len() > fileops::MAX_SOURCE_BYTES {
        return Err(HostError::new(
            "E_V5_FILE_TOO_LARGE",
            format!(
                "待校验文本超过 V5 上限（{} 字节）：{}",
                fileops::MAX_SOURCE_BYTES, normalized
            ),
        ));
    }
    let kind = kind_of(&normalized);
    let version = textio::text_version(&textio::normalize_newlines(text));
    if kind == "text" {
        return Ok(FileValidation {
            schema_version: VALIDATION_SCHEMA_VERSION,
            path: normalized,
            kind: kind.to_string(),
            version,
            diagnostics: Vec::new(),
            checked_at: now_iso8601(),
        });
    }
    let runtime_report = runtime::detect_python(
        state,
        workspace,
        &scope.component_id,
        &scope.root,
    )?;
    if !runtime_report.is_ready() {
        return Err(HostError::new(
            "E_V5_RUNTIME",
            runtime_report
                .message
                .unwrap_or_else(|| "没有可用于语法校验的 Python/pytest 运行时。".into()),
        ));
    }
    let runtime = runtime_report.selected.clone().expect("ready runtime");
    let adapter_files = adapters::ensure_pytest(state)?;
    let directory = state
        .scope_dir(&workspace.id, &scope_id)
        .join("validate");
    fs::create_dir_all(&directory).map_err(|error| {
        HostError::new(
            "E_V5_STATE",
            format!("无法创建校验状态目录：{error}"),
        )
    })?;
    let config_path = directory.join("validate-config.json");
    let output = directory.join("validation.json");
    let config = json!({
        "projectRoot": workspace.root,
        "path": normalized.clone(),
        "kind": kind,
        "text": text,
        "output": display_path(&output),
    });
    state.write_json(&config_path, &config)?;
    let mut command = supervisor_command(
        Path::new(&runtime.path),
        adapter_files.supervisor_script.as_path(),
    );
    command
        .arg("--")
        .arg(&runtime.path)
        .arg(&adapter_files.validate_script)
        .arg(&config_path)
        .current_dir(Path::new(&workspace.root));
    semantic::configure_environment(&mut command, state, workspace, scope, &runtime);
    let process = run_with_timeout(&mut command, VALIDATION_TIMEOUT).map_err(|error| {
        HostError::new("E_V5_VALIDATE", error)
    })?;
    if process.timed_out {
        return Err(HostError::new(
            "E_V5_VALIDATE_TIMEOUT",
            format!(
                "语法校验超过 {} 秒上限，已终止。",
                VALIDATION_TIMEOUT.as_secs()
            ),
        ));
    }
    if !process.success {
        let text = if process.stderr.trim().is_empty() {
            process.stdout.trim()
        } else {
            process.stderr.trim()
        };
        let mut lines: Vec<&str> = text.lines().rev().take(20).collect();
        lines.reverse();
        return Err(HostError::new(
            "E_V5_VALIDATE",
            format!("语法校验失败（退出码 {:?}）。", process.code),
        )
        .with_detail(lines.join("\n")));
    }
    let raw = fs::read_to_string(&output).map_err(|error| {
        HostError::new(
            "E_V5_VALIDATE",
            format!("语法校验没有产生结果文件：{error}"),
        )
    })?;
    let value: Value = serde_json::from_str(&raw).map_err(|error| {
        HostError::new(
            "E_V5_VALIDATE",
            format!("语法校验结果无法解析：{error}"),
        )
    })?;
    let schema = value
        .get("schemaVersion")
        .and_then(Value::as_u64)
        .unwrap_or(0);
    if schema != VALIDATION_SCHEMA_VERSION as u64 {
        return Err(HostError::new(
            "E_V5_VALIDATE",
            format!(
                "校验结果 schemaVersion 为 {schema}，当前只支持 {}。",
                VALIDATION_SCHEMA_VERSION
            ),
        ));
    }
    let diagnostics = value
        .get("diagnostics")
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter_map(|item| {
                    Some(FileValidationDiagnostic {
                        line: item.get("line")?.as_u64().unwrap_or(0) as u32,
                        column: item.get("column")?.as_u64().unwrap_or(0) as u32,
                        severity: item
                            .get("severity")?
                            .as_str()
                            .unwrap_or("error")
                            .to_string(),
                        code: item.get("code")?.as_str().unwrap_or("").to_string(),
                        message: item.get("message")?.as_str().unwrap_or("").to_string(),
                    })
                })
                .collect()
        })
        .unwrap_or_default();
    Ok(FileValidation {
        schema_version: VALIDATION_SCHEMA_VERSION,
        path: normalized,
        kind: value
            .get("kind")
            .and_then(Value::as_str)
            .unwrap_or(kind)
            .to_string(),
        version,
        diagnostics,
        checked_at: now_iso8601_ms(),
    })
}

pub fn validate_file(
    state: &V5State,
    workspace: &Workspace,
    scope_id: &str,
    path: &str,
    text_override: Option<&str>,
) -> Result<FileValidation, HostError> {
    let current = fileops::read_file(workspace, scope_id, path)?;
    let text = text_override.unwrap_or(&current.text);
    validate_text(state, workspace, scope_id, &current.path, text)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::v5::model::{
        Component, GitKind, ItemStatus, Role, TestScope, Workspace, SCANNER_VERSION,
    };
    use crate::v5::runtime;
    use std::path::PathBuf;
    use std::sync::atomic::{AtomicU64, Ordering};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_dir(label: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!(
            "autotest-v5-validate-{label}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::SeqCst)
        ));
        fs::create_dir_all(&path).expect("temp dir");
        path
    }

    fn write(root: &Path, relative: &str, text: &str) {
        let path = root.join(relative);
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent).expect("parent");
        }
        fs::write(path, text).expect("write");
    }

    fn usable_python() -> Option<PathBuf> {
        let manifest = Path::new(env!("CARGO_MANIFEST_DIR"));
        #[cfg(windows)]
        let candidate = manifest.join("..").join("..").join(".venv").join("Scripts").join("python.exe");
        #[cfg(not(windows))]
        let candidate = manifest.join("..").join("..").join(".venv").join("bin").join("python");
        candidate
            .is_file()
            .then(|| candidate.canonicalize().unwrap_or(candidate))
    }

    fn fixture(root: &Path) -> Workspace {
        let root_display = root.to_string_lossy().replace('\\', "/");
        Workspace {
            schema_version: 1,
            id: "ws-test".into(),
            name: "test".into(),
            root: root_display.clone(),
            scan_root: root_display,
            git_root: None,
            git_kind: GitKind::None,
            added_at: "a".into(),
            scanned_at: "b".into(),
            scanner_version: SCANNER_VERSION.into(),
            status: ItemStatus::Present,
            stale: false,
            env_root: ".".into(),
            components: vec![Component {
                id: "cmp-test".into(),
                name: "project".into(),
                path: ".".into(),
                role: Role::Business,
                sides: Vec::new(),
                languages: vec!["Python".into()],
                stacks: vec!["pytest".into()],
                manifests: Vec::new(),
                vcs: Default::default(),
                test_scopes: vec![TestScope {
                    id: "scope-test".into(),
                    component_id: "cmp-test".into(),
                    status: ItemStatus::Present,
                    name: "pytest".into(),
                    runner: "pytest".into(),
                    root: ".".into(),
                    config_path: Some("pytest.ini".into()),
                    config_kind: Some("ini".into()),
                    config_files: vec!["pytest.ini".into()],
                    test_paths: vec!["tests".into()],
                    test_file_count: 1,
                    supported: true,
                    unsupported_reason: None,
                    data_roots: vec!["data".into()],
                    code_roots: Vec::new(),
                    external_paths: Vec::new(),
                    variants: Vec::new(),
                    command: None,
                    allow_code_edits: false,
                    override_source: false,
                }],
                confidence: 1.0,
                evidence: Vec::new(),
                status: ItemStatus::Present,
                override_source: false,
                package_name: None,
                version: None,
            }],
            warnings: Vec::new(),
            stats: Default::default(),
        }
    }

    #[test]
    fn validates_buffers_without_executing_python_or_running_tests() {
        let Some(python) = usable_python() else {
            return;
        };
        let root = temp_dir("project");
        write(
            &root,
            "tests/test_ok.py",
            "raise RuntimeError('validation must not execute this file')\n",
        );
        write(&root, "data/users.yaml", "login:\n  - user: alice\n");
        write(&root, "data/config.json", "{\"a\":1}");
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        state.ensure().expect("state");
        let workspace = fixture(&root);
        runtime::select_python(
            &state,
            &workspace,
            "cmp-test",
            Some(&display_path(&python)),
            ".",
        )
        .expect("select runtime");

        let ok = validate_file(
            &state,
            &workspace,
            "scope-test",
            "tests/test_ok.py",
            None,
        )
        .expect("python");
        assert_eq!(ok.kind, "python");
        assert!(
            ok.diagnostics.is_empty(),
            "valid Python must only be compiled: {:?}",
            ok.diagnostics
        );

        let invalid = validate_file(
            &state,
            &workspace,
            "scope-test",
            "tests/test_ok.py",
            Some("def broken(:\n"),
        )
        .expect("python syntax");
        assert_eq!(invalid.diagnostics[0].code, "PY_SYNTAX");
        assert!(invalid.diagnostics[0].line > 0);

        let yaml = validate_file(
            &state,
            &workspace,
            "scope-test",
            "data/users.yaml",
            None,
        )
        .expect("yaml");
        assert!(yaml.diagnostics.is_empty(), "{:?}", yaml.diagnostics);
        let bad_yaml = validate_file(
            &state,
            &workspace,
            "scope-test",
            "data/users.yaml",
            Some("login:\n  - user: [1, 2\n"),
        )
        .expect("yaml syntax");
        assert_eq!(bad_yaml.diagnostics[0].code, "YAML_SYNTAX");

        let json = validate_file(
            &state,
            &workspace,
            "scope-test",
            "data/config.json",
            None,
        )
        .expect("json");
        assert!(json.diagnostics.is_empty(), "{:?}", json.diagnostics);
        let bad_json = validate_file(
            &state,
            &workspace,
            "scope-test",
            "data/config.json",
            Some("{\"a\":}"),
        )
        .expect("json syntax");
        assert_eq!(bad_json.diagnostics[0].code, "JSON_SYNTAX");
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn validate_text_checks_buffers_for_paths_that_do_not_exist_yet() {
        let Some(python) = usable_python() else {
            return;
        };
        let root = temp_dir("text-project");
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        state.ensure().expect("state");
        let workspace = fixture(&root);
        runtime::select_python(
            &state,
            &workspace,
            "cmp-test",
            Some(&display_path(&python)),
            ".",
        )
        .expect("select runtime");

        let python_ok = validate_text(
            &state,
            &workspace,
            "scope-test",
            "tests/new/test_future.py",
            "def test_future():\n    assert 1 == 1\n",
        )
        .expect("python text");
        assert_eq!(python_ok.path, "tests/new/test_future.py");
        assert_eq!(python_ok.kind, "python");
        assert!(python_ok.diagnostics.is_empty(), "{:?}", python_ok.diagnostics);
        assert_eq!(
            python_ok.version,
            textio::text_version("def test_future():\n    assert 1 == 1\n")
        );

        let python_bad = validate_text(
            &state,
            &workspace,
            "scope-test",
            "tests/new/test_future.py",
            "def broken(:\n",
        )
        .expect("python syntax");
        assert_eq!(python_bad.diagnostics[0].code, "PY_SYNTAX");

        let yaml_ok = validate_text(
            &state,
            &workspace,
            "scope-test",
            "data/new_group.yaml",
            "\"group\":\n  - value: \"1\"\n",
        )
        .expect("yaml text");
        assert_eq!(yaml_ok.kind, "yaml");
        assert!(yaml_ok.diagnostics.is_empty(), "{:?}", yaml_ok.diagnostics);
        let yaml_bad = validate_text(
            &state,
            &workspace,
            "scope-test",
            "data/new_group.yaml",
            "\"group\": [1, 2\n",
        )
        .expect("yaml syntax");
        assert_eq!(yaml_bad.diagnostics[0].code, "YAML_SYNTAX");

        let text = validate_text(
            &state,
            &workspace,
            "scope-test",
            "notes/readme.txt",
            "anything\n",
        )
        .expect("text");
        assert_eq!(text.kind, "text");
        assert!(text.diagnostics.is_empty());

        let outside = validate_text(
            &state,
            &workspace,
            "scope-test",
            "../outside.py",
            "pass\n",
        )
        .expect_err("outside");
        assert_eq!(outside.code, "E_V5_FILE_OUTSIDE");

        assert!(!root.join("tests/new/test_future.py").exists());
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }
}
