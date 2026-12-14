//! Rust host core: the desktop-generic half of the application.
//!
//! The architecture decision (see `docs/host-architecture-v3.md`) is that the
//! Tauri process owns everything that does not need to know a test language —
//! files, paths, watching, Git, the run ledger and the projection cache — and
//! the only process boundary left is the per-`project × engine` adapter.
//!
//! The modules below implement that ownership bottom-up: framing and the adapter
//! process, then the text/path/file/git services, then project + manifest +
//! trust, and finally the host project state that ties them together. The typed
//! commands expose the same state to the WebView.

use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

use serde_json::{json, Value};
use tauri::{Manager, State};

use autotest_host_core::appdata;
use autotest_host_core::error::HostError;
use autotest_host_core::fs;
use autotest_host_core::state::HostProject;
use autotest_host_core::supervisor::{AdapterStatus, AdapterSupervisor};
use autotest_host_core::workspace::Workspace;

/// Tauri-managed host state (cheap to clone; all fields live behind one `Arc`).
#[derive(Clone)]
pub struct HostState {
    inner: Arc<Inner>,
}

struct Inner {
    adapter: AdapterSupervisor,
    project: Mutex<Option<Arc<HostProject>>>,
    workspace: Mutex<Option<Arc<Workspace>>>,
    /// Set in `setup`; workspace events are forwarded to the WebView through it.
    app: Mutex<Option<tauri::AppHandle>>,
    /// Whether the legacy `rpc` channel is served by the host for
    /// `fs.*` / `git.status` (default off: the Python sidecar keeps answering
    /// until the switch is proven).
    host_fs: bool,
    /// Writes have their own switch: `edit.undo` still lives in the sidecar, and
    /// a save that bypassed the undo snapshot would be a silent regression.
    host_fs_write: bool,
    /// Serve `workspace.*` / `workspace.data.rows` from the host. Off by default
    /// until the frontend is verified against it (`AUTOTEST_HOST_WORKSPACE=1`).
    host_workspace: bool,
}

impl Default for HostState {
    fn default() -> Self {
        Self {
            inner: Arc::new(Inner {
                adapter: AdapterSupervisor::default(),
                project: Mutex::new(None),
                workspace: Mutex::new(None),
                app: Mutex::new(None),
                host_fs: host_fs_default(),
                host_fs_write: host_fs_write_default(),
                host_workspace: host_workspace_flag(),
            }),
        }
    }
}

#[cfg(test)]
impl HostState {
    fn with_project(project: HostProject, host_fs: bool) -> Self {
        Self {
            inner: Arc::new(Inner {
                adapter: AdapterSupervisor::default(),
                project: Mutex::new(Some(Arc::new(project))),
                workspace: Mutex::new(None),
                app: Mutex::new(None),
                host_fs,
                host_fs_write: true,
                host_workspace: true,
            }),
        }
    }
}

impl HostState {
    pub fn adapter(&self) -> &AdapterSupervisor {
        &self.inner.adapter
    }

