//! V5 pytest semantic analysis (cases and data).
//!
//! The built-in adapter is released into the state directory and runs with the
//! scope's selected runtime. Collection is dynamic (`pytest --collect-only`
//! through the pinned semantic provider), with AST facts for source ranges and
//! data bindings. Analysis is independent from runs: failures never block a
//! run and runs never require an analysis cache.

use std::collections::BTreeSet;
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};

use crate::error::HostError;
use crate::time::now_iso8601;
use super::adapters;
use super::model::{TestScope, Workspace};
use super::process::{run_with_timeout, supervisor_command};
use super::resolve::ResolvedExecution;
use super::runtime::{self, RuntimeCandidate};
use super::state::V5State;

pub const SEMANTIC_SCHEMA_VERSION: u32 = 1;
const ANALYZE_TIMEOUT: Duration = Duration::from_secs(300);
const SUMMARY_FILE: &str = "summary.json";
const ANALYSIS_FILE: &str = "analysis.json";
const CONFIG_FILE: &str = "analyze-config.json";

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SemanticDiagnostic {
    #[serde(default)]
    pub uri: String,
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
pub struct SemanticSummary {
    pub schema_version: u32,
    pub workspace_id: String,
    pub scope_id: String,
    pub adapter_version: String,
    pub project_root: String,
    pub case_paths: Vec<String>,
    pub data_root: String,
    pub meta_file: String,
    pub case_count: usize,
    pub case_file_count: usize,
    pub data_group_count: usize,
    pub data_row_count: usize,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pytest_version: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub env: Option<String>,
    #[serde(default)]
    pub diagnostics: Vec<SemanticDiagnostic>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub runtime: Option<RuntimeCandidate>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub resolved_fingerprint: Option<String>,
    #[serde(default)]
    pub input_files: Vec<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub input_fingerprint: Option<String>,
    pub analyzed_at: String,
    pub duration_ms: u64,
    #[serde(default)]
    pub stale: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub stale_reason: Option<String>,
}

fn semantic_dir(state: &V5State, workspace_id: &str, scope_id: &str) -> PathBuf {
    state.scope_dir(workspace_id, scope_id).join("semantic")
}

fn summary_path(state: &V5State, workspace_id: &str, scope_id: &str) -> PathBuf {
    semantic_dir(state, workspace_id, scope_id).join(SUMMARY_FILE)
}

fn analysis_path(state: &V5State, workspace_id: &str, scope_id: &str) -> PathBuf {
    semantic_dir(state, workspace_id, scope_id).join(ANALYSIS_FILE)
}

pub fn analyze_scope(
    state: &V5State,
    workspace: &Workspace,
    scope_id: &str,
) -> Result<SemanticSummary, HostError> {
    let (_component, scope) = workspace.find_scope(scope_id).ok_or_else(|| {
        HostError::new(
            "E_V5_SCOPE_NOT_FOUND",
            format!("测试作用域 {scope_id} 不在当前工作区模型中，请重新扫描。"),
        )
    })?;
    if scope.runner != "pytest" {
        return Err(HostError::new(
            "E_V5_UNSUPPORTED",
            format!(
                "首期只内置 pytest 语义适配器；{} 仅识别、暂不支持用例/数据索引。",
                scope.runner
            ),
        ));
    }
    let workspace_root = canonical(Path::new(&workspace.root));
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
                .unwrap_or_else(|| "没有可用的 Python/pytest 运行时。".into()),
        ));
    }
    let runtime = runtime_report.selected.clone().expect("ready runtime");
    let adapter_files = adapters::ensure_pytest(state)?;
    let directory = semantic_dir(state, &workspace.id, &scope.id);
    fs::create_dir_all(&directory).map_err(|error| {
        HostError::new(
            "E_V5_STATE",
            format!("无法创建语义状态目录：{error}"),
        )
    })?;
    let cache_root = state
        .scope_dir(&workspace.id, &scope.id)
        .join("cache")
        .join("semantic");
    let paths = analysis_case_paths(state, workspace, scope);
    let data_root = analysis_data_root(&workspace_root, scope);
    let output = analysis_path(state, &workspace.id, &scope.id);
    let config_path = directory.join(CONFIG_FILE);
    let config = json!({
        "projectRoot": workspace.root,
        "cacheRoot": display_path(&cache_root),
        "output": display_path(&output),
        "paths": paths,
        "dataRoot": data_root,
        "mode": "all",
        "files": [],
    });
    state.write_json(&config_path, &config)?;
    let started = Instant::now();
    let mut command = supervisor_command(
        Path::new(&runtime.path),
        adapter_files.supervisor_script.as_path(),
    );
    command
        .arg("--")
        .arg(&runtime.path)
        .arg(&adapter_files.analyze_script)
        .arg(&config_path)
        .current_dir(&workspace_root);
    configure_environment(&mut command, state, workspace, scope, &runtime);
    command.env(
        "AUTOTEST_V5_BUILTIN_PLUGIN",
        &adapter_files.builtin_plugin,
    );
    command.env("AUTOTEST_V5_DATA_ROOT", workspace_root.join(&data_root));
    // Analysis must keep collecting when a yaml_data binding is broken so the
    // provider can report BINDING_GROUP / YAML diagnostics instead of a
    // generic collection failure.
    command.env("AUTOTEST_V5_YAML_DIAGNOSTIC", "1");
    let process = run_with_timeout(&mut command, ANALYZE_TIMEOUT).map_err(|error| {
        HostError::new("E_V5_ANALYZE", error)
    })?;
    if process.timed_out {
        return Err(HostError::new(
            "E_V5_ANALYZE_TIMEOUT",
            format!(
                "用例/数据索引超过 {} 秒上限，已终止。",
                ANALYZE_TIMEOUT.as_secs()
            ),
        ));
    }
    if !process.success {
        return Err(HostError::new(
            "E_V5_ANALYZE",
            format!(
                "pytest 语义分析失败（退出码 {:?}）。",
                process.code
            ),
        )
        .with_detail(tail_output(&process.stderr, &process.stdout)));
    }
    let text = fs::read_to_string(&output).map_err(|error| {
        HostError::new(
            "E_V5_ANALYZE",
            format!("语义分析没有产生结果文件：{error}"),
        )
    })?;
    let result: Value = serde_json::from_str(&text).map_err(|error| {
        HostError::new(
            "E_V5_ANALYZE",
            format!("语义分析结果无法解析：{error}"),
        )
    })?;
    let result_schema = result
        .get("schemaVersion")
        .and_then(Value::as_u64)
        .unwrap_or(0);
    if result_schema != SEMANTIC_SCHEMA_VERSION as u64 {
        return Err(HostError::new(
            "E_V5_ANALYZE",
            format!(
                "语义分析结果 schemaVersion 为 {result_schema}，当前只支持 {}。",
                SEMANTIC_SCHEMA_VERSION
            ),
        ));
    }

    let case_files = result.get("caseFiles").and_then(Value::as_array);
    let data_files = result.get("dataFiles").and_then(Value::as_array);
    let mut case_count = 0usize;
    let mut data_group_count = 0usize;
    let mut data_row_count = 0usize;
    let mut input_files: BTreeSet<String> = BTreeSet::new();
    for file in case_files.into_iter().flatten() {
        case_count += file
            .get("cases")
            .and_then(Value::as_array)
            .map(Vec::len)
            .unwrap_or(0);
        for input in file.get("inputs").and_then(Value::as_array).into_iter().flatten() {
            if let Some(input) = input.as_str() {
                input_files.insert(input.to_string());
            }
        }
    }
    for file in data_files.into_iter().flatten() {
        for group in file.get("groups").and_then(Value::as_array).into_iter().flatten() {
            data_group_count += 1;
            data_row_count += group
                .get("rowCount")
                .and_then(Value::as_u64)
                .unwrap_or(0) as usize;
        }
        for input in file.get("inputs").and_then(Value::as_array).into_iter().flatten() {
            if let Some(input) = input.as_str() {
                input_files.insert(input.to_string());
            }
        }
    }
    let meta_file = result
        .get("metaFile")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    if !meta_file.is_empty()
        && input_files
            .iter()
            .all(|existing| existing != &meta_file)
        && workspace_root.join(&meta_file).is_file()
    {
        input_files.insert(meta_file.clone());
    }
    let input_files: Vec<String> = input_files.into_iter().collect();
    let input_fingerprint = compute_input_fingerprint(&workspace_root, &input_files);
    let diagnostics = read_diagnostics(result.get("diagnostics"));
    let resolved_fingerprint = read_resolved_fingerprint(state, &workspace.id, &scope.id);
    let summary = SemanticSummary {
        schema_version: SEMANTIC_SCHEMA_VERSION,
        workspace_id: workspace.id.clone(),
        scope_id: scope.id.clone(),
        adapter_version: adapters::ADAPTER_VERSION.into(),
        project_root: result
            .get("projectRoot")
            .and_then(Value::as_str)
            .unwrap_or(&workspace.root)
            .to_string(),
        case_paths: result
            .get("paths")
            .and_then(Value::as_array)
            .map(|items| {
                items
                    .iter()
                    .filter_map(Value::as_str)
                    .map(str::to_string)
                    .collect()
            })
            .unwrap_or(paths),
        data_root: result
            .get("dataRoot")
            .and_then(Value::as_str)
            .unwrap_or(&data_root)
            .to_string(),
        meta_file,
        case_count,
        case_file_count: case_files.map(Vec::len).unwrap_or(0),
        data_group_count,
        data_row_count,
        pytest_version: result
            .get("pytestVersion")
            .and_then(Value::as_str)
            .map(str::to_string),
        env: result
            .get("env")
            .and_then(Value::as_str)
            .map(str::to_string),
        diagnostics,
        runtime: Some(runtime),
        resolved_fingerprint,
        input_files,
        input_fingerprint: Some(input_fingerprint),
        analyzed_at: result
            .get("generatedAt")
            .and_then(Value::as_str)
            .map(str::to_string)
            .unwrap_or_else(now_iso8601),
        duration_ms: started.elapsed().as_millis() as u64,
        stale: false,
        stale_reason: None,
    };
    state.write_json(
        &summary_path(state, &workspace.id, &scope.id),
        &summary,
    )?;
    Ok(summary)
}

