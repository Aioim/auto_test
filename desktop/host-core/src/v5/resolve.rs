//! Native pytest configuration resolution for V5.
//!
//! The host does not re-implement pytest's configuration merge. A small
//! host-owned plugin is loaded into the selected interpreter, lets pytest
//! resolve rootdir/inipath/testpaths/markers itself, and records the result.
//! The extraction of that result is a cache; the project's framework
//! configuration remains the source of truth.

use std::collections::BTreeSet;
use std::env;
use std::fs;
use std::path::{Component as PathComponent, Path, PathBuf};
use std::process::Command;
use std::time::Duration;

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::error::HostError;
use crate::time::now_iso8601;
use super::adapters;
use super::model::{Component, TestScope, Workspace};
use super::process::{run_with_timeout, supervisor_command};
use super::runtime::{self, RuntimeCandidate, RuntimeState};
use super::state::V5State;

pub use super::adapters::ADAPTER_VERSION;
pub const RESOLVED_SCHEMA_VERSION: u32 = 1;
const RESOLVE_TIMEOUT: Duration = Duration::from_secs(60);

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum ResolveState {
    Resolved,
    Failed,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ResolveError {
    pub code: String,
    pub message: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub detail: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct MarkerInfo {
    pub name: String,
    #[serde(default)]
    pub description: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct InputFingerprint {
    pub path: String,
    /// SHA-256 of the file, or `None` when the recorded input is missing.
    pub sha256: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProvenanceEntry {
    pub field: String,
    pub source: String,
    pub value: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ResolvedExecution {
    pub schema_version: u32,
    pub adapter_version: String,
    pub state: ResolveState,
    pub workspace_id: String,
    pub component_id: String,
    pub scope_id: String,
    pub runner: String,
    pub scope_root: String,
    pub cwd: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub runtime: Option<RuntimeCandidate>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub runtime_state: Option<RuntimeState>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub rootdir: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub rootdir_relative: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub inipath: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub inipath_relative: Option<String>,
    #[serde(default)]
    pub testpaths_native: Vec<String>,
    #[serde(default)]
    pub testpaths: Vec<String>,
    #[serde(default)]
    pub addopts: Vec<String>,
    #[serde(default)]
    pub python_files: Vec<String>,
    #[serde(default)]
    pub python_classes: Vec<String>,
    #[serde(default)]
    pub python_functions: Vec<String>,
    #[serde(default)]
    pub markers: Vec<MarkerInfo>,
    #[serde(default)]
    pub plugins: Vec<String>,
    #[serde(default)]
    pub runner_args: Vec<String>,
    #[serde(default)]
    pub provenance: Vec<ProvenanceEntry>,
    #[serde(default)]
    pub inputs: Vec<InputFingerprint>,
    #[serde(default)]
    pub fingerprint: String,
    #[serde(default)]
    pub stale: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub stale_reason: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub error: Option<ResolveError>,
    pub resolved_at: String,
}

impl ResolvedExecution {
    pub fn is_ok(&self) -> bool {
        self.state == ResolveState::Resolved
    }
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct NativeResolution {
    rootdir: String,
    #[serde(default)]
    inipath: Option<String>,
    #[serde(default)]
    testpaths: Vec<String>,
    #[serde(default)]
    addopts: Vec<String>,
    #[serde(default)]
    python_files: Vec<String>,
    #[serde(default)]
    python_classes: Vec<String>,
    #[serde(default)]
    python_functions: Vec<String>,
    #[serde(default)]
    markers: Vec<MarkerInfo>,
    #[serde(default)]
    plugins: Vec<String>,
}

/// Resolve a supported scope by asking pytest itself for the effective values.
pub fn resolve_scope(
    state: &V5State,
    workspace: &Workspace,
    scope_id: &str,
) -> Result<ResolvedExecution, HostError> {
    let (component, scope) = workspace.find_scope(scope_id).ok_or_else(|| {
        HostError::new(
            "E_V5_SCOPE_NOT_FOUND",
            format!("测试作用域 {scope_id} 不在当前工作区模型中，请重新扫描。"),
        )
    })?;
    if scope.runner != "pytest" {
        return Err(HostError::new(
            "E_V5_UNSUPPORTED",
            format!(
                "首期只内置 pytest 原生配置解析；{} 仅识别、暂不支持解析。",
                scope.runner
            ),
        ));
    }
    let workspace_root = normalize_existing(Path::new(&workspace.root));
    let cwd = normalize_existing(&workspace_root.join(&scope.root));
    let runtime_report = runtime::detect_python(
        state,
        workspace,
        &component.id,
        &scope.root,
    )?;
    let initial_inputs = input_fingerprints(&workspace_root, scope, None);
    if !runtime_report.is_ready() {
        let error = ResolveError {
            code: "E_V5_RUNTIME".into(),
            message: runtime_report
                .message
                .clone()
                .unwrap_or_else(|| "没有可用的 Python/pytest 运行时。".into()),
            detail: Some(format!(
                "{}；候选 {} 个",
                runtime_report.requirement,
                runtime_report.candidates.len()
            )),
        };
        return Ok(failed_resolution(
            workspace,
            component,
            scope,
            runtime_report.selected.clone(),
            Some(runtime_report.state),
            initial_inputs,
            error,
            &cwd,
        ));
    }
    let runtime = runtime_report.selected.clone().expect("ready runtime");
    let adapter_files = adapters::ensure_pytest(state)?;
    let runner_path = adapter_files.runner;
    let plugin_path = adapter_files.resolve_plugin;
    let adapter_dir = adapter_files.directory;
    let scope_dir = state.scope_dir(&workspace.id, &scope.id);
    fs::create_dir_all(&scope_dir).map_err(|error| {
        HostError::new(
            "E_V5_STATE",
            format!("无法创建作用域状态目录：{error}"),
        )
    })?;
    let output_path = scope_dir.join("resolve-result.tmp.json");
    let _ = fs::remove_file(&output_path);
    let runner_args = vec!["-p".to_string(), "no:cacheprovider".to_string()];
    let mut command = supervisor_command(
        Path::new(&runtime.path),
        adapter_files.supervisor_script.as_path(),
    );
    command
        .arg("--")
        .arg(&runtime.path)
        .arg(&runner_path)
        .arg(&plugin_path)
        .args(&runner_args)
        .current_dir(&cwd);
    configure_python_environment(
        &mut command,
        state,
        workspace,
        scope,
        &runtime,
        &output_path,
        &adapter_files.builtin_plugin,
    );
    let output = match run_with_timeout(&mut command, RESOLVE_TIMEOUT) {
        Ok(output) => output,
        Err(error) => {
            let _ = fs::remove_file(&output_path);
            return Ok(failed_resolution(
                workspace,
                component,
                scope,
                Some(runtime),
                Some(RuntimeState::Ready),
                initial_inputs,
                ResolveError {
                    code: "E_V5_RESOLVE".into(),
                    message: error,
                    detail: None,
                },
                &cwd,
            ));
        }
    };
    if output.timed_out {
        let _ = fs::remove_file(&output_path);
        return Ok(failed_resolution(
            workspace,
            component,
            scope,
            Some(runtime),
            Some(RuntimeState::Ready),
            initial_inputs,
            ResolveError {
                code: "E_V5_RESOLVE_TIMEOUT".into(),
                message: format!(
                    "pytest 原生配置解析超过 {} 秒，已终止。",
                    RESOLVE_TIMEOUT.as_secs()
                ),
                detail: Some(adapter_dir.display().to_string()),
            },
            &cwd,
        ));
    }
    if !output.success {
        let _ = fs::remove_file(&output_path);
        return Ok(failed_resolution(
            workspace,
            component,
            scope,
            Some(runtime),
            Some(RuntimeState::Ready),
            initial_inputs,
            ResolveError {
                code: "E_V5_CONFIG".into(),
                message: format!(
                    "pytest 无法解析项目配置（退出码 {:?}）。",
                    output.code
                ),
                detail: Some(trim_output(&output.stderr, &output.stdout)),
            },
            &cwd,
        ));
    }
    let native_text = match fs::read_to_string(&output_path) {
        Ok(text) => text,
        Err(error) => {
            return Ok(failed_resolution(
                workspace,
                component,
                scope,
                Some(runtime),
                Some(RuntimeState::Ready),
                initial_inputs,
                ResolveError {
                    code: "E_V5_RESOLVE".into(),
                    message: format!("pytest 原生解析没有产生结果文件：{error}"),
                    detail: Some(trim_output(&output.stderr, &output.stdout)),
                },
                &cwd,
            ));
        }
    };
    let _ = fs::remove_file(&output_path);
    let native: NativeResolution = match serde_json::from_str(&native_text) {
        Ok(native) => native,
        Err(error) => {
            return Ok(failed_resolution(
                workspace,
                component,
                scope,
                Some(runtime),
                Some(RuntimeState::Ready),
                initial_inputs,
                ResolveError {
                    code: "E_V5_RESOLVE".into(),
                    message: format!("pytest 原生解析结果无法读取：{error}"),
                    detail: None,
                },
                &cwd,
            ));
        }
    };

    let rootdir_abs = normalize_existing(Path::new(&native.rootdir));
    let inipath_abs = native
        .inipath
        .as_deref()
        .filter(|value| !value.trim().is_empty())
        .map(|value| normalize_existing(Path::new(value)));
    let authorized = authorized_roots(&workspace_root, scope);

    if !is_authorized(&workspace_root, &authorized, &rootdir_abs) {
        return Ok(failed_resolution(
            workspace,
            component,
            scope,
            Some(runtime),
            Some(RuntimeState::Ready),
            initial_inputs,
            ResolveError {
                code: "E_V5_PATH_OUTSIDE".into(),
                message: format!(
                    "pytest 将 rootdir 解析到工作区外：{}。如确需使用，请在 autotest.toml 的该作用域中通过 externalPaths 显式授权。",
                    display_path(&rootdir_abs)
                ),
                detail: Some("rootdir".into()),
            },
            &cwd,
        ));
    }
    if let Some(inipath) = &inipath_abs {
        if !is_authorized(&workspace_root, &authorized, inipath) {
            return Ok(failed_resolution(
                workspace,
                component,
                scope,
                Some(runtime),
                Some(RuntimeState::Ready),
                initial_inputs,
                ResolveError {
                    code: "E_V5_PATH_OUTSIDE".into(),
                    message: format!(
                        "pytest 使用了工作区外的配置文件：{}。如确需使用，请在 autotest.toml 的该作用域中通过 externalPaths 显式授权。",
                        display_path(inipath)
                    ),
                    detail: Some("inipath".into()),
                },
                &cwd,
            ));
        }
    }

    let mut testpaths = Vec::new();
    for raw in &native.testpaths {
        let path = resolve_native_path(&rootdir_abs, raw);
        if !is_authorized(&workspace_root, &authorized, &path) {
            return Ok(failed_resolution(
                workspace,
                component,
                scope,
                Some(runtime),
                Some(RuntimeState::Ready),
                initial_inputs,
                ResolveError {
                    code: "E_V5_PATH_OUTSIDE".into(),
                    message: format!(
                        "pytest testpaths 指向工作区外：{}（来自 {}）。如确需使用，请在 autotest.toml 的该作用域中通过 externalPaths 显式授权。",
                        display_path(&path),
                        native
                            .inipath
                            .as_deref()
                            .unwrap_or("pytest 配置")
                    ),
                    detail: Some("testpaths".into()),
                },
                &cwd,
            ));
        }
        testpaths.push(display_or_relative(&workspace_root, &path));
    }

    let inputs = input_fingerprints(&workspace_root, scope, inipath_abs.as_deref());
    let fingerprint = fingerprint_for(
        workspace,
        Some(&runtime),
        Some(&rootdir_abs),
        inipath_abs.as_deref(),
        &inputs,
    );
    let source = native
        .inipath
        .as_deref()
        .and_then(|value| relative_if_inside(&workspace_root, &normalize_existing(Path::new(value))))
        .or_else(|| native.inipath.clone())
        .unwrap_or_else(|| "pytest 默认".into());
    let provenance = vec![
        ProvenanceEntry {
            field: "rootdir".into(),
            source: "pytest 原生解析".into(),
            value: display_or_relative(&workspace_root, &rootdir_abs),
        },
        ProvenanceEntry {
            field: "testpaths".into(),
            source: source.clone(),
            value: if testpaths.is_empty() {
                "未显式设置（使用 pytest 默认收集）".into()
            } else {
                testpaths.join(", ")
            },
        },
        ProvenanceEntry {
            field: "markers".into(),
            source: source.clone(),
            value: if native.markers.is_empty() {
                "无".into()
            } else {
                native
                    .markers
                    .iter()
                    .map(|marker| marker.name.clone())
                    .collect::<Vec<_>>()
                    .join(", ")
            },
        },
        ProvenanceEntry {
            field: "addopts".into(),
            source: source.clone(),
            value: if native.addopts.is_empty() {
                "无".into()
            } else {
                native.addopts.join(" ")
            },
        },
        ProvenanceEntry {
            field: "python_files".into(),
            source,
            value: native.python_files.join(", "),
        },
    ];

    let resolved = ResolvedExecution {
        schema_version: RESOLVED_SCHEMA_VERSION,
        adapter_version: ADAPTER_VERSION.into(),
        state: ResolveState::Resolved,
        workspace_id: workspace.id.clone(),
        component_id: component.id.clone(),
        scope_id: scope.id.clone(),
        runner: scope.runner.clone(),
        scope_root: scope.root.clone(),
        cwd: display_path(&cwd),
        runtime: Some(runtime),
        runtime_state: Some(RuntimeState::Ready),
        rootdir: Some(display_path(&rootdir_abs)),
        rootdir_relative: relative_if_inside(&workspace_root, &rootdir_abs),
        inipath: inipath_abs.as_deref().map(display_path),
        inipath_relative: inipath_abs
            .as_deref()
            .and_then(|path| relative_if_inside(&workspace_root, path)),
        testpaths_native: native.testpaths,
        testpaths,
        addopts: native.addopts,
        python_files: native.python_files,
        python_classes: native.python_classes,
        python_functions: native.python_functions,
        markers: native.markers,
        plugins: native.plugins,
        runner_args,
        provenance,
        inputs,
        fingerprint,
        stale: false,
        stale_reason: None,
        error: None,
        resolved_at: now_iso8601(),
    };
    Ok(resolved)
}

fn failed_resolution(
    workspace: &Workspace,
    component: &Component,
    scope: &TestScope,
    runtime: Option<RuntimeCandidate>,
    runtime_state: Option<RuntimeState>,
    inputs: Vec<InputFingerprint>,
    error: ResolveError,
    cwd: &Path,
) -> ResolvedExecution {
    let fingerprint = fingerprint_for(workspace, runtime.as_ref(), None, None, &inputs);
    ResolvedExecution {
        schema_version: RESOLVED_SCHEMA_VERSION,
        adapter_version: ADAPTER_VERSION.into(),
        state: ResolveState::Failed,
        workspace_id: workspace.id.clone(),
        component_id: component.id.clone(),
        scope_id: scope.id.clone(),
        runner: scope.runner.clone(),
        scope_root: scope.root.clone(),
        cwd: display_path(cwd),
        runtime,
        runtime_state,
        rootdir: None,
        rootdir_relative: None,
        inipath: None,
        inipath_relative: None,
        testpaths_native: Vec::new(),
        testpaths: Vec::new(),
        addopts: Vec::new(),
        python_files: Vec::new(),
        python_classes: Vec::new(),
        python_functions: Vec::new(),
        markers: Vec::new(),
        plugins: Vec::new(),
        runner_args: vec!["-p".into(), "no:cacheprovider".into()],
        provenance: Vec::new(),
        inputs,
        fingerprint,
        stale: false,
        stale_reason: None,
        error: Some(error),
        resolved_at: now_iso8601(),
    }
}

/// Mark a stored resolution stale when configuration inputs, the adapter
/// version or the effective runtime changed.
pub fn refresh_stale(
    state: &V5State,
    workspace: &Workspace,
    scope: &TestScope,
    resolved: &ResolvedExecution,
) -> Result<ResolvedExecution, HostError> {
    let mut result = resolved.clone();
    let mut reasons: Vec<String> = Vec::new();
    if result.adapter_version != ADAPTER_VERSION {
        reasons.push("pytest 适配器版本变化".into());
    }
    let workspace_root = normalize_existing(Path::new(&workspace.root));
    for input in &result.inputs {
        let path = input_path(&workspace_root, &input.path);
        let current = file_sha256(&path);
        if current != input.sha256 {
            reasons.push(format!("配置文件变化：{}", input.path));
        }
    }
    let report = runtime::detect_python(state, workspace, &result.component_id, &scope.root)?;
    if result.runtime_state != Some(report.state) {
        reasons.push("运行时状态变化".into());
    }
    match (&result.runtime, &report.selected) {
        (Some(old), Some(current)) if runtime_changed(old, current) => {
            reasons.push("运行时/依赖版本变化".into());
        }
        (Some(_), None) => reasons.push("运行时不可用".into()),
        (None, Some(_)) if result.runtime_state != Some(RuntimeState::Ready) => {
            reasons.push("运行时已恢复或变化".into());
        }
        _ => {}
    }
    if reasons.is_empty() {
        result.stale = false;
        result.stale_reason = None;
    } else {
        result.stale = true;
        result.stale_reason = Some(reasons.join("；"));
    }
    Ok(result)
}

fn runtime_changed(left: &RuntimeCandidate, right: &RuntimeCandidate) -> bool {
    left.path != right.path
        || left.source != right.source
        || left.python_version != right.python_version
        || left.pytest_version != right.pytest_version
}

fn configure_python_environment(
    command: &mut Command,
    state: &V5State,
    workspace: &Workspace,
    scope: &TestScope,
    runtime: &RuntimeCandidate,
    output_path: &Path,
    builtin_plugin: &Path,
) {
    if let Some(directory) = Path::new(&runtime.path).parent() {
        let mut paths = vec![directory.to_path_buf()];
        if let Some(existing) = env::var_os("PATH") {
            paths.extend(env::split_paths(&existing));
        }
        if let Ok(joined) = env::join_paths(paths) {
            command.env("PATH", joined);
        }
    }
    let pycache = state
        .scope_dir(&workspace.id, &scope.id)
        .join("cache")
        .join("pyc");
    command.env("PYTHONPYCACHEPREFIX", pycache);
    command.env("AUTOTEST_RESOLVE_OUT", output_path);
    for name in [
        "VIRTUAL_ENV",
        "PYTHONHOME",
        "AUTOTEST_PYTHON",
        "AUTOTEST_STATE_DIR",
        "AUTOTEST_V5_BUILTIN_PLUGIN",
        "AUTOTEST_V5_DATA_ROOT",
        "AUTOTEST_V5_YAML_DIAGNOSTIC",
    ] {
        command.env_remove(name);
    }
    command.env("AUTOTEST_V5_BUILTIN_PLUGIN", builtin_plugin);
}

fn input_fingerprints(
    workspace_root: &Path,
    scope: &TestScope,
    inipath: Option<&Path>,
) -> Vec<InputFingerprint> {
    let mut files: BTreeSet<PathBuf> = BTreeSet::new();
    for file in &scope.config_files {
        files.insert(input_path(workspace_root, file));
    }
    if let Some(config) = &scope.config_path {
        files.insert(input_path(workspace_root, config));
    }
    if let Some(inipath) = inipath {
        files.insert(normalize_existing(inipath));
    }
    files
        .into_iter()
        .map(|path| InputFingerprint {
            path: display_or_relative(workspace_root, &path),
            sha256: file_sha256(&path),
        })
        .collect()
}

fn input_path(workspace_root: &Path, path: &str) -> PathBuf {
    let candidate = Path::new(path);
    if candidate.is_absolute() {
        normalize_existing(candidate)
    } else {
        normalize_existing(&workspace_root.join(candidate))
    }
}

fn file_sha256(path: &Path) -> Option<String> {
    let bytes = fs::read(path).ok()?;
    let digest = Sha256::digest(&bytes);
    Some(
        digest
            .iter()
            .map(|byte| format!("{byte:02x}"))
            .collect::<String>(),
    )
}

fn fingerprint_for(
    workspace: &Workspace,
    runtime: Option<&RuntimeCandidate>,
    rootdir: Option<&Path>,
    inipath: Option<&Path>,
    inputs: &[InputFingerprint],
) -> String {
    let mut hasher = Sha256::new();
    hasher.update(ADAPTER_VERSION.as_bytes());
    hasher.update(workspace.id.as_bytes());
    hasher.update(workspace.root.as_bytes());
    hasher.update(workspace.env_root.as_bytes());
    if let Some(runtime) = runtime {
        hasher.update(runtime.path.as_bytes());
        hasher.update(runtime.python_version.as_deref().unwrap_or("").as_bytes());
        hasher.update(runtime.pytest_version.as_deref().unwrap_or("").as_bytes());
    }
    if let Some(rootdir) = rootdir {
        hasher.update(display_path(rootdir).as_bytes());
    }
    if let Some(inipath) = inipath {
        hasher.update(display_path(inipath).as_bytes());
    }
    for input in inputs {
        hasher.update(input.path.as_bytes());
        hasher.update(input.sha256.as_deref().unwrap_or("missing").as_bytes());
    }
    hasher
        .finalize()
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

fn authorized_roots(workspace_root: &Path, scope: &TestScope) -> Vec<PathBuf> {
    let mut roots = vec![workspace_root.to_path_buf()];
    for external in &scope.external_paths {
        let path = Path::new(external);
        let absolute = if path.is_absolute() {
            path.to_path_buf()
        } else {
            workspace_root.join(path)
        };
        roots.push(normalize_existing(&absolute));
    }
    roots
}

fn is_authorized(workspace_root: &Path, authorized: &[PathBuf], path: &Path) -> bool {
    let path = normalize_with_missing(path);
    let workspace_root = normalize_with_missing(workspace_root);
    if path.starts_with(&workspace_root) {
        return true;
    }
    authorized
        .iter()
        .any(|root| path.starts_with(normalize_with_missing(root)))
}

fn resolve_native_path(rootdir: &Path, value: &str) -> PathBuf {
    let candidate = Path::new(value);
    let path = if candidate.is_absolute() {
        candidate.to_path_buf()
    } else {
        rootdir.join(candidate)
    };
    normalize_with_missing(&path)
}

fn display_or_relative(workspace_root: &Path, path: &Path) -> String {
    relative_if_inside(workspace_root, path).unwrap_or_else(|| display_path(path))
}

fn relative_if_inside(workspace_root: &Path, path: &Path) -> Option<String> {
    let root = normalize_with_missing(workspace_root);
    let path = normalize_with_missing(path);
    let relative = path.strip_prefix(&root).ok()?;
    let display = display_path(relative);
    Some(if display.is_empty() { ".".into() } else { display })
}

fn normalize_existing(path: &Path) -> PathBuf {
    let path = if path.is_absolute() {
        path.to_path_buf()
    } else {
        env::current_dir()
            .map(|cwd| cwd.join(path))
            .unwrap_or_else(|_| path.to_path_buf())
    };
    if let Ok(canonical) = fs::canonicalize(&path) {
        return simplify(canonical);
    }
    normalize_with_missing(&path)
}

fn normalize_with_missing(path: &Path) -> PathBuf {
    let absolute = if path.is_absolute() {
        path.to_path_buf()
    } else {
        env::current_dir()
            .map(|cwd| cwd.join(path))
            .unwrap_or_else(|_| path.to_path_buf())
    };
    if let Ok(canonical) = fs::canonicalize(&absolute) {
        return simplify(canonical);
    }
    // Resolve the nearest existing ancestor, then append the remaining
    // components lexically. This catches symlinked parents for paths that do
    // not exist yet.
    let mut missing: Vec<std::ffi::OsString> = Vec::new();
    let mut current = absolute.as_path();
    loop {
        if let Ok(canonical) = fs::canonicalize(current) {
            let mut result = simplify(canonical);
            for part in missing.iter().rev() {
                result.push(part);
            }
            return result;
        }
        let Some(name) = current.file_name() else {
            break;
        };
        missing.push(name.to_os_string());
        let Some(parent) = current.parent() else {
            break;
        };
        current = parent;
    }
    let mut result = PathBuf::new();
    for component in absolute.components() {
        match component {
            PathComponent::CurDir => {}
            PathComponent::ParentDir => {
                result.pop();
            }
            other => result.push(other.as_os_str()),
        }
    }
    simplify(result)
}

fn simplify(path: PathBuf) -> PathBuf {
    let text = path.to_string_lossy();
    if let Some(rest) = text.strip_prefix(r"\\?\UNC\") {
        return PathBuf::from(format!(r"\\{rest}"));
    }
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

fn trim_output(stderr: &str, stdout: &str) -> String {
    let text = if stderr.trim().is_empty() {
        stdout.trim()
    } else {
        stderr.trim()
    };
    let mut lines: Vec<&str> = text.lines().rev().take(24).collect();
    lines.reverse();
    lines.join("\n")
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::v5::model::{GitKind, ItemStatus, Role, TestScope, Workspace, SCANNER_VERSION};
    use std::sync::atomic::{AtomicU64, Ordering};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_dir(label: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!(
            "autotest-v5-resolve-{label}-{}-{}",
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
        if repo_python.is_file() {
            return Some(repo_python.canonicalize().unwrap_or(repo_python));
        }
        None
    }

    fn workspace(root: &Path) -> Workspace {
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
            components: Vec::new(),
            warnings: Vec::new(),
            stats: Default::default(),
        }
    }

    fn scope(component_id: &str) -> TestScope {
        TestScope {
            id: "scope-test".into(),
            component_id: component_id.into(),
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
        }
    }

    fn add_component(workspace: &mut Workspace) -> String {
        workspace.components.push(Component {
            id: "cmp-test".into(),
            name: "project".into(),
            path: ".".into(),
            role: Role::Business,
            sides: Vec::new(),
            languages: vec!["Python".into()],
            stacks: vec!["pytest".into()],
            manifests: Vec::new(),
            vcs: Default::default(),
            test_scopes: vec![scope("cmp-test")],
            confidence: 1.0,
            evidence: Vec::new(),
            status: ItemStatus::Present,
            override_source: false,
            package_name: None,
            version: None,
        });
        "cmp-test".into()
    }

    #[test]
    fn native_resolution_reads_pytest_ini_and_pyproject_precedence() {
        let Some(python) = usable_python() else {
            return;
        };
        let root = temp_dir("native");
        write(
            &root,
            "pytest.ini",
            "[pytest]\ntestpaths = tests\nmarkers =\n    smoke: smoke tests\n",
        );
        write(
            &root,
            "pyproject.toml",
            "[tool.pytest.ini_options]\ntestpaths = [\"other\"]\n",
        );
        write(&root, "tests/test_a.py", "def test_a():\n    assert True\n");
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        let mut workspace = workspace(&root);
        add_component(&mut workspace);
        let scope_id = workspace.components[0].test_scopes[0].id.clone();
        // Probe through the production runtime selector; the development venv
        // is the project runtime in the checkout's own tests.
        let file = runtime::load_runtime_file(&state, &workspace.id).unwrap();
        let _ = file;
        // An explicit choice makes this unit test deterministic on machines
        // where the repository venv is not the interpreted process.
        let report = runtime::select_python(
            &state,
            &workspace,
            "cmp-test",
            Some(&display_path(&python)),
            ".",
        )
        .expect("select");
        assert!(report.is_ready());
        let resolved = resolve_scope(&state, &workspace, &scope_id).expect("resolve");
        assert_eq!(resolved.state, ResolveState::Resolved);
        assert_eq!(resolved.adapter_version, ADAPTER_VERSION);
        assert!(resolved.rootdir_relative.as_deref() == Some("."));
        assert_eq!(resolved.inipath_relative.as_deref(), Some("pytest.ini"));
        assert_eq!(resolved.testpaths, vec!["tests"]);
        assert!(resolved.markers.iter().any(|marker| marker.name == "smoke"));
        assert!(resolved.inputs.iter().any(|input| input.path == "pytest.ini"));
        let scope = workspace.components[0].test_scopes[0].clone();
        write(
            &root,
            "pytest.ini",
            "[pytest]\ntestpaths = tests\nmarkers =\n    smoke: smoke tests\n    nightly: nightly\n",
        );
        let stale = refresh_stale(&state, &workspace, &scope, &resolved).expect("stale check");
        assert!(stale.stale);
        assert!(stale
            .stale_reason
            .as_deref()
            .unwrap_or("")
            .contains("pytest.ini"));
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn rootdir_outside_the_workspace_requires_authorization() {
        let Some(python) = usable_python() else {
            return;
        };
        let outer = temp_dir("outer");
        write(&outer, "pytest.ini", "[pytest]\n");
        let inner = outer.join("project");
        fs::create_dir_all(&inner).unwrap();
        write(&inner, "tests/test_a.py", "def test_a():\n    pass\n");
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        let mut workspace = workspace(&inner);
        add_component(&mut workspace);
        runtime::select_python(
            &state,
            &workspace,
            "cmp-test",
            Some(&display_path(&python)),
            ".",
        )
        .unwrap();
        let scope_id = workspace.components[0].test_scopes[0].id.clone();
        let resolved = resolve_scope(&state, &workspace, &scope_id).expect("resolve");
        assert_eq!(resolved.state, ResolveState::Failed);
        let error = resolved.error.expect("error");
        assert_eq!(error.code, "E_V5_PATH_OUTSIDE");
        let _ = fs::remove_dir_all(&outer);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn missing_runtime_is_recorded_as_failed_resolution() {
        let root = temp_dir("runtime-missing");
        write(&root, "pytest.ini", "[pytest]\n");
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        let mut workspace = workspace(&root);
        add_component(&mut workspace);
        let scope_id = workspace.components[0].test_scopes[0].id.clone();
        // A project venv with no interpreter must fail closed.
        fs::create_dir_all(root.join(".venv")).unwrap();
        fs::write(root.join(".venv").join("pyvenv.cfg"), "home = nowhere\n").unwrap();
        let resolved = resolve_scope(&state, &workspace, &scope_id).expect("resolve");
        assert_eq!(resolved.state, ResolveState::Failed);
        assert_eq!(resolved.error.unwrap().code, "E_V5_RUNTIME");
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }
}