    /// Let the host forward workspace notifications to the WebView.
    pub fn attach_app(&self, app: tauri::AppHandle) {
        *self
            .inner
            .app
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner()) = Some(app);
    }

    /// Open a project: descriptor + engine + trust + path policy.
    pub fn open_project(
        &self,
        path: &str,
        builtin_candidates: &[PathBuf],
    ) -> Result<Value, HostError> {
        let app_data = appdata::default_app_data();
        let mut project = HostProject::open_or_materialize(
            Path::new(path),
            &app_data,
            builtin_candidates,
        )?;
        // The bundled engine is app code: mirror the sidecar's `ensure_bundled`
        // and sign its trust record so a fresh app-data directory can edit/run.
        if let Some(manifest) = project.engine.as_ref() {
            if manifest.id == "builtin-pytest" && !project.trust.ok {
                let trust = autotest_host_core::trust::EngineTrust::new(&app_data);
                let _ = trust.trust(
                    manifest,
                    autotest_host_core::trust::TrustScope::Installed,
                    "bundled",
                );
                project.trust = trust.check(
                    manifest,
                    autotest_host_core::trust::TrustScope::Installed,
                );
            }
        }
        let project = Arc::new(project);
        let description = project.describe();
        let workspace = Arc::new(Workspace::new(Arc::clone(&project), None));
        if let Some(app) = self
            .inner
            .app
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .clone()
        {
            let app_for_events = app.clone();
            workspace.set_event_sink(Arc::new(move |_event: &str, payload: Value| {
                use tauri::Emitter;
                let _ = app_for_events.emit("host:event", payload);
            }));
        }
        workspace.start_watching();
        *lock_project(&self.inner.project) = Some(project);
        *self
            .inner
            .workspace
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner()) = Some(workspace);
        Ok(description)
    }

    pub fn close_project(&self) {
        if let Some(workspace) = self
            .inner
            .workspace
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .take()
        {
            workspace.close();
        }
        *lock_project(&self.inner.project) = None;
    }

    pub fn project(&self) -> Option<Arc<HostProject>> {
        lock_project(&self.inner.project).clone()
    }

    pub fn project_status(&self) -> Option<Value> {
        self.project().map(|project| project.describe())
    }

    pub fn workspace(&self) -> Option<Arc<Workspace>> {
        self.inner
            .workspace
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .clone()
    }

    /// Mirror a sidecar call the host can answer itself (after success).
    ///
    /// `builtin_candidates` lets the caller add the packaged resource directory;
    /// without it a release build could not resolve the bundled engine and would
    /// simply keep forwarding to the sidecar.
    pub fn observe(&self, method: &str, params: &Value, builtin_candidates: &[PathBuf]) {
        match method {
            "project.open" => {
                // Close first: if mirroring the new project fails, the host must
                // not keep answering for the previous one.
                self.close_project();
                if let Some(path) = params.get("path").and_then(Value::as_str) {
                    if let Err(error) = self.open_project(path, builtin_candidates) {
                        crate::logging::log(
                            "WARN",
                            "host",
                            &format!("宿主项目状态同步失败：{}（{}）", error.message, error.code),
                        );
                    }
                }
            }
            "project.close" => self.close_project(),
            _ => {}
        }
    }

    /// Answer `fs.*` / `git.status` from the host when enabled and a project is
    /// open; `None` means "forward to the sidecar".
    pub fn try_handle(&self, method: &str, params: &Value) -> Option<Result<Value, HostError>> {
        if self.inner.host_workspace {
            if let Some(result) = self.try_workspace(method, params) {
                return Some(result);
            }
        }
        if !self.inner.host_fs {
            return None;
        }
        let project = self.project()?;
        let root_id = params
            .get("rootId")
            .and_then(Value::as_str)
            .or_else(|| params.get("root").and_then(Value::as_str));

        match method {
            "git.status" => return Some(Ok(project.git_status())),
            "git.diff" => {
                let path = required_str(params, "path")?;
                return Some(project.git_diff(root_id, path));
            }
            "fs.stat" => {
                let path = required_str(params, "path")?;
                return Some(project.fs_stat(root_id, path));
            }
            "fs.readText" => {
                let path = required_str(params, "path")?;
                return Some(project.fs_read_text(root_id, path));
            }
            "fs.list" => {
                let path = params.get("path").and_then(Value::as_str).unwrap_or(".");
                let recursive = params
                    .get("recursive")
                    .and_then(Value::as_bool)
                    .unwrap_or(false);
                let globs: Vec<String> = params
                    .get("globs")
                    .and_then(Value::as_array)
                    .map(|items| {
                        items
                            .iter()
                            .filter_map(|item| item.as_str().map(str::to_string))
                            .collect()
                    })
                    .unwrap_or_default();
                let limit = params
                    .get("limit")
                    .and_then(Value::as_u64)
                    .unwrap_or(fs::MAX_LIST_LIMIT as u64) as usize;
                return Some(project.fs_list(root_id, path, recursive, &globs, limit));
            }
            "fs.writeText" => {
                if !self.inner.host_fs_write {
                    return None;
                }
                let path = required_str(params, "path")?;
                let text = match params.get("text").and_then(Value::as_str) {
                    Some(text) => text,
                    None => return Some(Err(HostError::invalid_params("text 必须是字符串"))),
                };
                let expected = params.get("expectedVersion").and_then(Value::as_str);
                let clear_read_only = params
                    .get("clearReadOnly")
                    .and_then(Value::as_bool)
                    .unwrap_or(false);
                return Some(project.fs_write_text(root_id, path, text, expected, clear_read_only));
            }
            "edit.undo" => {
                if !self.inner.host_fs_write {
                    return None;
                }
                let path = required_str(params, "path")?;
                return Some(project.undo(root_id, path));
            }
            _ => {}
        }
        None
    }

    /// Serve the workspace methods the host implements; `None` forwards to the
    /// sidecar (runs/ledger/status details are still Python-owned).
    fn try_workspace(&self, method: &str, params: &Value) -> Option<Result<Value, HostError>> {
        let workspace = self.workspace()?;
        match method {
            "workspace.open" => Some(Ok(workspace.open())),
            "workspace.status" => Some(Ok(workspace.status())),
            "workspace.get" => {
                let kind = required_str(params, "kind")?;
                let since = params.get("since").and_then(Value::as_str);
                Some(workspace.get(kind, since))
            }
            "workspace.unit" => {
                let uri = required_str(params, "uri")?;
                Some(workspace.unit(uri))
            }
            "workspace.data.rows" => {
                let ids: Vec<String> = params
                    .get("ids")
                    .and_then(Value::as_array)
                    .map(|items| {
                        items
                            .iter()
                            .filter_map(|item| item.as_str().map(str::to_string))
                            .collect()
                    })
                    .unwrap_or_default();
                let offset = params.get("offset").and_then(Value::as_u64).unwrap_or(0);
                let limit = params.get("limit").and_then(Value::as_u64).unwrap_or(200);
                Some(workspace.data_rows(&ids, offset, limit))
            }
            "workspace.delta" => Some(Ok(workspace.delta(params.get("since"), "sync"))),
            "workspace.refresh" => {
                let kinds: Option<Vec<String>> = params
                    .get("kinds")
                    .and_then(Value::as_array)
                    .map(|items| {
                        items
                            .iter()
                            .filter_map(|item| item.as_str().map(str::to_string))
                            .collect()
                    });
                Some(workspace.refresh_delta(kinds.as_deref()))
            }
            "workspace.diagnostics" => Some(Ok(workspace.diagnostics())),
            "workspace.runs" | "run.history" => {
                let limit = params
                    .get("limit")
                    .and_then(Value::as_u64)
                    .unwrap_or(50)
                    .clamp(1, 200) as usize;
                let since = params.get("since").and_then(Value::as_str);
                Some(Ok(workspace.runs(limit, since)))
            }
            "run.list" => {
                let limit = params
                    .get("limit")
                    .and_then(Value::as_u64)
                    .unwrap_or(20)
                    .clamp(1, 200) as usize;
                Some(Ok(workspace.recent_runs(limit)))
            }
            "run.latest" => Some(Ok(workspace.latest_run())),
            "project.roots" => Some(Ok(workspace.project_roots())),
            "project.info" => Some(Ok(workspace.project_info())),
            "project.config.set" => {
                if let Some(path) = params.get("path").and_then(Value::as_str) {
                    let current = workspace.project().root.to_string_lossy();
                    if path != current {
                        return None;
                    }
                }
                let engine_id = params.get("engineId").and_then(Value::as_str);
                let roots = params.get("roots").and_then(Value::as_array)?;
                let python = if params.get("python").is_some() {
                    Some(
                        params
                            .get("python")
                            .and_then(Value::as_str)
                            .map(str::to_string),
                    )
                } else {
                    None
                };
                Some(workspace.save_project_config(engine_id, roots, python))
            }
            "project.paths" => {
                let path = required_str(params, "path")?;
                let paths = params.get("paths").and_then(Value::as_array)?;
                Some(autotest_host_core::project::check_project_paths(
                    std::path::Path::new(path),
                    paths,
                ))
            }
            "project.validate" => {
                if let Some(path) = params.get("path").and_then(Value::as_str) {
                    let current = workspace.project().root.to_string_lossy();
                    if path != current {
                        return None;
                    }
                }
                Some(Ok(workspace.validate_project()))
            }
            "project.python.detect" => {
                if let Some(path) = params.get("path").and_then(Value::as_str) {
                    let current = workspace.project().root.to_string_lossy();
                    if path != current {
                        return None;
                    }
                }
                Some(Ok(workspace.detect_python()))
            }
            "project.python.repair" => {
                if let Some(path) = params.get("path").and_then(Value::as_str) {
                    let current = workspace.project().root.to_string_lossy();
                    if path != current {
                        return None;
                    }
                }
                let install = params
                    .get("install")
                    .and_then(Value::as_bool)
                    .unwrap_or(false);
                Some(workspace.repair_python(install))
            }
            "project.scan" => {
                let path = required_str(params, "path")?;
                let engine_id = params.get("engineId").and_then(Value::as_str);
                Some(autotest_host_core::scan::scan_project(
                    std::path::Path::new(path),
                    engine_id,
                    &workspace.project().app_data,
                ))
            }
            "run.import" => {
                let dir = required_str(params, "dir")?;
                let format = params.get("format").and_then(Value::as_str);
                let label = params.get("label").and_then(Value::as_str).unwrap_or("");
                Some(workspace.import_run(dir, format, label))
            }
            "run.status" => {
                let run_id = required_str(params, "runId")?;
                workspace.run_status_live(run_id).map(Ok)
            }
            "run.log" => {
                let run_id = required_str(params, "runId")?;
                workspace.run_log_live(run_id).map(Ok)
            }
            "run.attachment" => {
                let run_id = required_str(params, "runId")?;
                let path = required_str(params, "path")?;
                Some(workspace.run_attachment(run_id, path))
            }
            "run.start" => {
                if !workspace.can_host_run() {
                    return None;
                }
                Some(workspace.start_run(params))
            }
            "run.cancel" => {
                let run_id = required_str(params, "runId")?;
                workspace.cancel_run(run_id)
            }
            "watch.status" => Some(Ok(workspace.watch_status())),
            "workspace.git" => self.project().map(|project| Ok(project.git_status())),
            "workspace.close" => {
                workspace.close();
                Some(Ok(json!({ "ok": true })))
            }
            _ => None,
        }
    }
}