pub fn get_summary(
    state: &V5State,
    workspace: &Workspace,
    scope_id: &str,
) -> Result<Option<SemanticSummary>, HostError> {
    let path = summary_path(state, &workspace.id, scope_id);
    if !path.exists() {
        return Ok(None);
    }
    let mut summary: SemanticSummary = state.read_json(&path)?;
    if summary.schema_version != SEMANTIC_SCHEMA_VERSION {
        return Err(HostError::new(
            "E_V5_STATE",
            format!(
                "语义摘要的 schemaVersion 是 {}，当前只支持 {}。",
                summary.schema_version, SEMANTIC_SCHEMA_VERSION
            ),
        ));
    }
    let workspace_root = canonical(Path::new(&workspace.root));
    let mut reasons = Vec::new();
    if summary.adapter_version != adapters::ADAPTER_VERSION {
        reasons.push("语义适配器版本变化".to_string());
    }
    let current_resolved = read_resolved_fingerprint(state, &workspace.id, scope_id);
    if current_resolved != summary.resolved_fingerprint {
        reasons.push("测试配置/运行时解析结果变化".to_string());
    }
    if let Some(expected) = &summary.input_fingerprint {
        let current = compute_input_fingerprint(&workspace_root, &summary.input_files);
        if &current != expected {
            reasons.push("测试/数据/配置文件变化".to_string());
        }
    }
    if reasons.is_empty() {
        summary.stale = false;
        summary.stale_reason = None;
    } else {
        summary.stale = true;
        summary.stale_reason = Some(reasons.join("；"));
    }
    Ok(Some(summary))
}