fn required_str<'a>(params: &'a Value, key: &str) -> Option<&'a str> {
    params.get(key).and_then(Value::as_str)
}

fn lock_project(
    project: &Mutex<Option<Arc<HostProject>>>,
) -> std::sync::MutexGuard<'_, Option<Arc<HostProject>>> {
    project
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

fn parse_host_fs_flag(value: &str) -> bool {
    matches!(
        value.trim().to_ascii_lowercase().as_str(),
        "1" | "true" | "yes" | "on"
    )
}

/// `fs.*` / `git.status` reads are served by the host unless explicitly turned
/// off (`AUTOTEST_HOST_FS=0`); parity with the sidecar is enforced by
/// `host::parity`.
fn host_fs_default() -> bool {
    match std::env::var("AUTOTEST_HOST_FS") {
        Ok(raw) => parse_host_fs_flag(&raw),
        Err(_) => true,
    }
}

/// Writes (and `edit.undo`) are served by the host too; the snapshot format is
/// shared with the sidecar, so either side can undo. `AUTOTEST_HOST_FS_WRITE=0`
/// keeps them in Python while bisecting a regression.
fn host_fs_write_default() -> bool {
    match std::env::var("AUTOTEST_HOST_FS_WRITE") {
        Ok(raw) => parse_host_fs_flag(&raw),
        Err(_) => true,
    }
}

/// `AUTOTEST_HOST_WORKSPACE=1` serves `workspace.*` reads from the host;
/// default off until the frontend path is verified end to end.
fn host_workspace_flag() -> bool {
    match std::env::var("AUTOTEST_HOST_WORKSPACE") {
        Ok(raw) => parse_host_fs_flag(&raw),
        Err(_) => false,
    }
}

fn project_or_error(state: &HostState) -> Result<Arc<HostProject>, HostError> {
    state.project().ok_or_else(|| {
        HostError::new(
            "E_PROJECT_NOT_FOUND",
            "尚未打开项目：先调用 host_project_open",
        )
    })
}

fn workspace_or_error(state: &HostState) -> Result<Arc<Workspace>, HostError> {
    state
        .workspace()
        .ok_or_else(|| HostError::new("E_NO_PROVIDER", "尚未打开工作区：先调用 host_project_open"))
}

/// Packaged builds ship the bundled engine as a resource; development builds use
/// the checkout (see [`appdata::builtin_engine_root`]).
pub(crate) fn builtin_candidates(app: &tauri::AppHandle) -> Vec<PathBuf> {
    let mut candidates = Vec::new();
    if let Ok(resources) = app.path().resource_dir() {
        candidates.push(resources.join("engines").join("builtin-pytest"));
        candidates.push(resources.join("engines").join("builtin"));
    }
    candidates
}

// ---------------------------------------------------------------------------
// Adapter commands
// ---------------------------------------------------------------------------

/// Current adapter state. Never blocks: a poll during `hello` reports
/// `starting` instead of waiting for the handshake.
#[tauri::command]
pub fn host_adapter_status(state: State<'_, HostState>) -> AdapterStatus {
    state.adapter().status()
}

/// Lazily start the adapter (first call does the spawn + `hello`).
#[tauri::command]
pub async fn host_adapter_start(state: State<'_, HostState>) -> Result<AdapterStatus, HostError> {
    let supervisor = state.adapter().clone();
    run_blocking(move || {
        supervisor.ensure_started()?;
        Ok(supervisor.status())
    })
    .await
}

/// Stop the current child (if any) and start a fresh one.
#[tauri::command]
pub async fn host_adapter_restart(state: State<'_, HostState>) -> Result<AdapterStatus, HostError> {
    let supervisor = state.adapter().clone();
    run_blocking(move || supervisor.restart()).await
}