pub fn get_analysis(
    state: &V5State,
    workspace_id: &str,
    scope_id: &str,
) -> Result<Option<Value>, HostError> {
    let path = analysis_path(state, workspace_id, scope_id);
    if !path.exists() {
        return Ok(None);
    }
    let text = fs::read_to_string(&path).map_err(|error| {
        HostError::new(
            "E_V5_STATE",
            format!("无法读取语义分析结果：{error}"),
        )
    })?;
    serde_json::from_str(&text).map(Some).map_err(|error| {
        HostError::new(
            "E_V5_STATE",
            format!("语义分析结果无法解析：{error}"),
        )
    })
}

fn analysis_case_paths(
    state: &V5State,
    workspace: &Workspace,
    scope: &TestScope,
) -> Vec<String> {
    let resolved_path = state.resolved_path(&workspace.id, &scope.id);
    if let Ok(resolved) = state.read_json::<ResolvedExecution>(&resolved_path) {
        if resolved.state == super::resolve::ResolveState::Resolved
            && resolved.schema_version == super::resolve::RESOLVED_SCHEMA_VERSION
            && !resolved.testpaths.is_empty()
        {
            let mut paths = resolved.testpaths;
            paths.sort();
            paths.dedup();
            return paths;
        }
    }
    let mut paths = scope.test_paths.clone();
    if paths.is_empty() {
        paths.push(if scope.root == "." {
            ".".to_string()
        } else {
            scope.root.clone()
        });
    }
    paths.sort();
    paths.dedup();
    paths
}