/// Stop the current child without starting a new one.
#[tauri::command]
pub async fn host_adapter_shutdown(
    state: State<'_, HostState>,
) -> Result<AdapterStatus, HostError> {
    let supervisor = state.adapter().clone();
    run_blocking(move || {
        supervisor.shutdown();
        Ok(supervisor.status())
    })
    .await
}

// ---------------------------------------------------------------------------
// Project / file / git commands
// ---------------------------------------------------------------------------

/// Open the project at `path` in the host and return its description.
#[tauri::command]
pub async fn host_project_open(
    app: tauri::AppHandle,
    state: State<'_, HostState>,
    path: String,
    engine_id: Option<String>,
) -> Result<Value, HostError> {
    let host = state.inner().clone();
    let candidates = builtin_candidates(&app);
    run_blocking(move || {
        if let Some(engine_id) = engine_id.filter(|id| !id.trim().is_empty()) {
            let declared = autotest_host_core::project::load_project_file(std::path::Path::new(&path))
                .ok()
                .flatten()
                .and_then(|file| file.engine_id);
            if declared.as_deref() != Some(engine_id.as_str()) {
                return Err(HostError::new(
                    "E_UNSUPPORTED",
                    "宿主不改变项目绑定的引擎，交给 sidecar 处理",
                ));
            }
        }
        host.open_project(&path, &candidates)?;
        let workspace = host
            .workspace()
            .ok_or_else(|| HostError::new("E_NO_PROVIDER", "宿主工作区未初始化"))?;
        let summary = workspace.project_summary();
        let name = summary
            .get("name")
            .and_then(Value::as_str)
            .unwrap_or("project")
            .to_string();
        let root = workspace.project().root.clone();
        autotest_host_core::session_state::SessionState::load(
            autotest_host_core::session_state::default_path(),
        )
        .remember_project(&root, &name);
        Ok(json!({
            "schemaVersion": 2,
            "project": summary,
        }))
    })
    .await
}

/// Close the host's project state (the sidecar call is separate).
#[tauri::command]
pub fn host_project_close(state: State<'_, HostState>) -> Result<Value, HostError> {
    state.close_project();
    autotest_host_core::session_state::SessionState::load(
        autotest_host_core::session_state::default_path(),
    )
    .clear_current();
    Ok(json!({ "ok": true }))
}

/// The host's current project description, or `null`.
#[tauri::command]
pub fn host_project_status(state: State<'_, HostState>) -> Option<Value> {
    state.project_status()
}

#[tauri::command]
pub fn host_project_recent() -> Result<Value, HostError> {
    let state = autotest_host_core::session_state::SessionState::load(
        autotest_host_core::session_state::default_path(),
    );
    Ok(json!({
        "recent": state.recent(),
        "current": state.current(),
    }))
}

#[tauri::command]
pub fn host_project_roots(state: State<'_, HostState>) -> Result<Value, HostError> {
    Ok(workspace_or_error(&state)?.project_roots())
}

#[tauri::command]
pub fn host_project_info(state: State<'_, HostState>) -> Result<Value, HostError> {
    Ok(workspace_or_error(&state)?.project_info())
}

#[tauri::command]
pub fn host_project_config_set(
    state: State<'_, HostState>,
    engine_id: Option<String>,
    roots: Vec<Value>,
    python_present: bool,
    python: Option<String>,
    path: Option<String>,
) -> Result<Value, HostError> {
    let workspace = workspace_or_error(&state)?;
    if let Some(path) = path.as_deref() {
        let current = workspace.project().root.to_string_lossy();
        if path != current {
            return Err(HostError::new(
                "E_UNSUPPORTED",
                "project.config.set 只能修改当前打开的项目",
            ));
        }
    }
    let python = if python_present { Some(python) } else { None };
    workspace.save_project_config(engine_id.as_deref(), &roots, python)
}

#[tauri::command]
pub fn host_project_paths(path: String, paths: Vec<Value>) -> Result<Value, HostError> {
    autotest_host_core::project::check_project_paths(std::path::Path::new(&path), &paths)
}

#[tauri::command]
pub fn host_project_validate(
    app: tauri::AppHandle,
    state: State<'_, HostState>,
    path: Option<String>,
) -> Result<Value, HostError> {
    let workspace = workspace_or_error(&state)?;
    if let Some(path) = path.as_deref() {
        let current = workspace.project().root.to_string_lossy();
        if path != current {
            let root = std::path::Path::new(path);
            if !autotest_host_core::project::project_file_path(root).is_file() {
                return Err(HostError::new(
                    "E_UNSUPPORTED",
                    "宿主只校验已有 descriptor 的项目",
                ));
            }
            let candidates = builtin_candidates(&app);
            let host = Arc::new(HostProject::open(
                root,
                &autotest_host_core::appdata::default_app_data(),
                &candidates,
            )?);
            let temporary = Workspace::new(host, None);
            return Ok(temporary.validate_project());
        }
    }
    Ok(workspace.validate_project())
}

#[tauri::command]
pub fn host_project_python_detect(
    state: State<'_, HostState>,
    path: Option<String>,
) -> Result<Value, HostError> {
    let workspace = workspace_or_error(&state)?;
    if let Some(path) = path.as_deref() {
        let current = workspace.project().root.to_string_lossy();
        if path != current {
            return Err(HostError::new(
                "E_UNSUPPORTED",
                "project.python.detect 只能检测当前打开的项目",
            ));
        }
    }
    Ok(workspace.detect_python())
}

#[tauri::command]
pub fn host_project_python_repair(
    state: State<'_, HostState>,
    install: bool,
    path: Option<String>,
) -> Result<Value, HostError> {
    let workspace = workspace_or_error(&state)?;
    if let Some(path) = path.as_deref() {
        let current = workspace.project().root.to_string_lossy();
        if path != current {
            return Err(HostError::new(
                "E_UNSUPPORTED",
                "project.python.repair 只能修复当前打开的项目",
            ));
        }
    }
    workspace.repair_python(install)
}

#[tauri::command]
pub fn host_project_scan(path: String, engine_id: Option<String>) -> Result<Value, HostError> {
    autotest_host_core::scan::scan_project(
        std::path::Path::new(&path),
        engine_id.as_deref(),
        &autotest_host_core::appdata::default_app_data(),
    )
}

#[tauri::command]
pub fn host_fs_stat(
    state: State<'_, HostState>,
    root_id: Option<String>,
    path: String,
) -> Result<Value, HostError> {
    project_or_error(&state)?.fs_stat(root_id.as_deref(), &path)
}

#[tauri::command]
pub fn host_fs_read_text(
    state: State<'_, HostState>,
    root_id: Option<String>,
    path: String,
) -> Result<Value, HostError> {
    project_or_error(&state)?.fs_read_text(root_id.as_deref(), &path)
}

#[tauri::command]
pub fn host_fs_list(
    state: State<'_, HostState>,
    root_id: Option<String>,
    path: Option<String>,
    recursive: Option<bool>,
    globs: Option<Vec<String>>,
    limit: Option<u64>,
) -> Result<Value, HostError> {
    let project = project_or_error(&state)?;
    project.fs_list(
        root_id.as_deref(),
        path.as_deref().unwrap_or("."),
        recursive.unwrap_or(false),
        &globs.unwrap_or_default(),
        limit.unwrap_or(fs::MAX_LIST_LIMIT as u64) as usize,
    )
}

#[tauri::command]
pub fn host_fs_write_text(
    state: State<'_, HostState>,
    root_id: Option<String>,
    path: String,
    text: String,
    expected_version: Option<String>,
    clear_read_only: Option<bool>,
) -> Result<Value, HostError> {
    project_or_error(&state)?.fs_write_text(
        root_id.as_deref(),
        &path,
        &text,
        expected_version.as_deref(),
        clear_read_only.unwrap_or(false),
    )
}

#[tauri::command]
pub fn host_edit_undo(
    state: State<'_, HostState>,
    root_id: Option<String>,
    path: String,
) -> Result<Value, HostError> {
    project_or_error(&state)?.undo(root_id.as_deref(), &path)
}

#[tauri::command]
pub fn host_draft_save(
    state: State<'_, HostState>,
    path: String,
    text: String,
    version: Option<String>,
) -> Result<Value, HostError> {
    workspace_or_error(&state)?.draft_save(&path, &text, version.as_deref())
}

#[tauri::command]
pub fn host_draft_get(state: State<'_, HostState>, path: String) -> Result<Value, HostError> {
    Ok(workspace_or_error(&state)?.draft_get(&path))
}

#[tauri::command]
pub fn host_draft_list(state: State<'_, HostState>) -> Result<Value, HostError> {
    Ok(workspace_or_error(&state)?.draft_list())
}

#[tauri::command]
pub fn host_draft_clear(state: State<'_, HostState>, path: String) -> Result<Value, HostError> {
    workspace_or_error(&state)?.draft_clear(&path)
}

#[tauri::command]
pub fn host_git_diff(
    state: State<'_, HostState>,
    path: Option<String>,
    root_id: Option<String>,
) -> Result<Value, HostError> {
    let project = project_or_error(&state)?;
    match path {
        Some(path) => project.git_diff(root_id.as_deref(), &path),
        None => Ok(autotest_host_core::git::diff(&project.root, None)),
    }
}