pub(crate) fn analysis_data_root(workspace_root: &Path, scope: &TestScope) -> String {
    if let Some(root) = scope.data_roots.iter().find(|root| !root.trim().is_empty()) {
        return root.clone();
    }
    let candidates = [
        "test_data/test_cases",
        "test_data",
        "data",
        "testdata",
        "fixtures",
    ];
    for candidate in candidates {
        let relative = join_relative(&scope.root, candidate);
        if workspace_root.join(&relative).is_dir() {
            return relative;
        }
    }
    join_relative(&scope.root, "test_data/test_cases")
}

fn join_relative(root: &str, child: &str) -> String {
    if root == "." || root.trim().is_empty() {
        child.to_string()
    } else {
        format!("{}/{}", root.trim_end_matches('/'), child)
    }
}

pub(crate) fn configure_environment(
    command: &mut Command,
    state: &V5State,
    workspace: &Workspace,
    scope: &TestScope,
    runtime: &RuntimeCandidate,
) {
    if let Some(directory) = Path::new(&runtime.path).parent() {
        let mut entries = vec![directory.to_path_buf()];
        if let Some(existing) = env::var_os("PATH") {
            entries.extend(env::split_paths(&existing));
        }
        if let Ok(joined) = env::join_paths(entries) {
            command.env("PATH", joined);
        }
    }
    let pycache = state
        .scope_dir(&workspace.id, &scope.id)
        .join("cache")
        .join("pyc");
    command.env("PYTHONPYCACHEPREFIX", pycache);
    for name in [
        "VIRTUAL_ENV",
        "PYTHONHOME",
        "AUTOTEST_PYTHON",
        "AUTOTEST_STATE_DIR",
        "AUTOTEST_RESOLVE_OUT",
        "AUTOTEST_RUN_ID",
        "AUTOTEST_V5_BUILTIN_PLUGIN",
        "AUTOTEST_V5_DATA_ROOT",
        "AUTOTEST_V5_YAML_DIAGNOSTIC",
    ] {
        command.env_remove(name);
    }
}

fn read_diagnostics(value: Option<&Value>) -> Vec<SemanticDiagnostic> {
    value
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter_map(|item| {
                    Some(SemanticDiagnostic {
                        uri: item.get("uri")?.as_str().unwrap_or("").to_string(),
                        line: item.get("line")?.as_u64().unwrap_or(0) as u32,
                        column: item.get("column")?.as_u64().unwrap_or(0) as u32,
                        severity: item
                            .get("severity")?
                            .as_str()
                            .unwrap_or("warning")
                            .to_string(),
                        code: item.get("code")?.as_str().unwrap_or("").to_string(),
                        message: item.get("message")?.as_str().unwrap_or("").to_string(),
                    })
                })
                .collect()
        })
        .unwrap_or_default()
}

fn read_resolved_fingerprint(
    state: &V5State,
    workspace_id: &str,
    scope_id: &str,
) -> Option<String> {
    let path = state.resolved_path(workspace_id, scope_id);
    if !path.exists() {
        return None;
    }
    state
        .read_json::<ResolvedExecution>(&path)
        .ok()
        .map(|resolved| resolved.fingerprint)
}