#[tauri::command]
pub fn host_case_templates(state: State<'_, HostState>) -> Result<Value, HostError> {
    Ok(workspace_or_error(&state)?.case_templates())
}

#[tauri::command]
pub fn host_case_create(
    state: State<'_, HostState>,
    template_id: String,
    fields: Option<serde_json::Map<String, Value>>,
    target: Option<String>,
    root_id: Option<String>,
) -> Result<Value, HostError> {
    let workspace = workspace_or_error(&state)?;
    workspace.case_create(
        &template_id,
        &fields.unwrap_or_default(),
        target.as_deref(),
        root_id.as_deref(),
    )
}

#[tauri::command]
pub fn host_case_validate(
    state: State<'_, HostState>,
    path: String,
    text: Option<String>,
    level: Option<String>,
    root_id: Option<String>,
) -> Result<Value, HostError> {
    let workspace = workspace_or_error(&state)?;
    workspace.case_validate(&path, text.as_deref(), level.as_deref(), root_id.as_deref())
}

#[tauri::command]
pub async fn host_git_status(state: State<'_, HostState>) -> Result<Value, HostError> {
    let project = project_or_error(&state)?;
    run_blocking(move || Ok(project.git_status())).await
}

// ---------------------------------------------------------------------------
// Workspace commands
// ---------------------------------------------------------------------------

#[tauri::command]
pub fn host_workspace_open(state: State<'_, HostState>) -> Result<Value, HostError> {
    Ok(workspace_or_error(&state)?.open())
}

#[tauri::command]
pub fn host_workspace_status(state: State<'_, HostState>) -> Result<Value, HostError> {
    Ok(workspace_or_error(&state)?.status())
}

/// Slim projection for one kind; the first call starts the analyzer.
#[tauri::command]
pub async fn host_workspace_get(
    state: State<'_, HostState>,
    kind: String,
    since: Option<String>,
) -> Result<Value, HostError> {
    let workspace = workspace_or_error(&state)?;
    run_blocking(move || workspace.get(&kind, since.as_deref())).await
}

#[tauri::command]
pub fn host_workspace_unit(state: State<'_, HostState>, uri: String) -> Result<Value, HostError> {
    workspace_or_error(&state)?.unit(&uri)
}

/// Lazy data rows (`workspace.data.rows`).
#[tauri::command]
pub async fn host_workspace_rows(
    state: State<'_, HostState>,
    groups: Vec<Value>,
) -> Result<Value, HostError> {
    let workspace = workspace_or_error(&state)?;
    run_blocking(move || workspace.rows(&groups)).await
}

#[tauri::command]
pub fn host_workspace_refresh(
    state: State<'_, HostState>,
    kinds: Option<Vec<String>>,
) -> Result<Value, HostError> {
    let workspace = workspace_or_error(&state)?;
    workspace.refresh_delta(kinds.as_deref())
}

#[tauri::command]
pub fn host_workspace_delta(
    state: State<'_, HostState>,
    since: Option<Value>,
    reason: Option<String>,
) -> Result<Value, HostError> {
    Ok(workspace_or_error(&state)?.delta(since.as_ref(), reason.as_deref().unwrap_or("sync")))
}

#[tauri::command]
pub async fn host_workspace_data_rows(
    state: State<'_, HostState>,
    ids: Vec<String>,
    offset: Option<u64>,
    limit: Option<u64>,
) -> Result<Value, HostError> {
    let workspace = workspace_or_error(&state)?;
    run_blocking(move || workspace.data_rows(&ids, offset.unwrap_or(0), limit.unwrap_or(200))).await
}

#[tauri::command]
pub fn host_workspace_diagnostics(state: State<'_, HostState>) -> Result<Value, HostError> {
    Ok(workspace_or_error(&state)?.diagnostics())
}

#[tauri::command]
pub fn host_workspace_watch_status(state: State<'_, HostState>) -> Result<Value, HostError> {
    Ok(workspace_or_error(&state)?.watch_status())
}

#[tauri::command]
pub async fn host_workspace_git(state: State<'_, HostState>) -> Result<Value, HostError> {
    let project = project_or_error(&state)?;
    run_blocking(move || Ok(project.git_status())).await
}

#[tauri::command]
pub fn host_workspace_close(state: State<'_, HostState>) -> Result<Value, HostError> {
    workspace_or_error(&state)?.close();
    Ok(json!({ "ok": true }))
}

#[tauri::command]
pub fn host_workspace_runs(
    state: State<'_, HostState>,
    limit: Option<u64>,
    since: Option<String>,
) -> Result<Value, HostError> {
    Ok(workspace_or_error(&state)?.runs(
        limit.unwrap_or(50).clamp(1, 200) as usize,
        since.as_deref(),
    ))
}

#[tauri::command]
pub async fn host_run_import(
    state: State<'_, HostState>,
    dir: String,
    format: Option<String>,
    label: Option<String>,
) -> Result<Value, HostError> {
    let workspace = workspace_or_error(&state)?;
    run_blocking(move || {
        workspace.import_run(&dir, format.as_deref(), label.as_deref().unwrap_or(""))
    })
    .await
}

#[tauri::command]
pub fn host_run_status(
    state: State<'_, HostState>,
    run_id: String,
) -> Result<Option<Value>, HostError> {
    Ok(workspace_or_error(&state)?.run_status_live(&run_id))
}

#[tauri::command]
pub fn host_run_log(
    state: State<'_, HostState>,
    run_id: String,
) -> Result<Option<Value>, HostError> {
    Ok(workspace_or_error(&state)?.run_log_live(&run_id))
}

#[tauri::command]
pub fn host_run_start(
    state: State<'_, HostState>,
    targets: Option<Vec<String>>,
    filters: Option<Value>,
    env: Option<String>,
    timeout_sec: Option<u64>,
    label: Option<String>,
) -> Result<Value, HostError> {
    let workspace = workspace_or_error(&state)?;
    let params = json!({
        "targets": targets.unwrap_or_default(),
        "filters": filters.unwrap_or(json!({})),
        "env": env,
        "timeoutSec": timeout_sec.unwrap_or(1800),
        "label": label.unwrap_or_else(|| "运行".to_string()),
    });
    workspace.start_run(&params)
}

#[tauri::command]
pub fn host_run_cancel(
    state: State<'_, HostState>,
    run_id: String,
) -> Result<Option<Value>, HostError> {
    let workspace = workspace_or_error(&state)?;
    Ok(workspace.cancel_run(&run_id).transpose()?)
}

#[tauri::command]
pub fn host_run_attachment(
    state: State<'_, HostState>,
    run_id: String,
    path: String,
) -> Result<Value, HostError> {
    workspace_or_error(&state)?.run_attachment(&run_id, &path)
}

#[tauri::command]
pub fn host_run_list(state: State<'_, HostState>, limit: Option<u64>) -> Result<Value, HostError> {
    Ok(workspace_or_error(&state)?
        .recent_runs(limit.unwrap_or(20).clamp(1, 200) as usize))
}

#[tauri::command]
pub fn host_run_latest(state: State<'_, HostState>) -> Result<Value, HostError> {
    Ok(workspace_or_error(&state)?.latest_run())
}

/// Run blocking host work off the UI thread; a Tauri command must never make
/// the window wait for a spawn, a 20-second handshake, or a git invocation.
async fn run_blocking<T, F>(work: F) -> Result<T, HostError>
where
    T: Send + 'static,
    F: FnOnce() -> Result<T, HostError> + Send + 'static,
{
    match tauri::async_runtime::spawn_blocking(work).await {
        Ok(result) => result,
        Err(error) => Err(HostError::internal(format!("后台任务失败：{error}"))),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn the_flag_accepts_common_spellings() {
        for value in ["1", "true", "YES", "on", " True "] {
            assert!(parse_host_fs_flag(value), "{value}");
        }
        for value in ["", "0", "false", "off", "no"] {
            assert!(!parse_host_fs_flag(value), "{value}");
        }
    }

    #[test]
    fn without_a_project_the_host_forwards_even_when_enabled() {
        let state = HostState {
            inner: Arc::new(Inner {
                adapter: AdapterSupervisor::default(),
                project: Mutex::new(None),
                workspace: Mutex::new(None),
                app: Mutex::new(None),
                host_fs: true,
                host_fs_write: false,
                host_workspace: false,
            }),
        };
        assert!(state
            .try_handle("fs.stat", &json!({"path": "a.py"}))
            .is_none());
        let error = project_or_error(&state).expect_err("no project");
        assert_eq!(error.code, "E_PROJECT_NOT_FOUND");
    }

    #[test]
    fn an_unknown_method_is_never_handled() {
        let state = HostState {
            inner: Arc::new(Inner {
                adapter: AdapterSupervisor::default(),
                project: Mutex::new(None),
                workspace: Mutex::new(None),
                app: Mutex::new(None),
                host_fs: true,
                host_fs_write: false,
                host_workspace: false,
            }),
        };
        assert!(state.try_handle("workspace.get", &json!({})).is_none());
    }

    #[test]
    fn with_project_constructor_is_available_for_state_tests() {
        let _ = HostState::with_project as fn(HostProject, bool) -> HostState;
    }
}