fn compute_input_fingerprint(workspace_root: &Path, inputs: &[String]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(adapters::ADAPTER_VERSION.as_bytes());
    hasher.update(SEMANTIC_SCHEMA_VERSION.to_le_bytes());
    for input in inputs {
        hasher.update(input.as_bytes());
        let path = input_path(workspace_root, input);
        match fs::read(&path) {
            Ok(bytes) => {
                let digest = Sha256::digest(&bytes);
                hasher.update(digest);
            }
            Err(_) => hasher.update(b"missing"),
        }
    }
    hasher
        .finalize()
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

fn input_path(workspace_root: &Path, input: &str) -> PathBuf {
    let path = Path::new(input);
    if path.is_absolute() {
        path.to_path_buf()
    } else {
        workspace_root.join(path)
    }
}

fn canonical(path: &Path) -> PathBuf {
    let path = path
        .canonicalize()
        .unwrap_or_else(|_| path.to_path_buf());
    simplify(path)
}

fn simplify(path: PathBuf) -> PathBuf {
    let text = path.to_string_lossy();
    if let Some(rest) = text.strip_prefix(r"\\?\") {
        return PathBuf::from(rest);
    }
    path
}

fn display_path(path: &Path) -> String {
    let text = path.to_string_lossy();
    text.strip_prefix(r"\\?\")
        .unwrap_or(&text)
        .replace('\\', "/")
}

fn tail_output(stderr: &str, stdout: &str) -> String {
    let text = if stderr.trim().is_empty() {
        stdout.trim()
    } else {
        stderr.trim()
    };
    let mut lines: Vec<&str> = text.lines().rev().take(30).collect();
    lines.reverse();
    lines.join("\n")
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::v5::model::{
        Component, GitKind, ItemStatus, Role, TestScope, Workspace, SCANNER_VERSION,
    };
    use crate::v5::state::V5State;
    use std::sync::atomic::{AtomicU64, Ordering};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_dir(label: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!(
            "autotest-v5-semantic-{label}-{}-{}",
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
        let repo_python = manifest
            .join("..")
            .join("..")
            .join(".venv")
            .join("Scripts")
            .join("python.exe");
        #[cfg(not(windows))]
        let repo_python = manifest
            .join("..")
            .join("..")
            .join(".venv")
            .join("bin")
            .join("python");
        repo_python
            .is_file()
            .then(|| repo_python.canonicalize().unwrap_or(repo_python))
    }

    fn fixture(root: &Path) -> Workspace {
        Workspace {
            schema_version: 1,
            id: "ws-test".into(),
            name: "test".into(),
            root: display_path(root),
            scan_root: display_path(root),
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
                    data_roots: Vec::new(),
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
    fn analysis_builds_cases_and_data_groups_and_marks_changes_stale() {
        let Some(python) = usable_python() else {
            return;
        };
        let root = temp_dir("project");
        write(&root, "pytest.ini", "[pytest]\ntestpaths = tests\n");
        write(
            &root,
            "tests/test_a.py",
            "import pytest\n\ndef test_one():\n    assert True\n\n@pytest.mark.smoke\ndef test_two():\n    assert 2 == 2\n",
        );
        write(
            &root,
            "test_data/test_cases/users.yaml",
            "login:\n  - user: alice\n    password: secret\n  - user: bob\n    password: secret2\nbad:\n  - user: a\n    password: x\n  - user: b\n    extra: y\n",
        );
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        let workspace = fixture(&root);
        runtime::select_python(
            &state,
            &workspace,
            "cmp-test",
            Some(&display_path(&python)),
            ".",
        )
        .expect("select runtime");
        let summary = analyze_scope(&state, &workspace, "scope-test").expect("analyze");
        assert_eq!(summary.case_count, 2, "{:?}", summary.diagnostics);
        assert_eq!(summary.case_file_count, 1);
        assert_eq!(summary.data_group_count, 2);
        assert_eq!(summary.data_row_count, 4);
        assert!(summary.diagnostics.is_empty());
        assert!(summary.input_fingerprint.is_some());
        assert!(analysis_path(&state, "ws-test", "scope-test").exists());
        let analysis = get_analysis(&state, "ws-test", "scope-test")
            .expect("analysis")
            .expect("analysis present");
        let groups = analysis["dataFiles"][0]["groups"]
            .as_array()
            .expect("groups");
        let login = groups
            .iter()
            .find(|group| group["name"] == "login")
            .expect("login group");
        assert_eq!(login["issuesReady"], true);
        assert!(login["issues"]
            .as_array()
            .expect("login issues")
            .iter()
            .any(|issue| issue["code"] == "plaintext-secret"));
        let bad = groups
            .iter()
            .find(|group| group["name"] == "bad")
            .expect("bad group");
        assert!(bad["issues"]
            .as_array()
            .expect("bad issues")
            .iter()
            .any(|issue| issue["code"] == "field-mismatch"));
        assert!(!root.join(".pytest_cache").exists());
        let cached = get_summary(&state, &workspace, "scope-test")
            .expect("summary")
            .expect("summary exists");
        assert!(!cached.stale);
        write(
            &root,
            "tests/test_a.py",
            "import pytest\n\ndef test_one():\n    assert True\n\n@pytest.mark.smoke\ndef test_two():\n    assert 2 == 2\n\n@pytest.mark.smoke\ndef test_three():\n    assert True\n",
        );
        let stale = get_summary(&state, &workspace, "scope-test")
            .expect("summary")
            .expect("summary exists");
        assert!(stale.stale);
        assert!(stale
            .stale_reason
            .as_deref()
            .unwrap_or("")
            .contains("测试"));
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn analysis_reports_yaml_data_bindings_to_missing_groups() {
        let Some(python) = usable_python() else {
            return;
        };
        let root = temp_dir("binding");
        write(&root, "pytest.ini", "[pytest]\ntestpaths = tests\n");
        write(
            &root,
            "tests/test_binding.py",
            "import pytest\n\n@pytest.mark.yaml_data(file=\"missing.yaml\", group=\"nope\")\ndef test_missing_binding():\n    assert True\n",
        );
        write(
            &root,
            "test_data/test_cases/users.yaml",
            "login:\n  - user: alice\n    password: secret\n",
        );
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        let workspace = fixture(&root);
        runtime::select_python(
            &state,
            &workspace,
            "cmp-test",
            Some(&display_path(&python)),
            ".",
        )
        .expect("select runtime");
        let summary = analyze_scope(&state, &workspace, "scope-test").expect("analyze");
        assert_eq!(summary.case_count, 1, "{:?}", summary.diagnostics);
        let diagnostic = summary
            .diagnostics
            .iter()
            .find(|diagnostic| diagnostic.code == "BINDING_GROUP")
            .expect("missing binding diagnostic");
        assert_eq!(diagnostic.severity, "error");
        assert!(diagnostic.message.contains("missing.yaml#nope"));
        assert_eq!(diagnostic.uri, "file:tests/test_binding.py");
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn analysis_collects_yaml_data_cases_without_project_conftest() {
        let Some(python) = usable_python() else {
            return;
        };
        let root = temp_dir("yaml-data");
        write(&root, "pytest.ini", "[pytest]\ntestpaths = tests\n");
        write(
            &root,
            "test_data/test_cases/users.yaml",
            "login:\n  - id: alice\n    desc: 正常登录\n    user: alice\n    password: p1\n  - id: bob\n    desc: 另一个用户\n    user: bob\n    password: p2\nsingle:\n  - id: one\n    desc: 单字段\n    user: ${AUTOTEST_V5_TEST_USER:-solo}\n",
        );
        write(
            &root,
            "tests/test_yaml.py",
            "import pytest\n\n@pytest.mark.yaml_data(file=\"users.yaml\", group=\"login\")\ndef test_login(user, password):\n    assert user and password\n\n@pytest.mark.yaml_data(file=\"users.yaml\", group=\"single\")\ndef test_single(user):\n    assert user == \"solo\"\n",
        );
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        let workspace = fixture(&root);
        runtime::select_python(
            &state,
            &workspace,
            "cmp-test",
            Some(&display_path(&python)),
            ".",
        )
        .expect("select runtime");
        let summary = analyze_scope(&state, &workspace, "scope-test").expect("analyze");
        assert_eq!(summary.case_count, 3, "{:?}", summary.diagnostics);
        assert_eq!(summary.case_file_count, 1);
        assert!(
            summary
                .diagnostics
                .iter()
                .all(|diagnostic| diagnostic.severity != "error"),
            "{:?}",
            summary.diagnostics
        );
        let analysis = get_analysis(&state, "ws-test", "scope-test")
            .expect("analysis")
            .expect("analysis present");
        let cases = analysis["caseFiles"][0]["cases"]
            .as_array()
            .expect("cases");
        let titles: Vec<&str> = cases
            .iter()
            .filter_map(|case| case["title"].as_str())
            .collect();
        assert!(titles.contains(&"正常登录"), "{titles:?}");
        assert!(titles.contains(&"另一个用户"), "{titles:?}");
        assert!(titles.contains(&"单字段"), "{titles:?}");
        let login = analysis["dataFiles"][0]["groups"]
            .as_array()
            .expect("groups")
            .iter()
            .find(|group| group["name"] == "login")
            .expect("login group");
        let params = login["bindings"][0]["params"]
            .as_array()
            .expect("binding params");
        assert!(params.iter().any(|value| value == "user"), "{params:?}");
        assert!(params.iter().any(|value| value == "password"), "{params:?}");
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }
}
