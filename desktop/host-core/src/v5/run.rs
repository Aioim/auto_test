//! V5 pytest runs: one canonical run record per execution.
//!
//! The event plugin is the primary result source. A host-owned JUnit file is
//! written only as a fallback. The run unit is a test scope; targets, marker
//! and keyword expressions are appended as typed deltas, never as a
//! re-assembled copy of project configuration.

use std::collections::BTreeMap;
use std::env;
use std::fs::{self, OpenOptions};
use std::io::{BufRead, BufReader, Read, Seek, SeekFrom};
use std::path::{Component as PathComponent, Path, PathBuf};
use std::process::{Command, ExitStatus, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::error::HostError;
use crate::log;
use crate::time::now_iso8601;
use super::adapters;
use super::filelock::FileLock;
use super::model::{Component, ScopeVariant, TestScope, Workspace};
use super::process::{self, SupervisedChild};
use super::resolve::ResolvedExecution;
use super::runtime::{self, RuntimeCandidate};
use super::semantic;
use super::state::V5State;

pub const RUN_SCHEMA_VERSION: u32 = 2;
const START_READY_TIMEOUT: Duration = Duration::from_secs(15);
const LEASE_RELEASE_GRACE: Duration = Duration::from_secs(5);
const MAX_CASES: usize = 20_000;
const MAX_TARGETS: usize = 200;
const MAX_FILTER_CHARS: usize = 4000;
const MAX_TIMEOUT_SECS: u64 = 7 * 24 * 60 * 60;
const MAX_ATTACHMENTS: usize = 500;
const MAX_ATTACHMENT_PREVIEW_BYTES: u64 = 2 * 1024 * 1024;
const RUN_RETENTION_COUNT: usize = 50;
const RUN_RETENTION_BYTES: u64 = 2 * 1024 * 1024 * 1024;
const MAX_EVENT_STREAM_BYTES: u64 = 64 * 1024 * 1024;
const MAX_EVENT_LINE_BYTES: usize = 2 * 1024 * 1024;
const MAX_EVENT_LINES: usize = 200_000;
const MAX_EVENT_REPORTS: usize = 200_000;
const MAX_LOG_TAIL_BYTES: u64 = 512 * 1024;
const MAX_SIZE_SCAN_DEPTH: usize = 32;
const MAX_SIZE_SCAN_ENTRIES: usize = 100_000;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum RunState {
    Queued,
    Running,
    Passed,
    Failed,
    NoTests,
    Canceled,
    TimedOut,
    Interrupted,
    Error,
}

impl RunState {
    pub fn is_terminal(self) -> bool {
        !matches!(self, RunState::Queued | RunState::Running)
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum CaseState {
    Passed,
    Failed,
    Skipped,
    #[serde(rename = "xfailed")]
    XFailed,
    #[serde(rename = "xpassed")]
    XPassed,
    Error,
    Unknown,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum ResultSource {
    Pending,
    Events,
    Junit,
    None,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RunCounts {
    pub total: usize,
    pub passed: usize,
    pub failed: usize,
    pub skipped: usize,
    pub xfailed: usize,
    pub xpassed: usize,
    pub errors: usize,
}

impl RunCounts {
    pub fn from_cases(cases: &[RunCase]) -> Self {
        let mut counts = Self {
            total: cases.len(),
            ..Default::default()
        };
        for case in cases {
            match case.state {
                CaseState::Passed => counts.passed += 1,
                CaseState::Failed => counts.failed += 1,
                CaseState::Skipped => counts.skipped += 1,
                CaseState::XFailed => counts.xfailed += 1,
                CaseState::XPassed => counts.xpassed += 1,
                CaseState::Error => counts.errors += 1,
                CaseState::Unknown => {}
            }
        }
        counts
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct OutputSection {
    pub title: String,
    #[serde(default)]
    pub content: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RunCase {
    pub nodeid: String,
    pub state: CaseState,
    pub duration_ms: u64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub setup_outcome: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub call_outcome: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub teardown_outcome: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub message: Option<String>,
    #[serde(default)]
    pub stdout: String,
    #[serde(default)]
    pub stderr: String,
    #[serde(default)]
    pub sections: Vec<OutputSection>,
    #[serde(default)]
    pub result_keys: Vec<String>,
    #[serde(default)]
    pub was_xfail: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RunAttachment {
    pub name: String,
    pub size: u64,
    pub mime: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RunAttachmentContent {
    pub name: String,
    pub size: u64,
    pub mime: String,
    /// `utf8`, `base64`, or `none` when the attachment is binary and not
    /// previewable.
    pub encoding: String,
    pub data: Option<String>,
    pub truncated: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RunRecord {
    pub schema_version: u32,
    pub id: String,
    pub workspace_id: String,
    pub component_id: String,
    pub scope_id: String,
    pub runner: String,
    pub adapter_version: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub profile: Option<String>,
    #[serde(default)]
    pub targets: Vec<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub markers: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub keyword: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub timeout_secs: Option<u64>,
    pub state: RunState,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub exit_code: Option<i32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub reason: Option<String>,
    pub command: Vec<String>,
    pub cwd: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub runtime: Option<RuntimeCandidate>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub config_fingerprint: Option<String>,
    pub started_at: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub finished_at: Option<String>,
    #[serde(default)]
    pub duration_ms: u64,
    #[serde(default)]
    pub counts: RunCounts,
    #[serde(default)]
    pub cases: Vec<RunCase>,
    #[serde(default)]
    pub attachments: Vec<RunAttachment>,
    pub result_source: ResultSource,
    #[serde(default)]
    pub detail_unavailable: Vec<String>,
    pub log_path: String,
    pub junit_path: String,
    pub events_path: String,
}

impl RunRecord {
    pub fn summary(&self) -> RunSummary {
        RunSummary {
            schema_version: self.schema_version,
            id: self.id.clone(),
            workspace_id: self.workspace_id.clone(),
            component_id: self.component_id.clone(),
            scope_id: self.scope_id.clone(),
            runner: self.runner.clone(),
            profile: self.profile.clone(),
            targets: self.targets.clone(),
            markers: self.markers.clone(),
            keyword: self.keyword.clone(),
            state: self.state,
            exit_code: self.exit_code,
            reason: self.reason.clone(),
            started_at: self.started_at.clone(),
            finished_at: self.finished_at.clone(),
            duration_ms: self.duration_ms,
            counts: self.counts.clone(),
            result_source: self.result_source,
            detail_unavailable: self.detail_unavailable.clone(),
            runtime: self.runtime.clone(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RunSummary {
    pub schema_version: u32,
    pub id: String,
    pub workspace_id: String,
    pub component_id: String,
    pub scope_id: String,
    pub runner: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub profile: Option<String>,
    #[serde(default)]
    pub targets: Vec<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub markers: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub keyword: Option<String>,
    pub state: RunState,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub exit_code: Option<i32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub reason: Option<String>,
    pub started_at: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub finished_at: Option<String>,
    #[serde(default)]
    pub duration_ms: u64,
    #[serde(default)]
    pub counts: RunCounts,
    pub result_source: ResultSource,
    #[serde(default)]
    pub detail_unavailable: Vec<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub runtime: Option<RuntimeCandidate>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RunRequest {
    #[serde(default)]
    pub targets: Vec<String>,
    #[serde(default)]
    pub markers: Option<String>,
    #[serde(default)]
    pub keyword: Option<String>,
    #[serde(default)]
    pub timeout_secs: Option<u64>,
    #[serde(default)]
    pub profile: Option<String>,
}

impl Default for RunRequest {
    fn default() -> Self {
        Self {
            targets: Vec::new(),
            markers: None,
            keyword: None,
            timeout_secs: None,
            profile: None,
        }
    }
}

#[derive(Default)]
struct RunControl {
    cancel: AtomicBool,
}

#[derive(Default)]
struct ActiveRun {
    control: Arc<RunControl>,
}

/// In-process registry used for cancellation. Cross-process exclusion is the
/// per-scope run lock file.
#[derive(Default)]
pub struct RunManager {
    active: Mutex<BTreeMap<String, ActiveRun>>,
}

impl RunManager {
    fn insert(&self, run_id: &str, control: Arc<RunControl>) {
        self.active
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .insert(run_id.to_string(), ActiveRun { control });
    }

    fn remove(&self, run_id: &str) {
        self.active
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .remove(run_id);
    }

    pub fn cancel(&self, run_id: &str) -> bool {
        let guard = self
            .active
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        if let Some(active) = guard.get(run_id) {
            active.control.cancel.store(true, Ordering::SeqCst);
            true
        } else {
            false
        }
    }

    pub fn is_active(&self, run_id: &str) -> bool {
        self.active
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .contains_key(run_id)
    }
}

pub fn manager() -> &'static Arc<RunManager> {
    static MANAGER: OnceLock<Arc<RunManager>> = OnceLock::new();
    MANAGER.get_or_init(|| Arc::new(RunManager::default()))
}

/// Remove run directories written by older run schemas. The V5 reliability
/// change deliberately does not migrate old run history; this is called once
/// at desktop startup and never touches current-schema runs.
pub fn purge_legacy_runs(state: &V5State) -> Result<usize, HostError> {
    let workspaces_dir = state.root().join("workspaces");
    if !workspaces_dir.is_dir() {
        return Ok(0);
    }
    let mut removed = 0usize;
    let workspaces = fs::read_dir(&workspaces_dir).map_err(|error| {
        HostError::new(
            "E_V5_STATE",
            format!("无法读取工作区状态目录：{error}"),
        )
    })?;
    for workspace in workspaces.filter_map(Result::ok) {
        let scopes_dir = workspace.path().join("scopes");
        let Ok(scopes) = fs::read_dir(&scopes_dir) else {
            continue;
        };
        for scope in scopes.filter_map(Result::ok) {
            let runs_dir = scope.path().join("runs");
            let Ok(runs) = fs::read_dir(&runs_dir) else {
                continue;
            };
            for run in runs.filter_map(Result::ok) {
                if !run
                    .file_type()
                    .map(|kind| kind.is_dir())
                    .unwrap_or(false)
                {
                    continue;
                }
                let record_path = run.path().join("run.json");
                let Ok(bytes) = fs::read(&record_path) else {
                    continue;
                };
                let Ok(value) = serde_json::from_slice::<serde_json::Value>(&bytes) else {
                    continue;
                };
                let schema = value
                    .get("schemaVersion")
                    .and_then(serde_json::Value::as_u64)
                    .unwrap_or(0);
                if schema != RUN_SCHEMA_VERSION as u64
                    && fs::remove_dir_all(run.path()).is_ok()
                {
                    removed += 1;
                }
            }
        }
    }
    Ok(removed)
}

struct RunPaths {
    dir: PathBuf,
    record: PathBuf,
    events: PathBuf,
    log: PathBuf,
    junit: PathBuf,
    cancel: PathBuf,
    timeout: PathBuf,
    ready: PathBuf,
    lease: PathBuf,
    exit_file: PathBuf,
    execution: PathBuf,
    attachments: PathBuf,
}

fn run_paths(state: &V5State, workspace_id: &str, scope_id: &str, run_id: &str) -> RunPaths {
    let dir = state
        .scope_dir(workspace_id, scope_id)
        .join("runs")
        .join(run_id);
    RunPaths {
        record: dir.join("run.json"),
        events: dir.join("events.jsonl"),
        log: dir.join("run.log"),
        junit: dir.join("junit.xml"),
        cancel: dir.join("cancel.requested"),
        timeout: dir.join("timeout.requested"),
        ready: dir.join("process.ready"),
        lease: dir.join("process.lease"),
        exit_file: dir.join("process.exit.json"),
        execution: dir.join("process.json"),
        attachments: dir.join("attachments"),
        dir,
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct RunExecution {
    schema_version: u32,
    supervisor_pid: u32,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    process_group: Option<u32>,
    started_at_unix_ms: u64,
    started_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct RunCompletion {
    #[serde(default)]
    schema_version: u32,
    exit_code: i32,
    #[serde(default)]
    finished_at_unix_ms: u64,
    #[serde(default)]
    finished_at: Option<String>,
    #[serde(default)]
    error: Option<String>,
}

fn run_lock_name(scope_id: &str) -> String {
    format!("run-{scope_id}")
}

fn unix_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_millis() as u64)
        .unwrap_or(0)
}

fn lease_is_held(path: &Path) -> bool {
    if !path.is_file() {
        return false;
    }
    match FileLock::try_acquire(path) {
        Ok(Some(guard)) => {
            drop(guard);
            false
        }
        Ok(None) => true,
        Err(_) => true,
    }
}

fn read_completion(path: &Path) -> Option<RunCompletion> {
    let metadata = fs::metadata(path).ok()?;
    if !metadata.is_file() || metadata.len() > 64 * 1024 {
        return None;
    }
    let bytes = fs::read(path).ok()?;
    let completion: RunCompletion = serde_json::from_slice(&bytes).ok()?;
    (completion.schema_version == 1).then_some(completion)
}

fn execution_started_ms(state: &V5State, path: &Path) -> Option<u64> {
    state
        .read_json::<RunExecution>(path)
        .ok()
        .map(|execution| execution.started_at_unix_ms)
}

fn new_run_id() -> String {
    let stamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|duration| duration.as_nanos())
        .unwrap_or(0);
    let digest = Sha256::digest(format!("{stamp}\0{}", std::process::id()).as_bytes());
    let hex: String = digest
        .iter()
        .take(8)
        .map(|byte| format!("{byte:02x}"))
        .collect();
    format!("run-{hex}")
}

fn mime_for(name: &str) -> &'static str {
    let extension = Path::new(name)
        .extension()
        .and_then(|value| value.to_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    match extension.as_str() {
        "png" => "image/png",
        "jpg" | "jpeg" => "image/jpeg",
        "gif" => "image/gif",
        "webp" => "image/webp",
        "svg" => "image/svg+xml",
        "pdf" => "application/pdf",
        "html" | "htm" => "text/html",
        "json" => "application/json",
        "xml" => "text/xml",
        "csv" => "text/csv",
        "txt" | "log" | "md" => "text/plain",
        "zip" => "application/zip",
        "mp4" => "video/mp4",
        "webm" => "video/webm",
        "js" => "application/javascript",
        "css" => "text/css",
        _ => "application/octet-stream",
    }
}

fn collect_attachments(directory: &Path) -> Vec<RunAttachment> {
    let mut attachments = Vec::new();
    if !directory.is_dir() {
        return attachments;
    }
    let mut stack = vec![directory.to_path_buf()];
    while let Some(current) = stack.pop() {
        if attachments.len() >= MAX_ATTACHMENTS {
            break;
        }
        let Ok(entries) = fs::read_dir(&current) else {
            continue;
        };
        for entry in entries.filter_map(Result::ok) {
            if attachments.len() >= MAX_ATTACHMENTS {
                break;
            }
            let Ok(file_type) = entry.file_type() else {
                continue;
            };
            if file_type.is_symlink() {
                continue;
            }
            let path = entry.path();
            if file_type.is_dir() {
                stack.push(path);
                continue;
            }
            if !file_type.is_file() {
                continue;
            }
            let Ok(metadata) = entry.metadata() else {
                continue;
            };
            let Ok(relative) = path.strip_prefix(directory) else {
                continue;
            };
            let name = relative.to_string_lossy().replace('\\', "/");
            if name.is_empty() {
                continue;
            }
            attachments.push(RunAttachment {
                name: name.clone(),
                size: metadata.len(),
                mime: mime_for(&name).into(),
            });
        }
    }
    attachments.sort_by(|left, right| left.name.cmp(&right.name));
    attachments.truncate(MAX_ATTACHMENTS);
    attachments
}

fn safe_attachment_name(name: &str) -> Option<PathBuf> {
    let relative = name.replace('\\', "/");
    if relative.is_empty()
        || relative.starts_with('/')
        || relative.chars().any(char::is_control)
    {
        return None;
    }
    let mut clean = PathBuf::new();
    for component in Path::new(&relative).components() {
        match component {
            PathComponent::Normal(value) => clean.push(value),
            _ => return None,
        }
    }
    if clean.as_os_str().is_empty() {
        None
    } else {
        Some(clean)
    }
}

fn base64_encode(bytes: &[u8]) -> String {
    const TABLE: &[u8; 64] =
        b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut output = String::with_capacity((bytes.len() + 2) / 3 * 4);
    for chunk in bytes.chunks(3) {
        let first = chunk[0];
        let second = *chunk.get(1).unwrap_or(&0);
        let third = *chunk.get(2).unwrap_or(&0);
        output.push(TABLE[(first >> 2) as usize] as char);
        output.push(TABLE[(((first & 0x03) << 4) | (second >> 4)) as usize] as char);
        output.push(if chunk.len() > 1 {
            TABLE[(((second & 0x0f) << 2) | (third >> 6)) as usize] as char
        } else {
            '='
        });
        output.push(if chunk.len() > 2 {
            TABLE[(third & 0x3f) as usize] as char
        } else {
            '='
        });
    }
    output
}

fn profile_fingerprint(
    base: Option<&str>,
    profile: Option<&str>,
    variant: Option<&ScopeVariant>,
) -> Option<String> {
    let profile = profile?;
    let mut hasher = Sha256::new();
    hasher.update(base.unwrap_or("").as_bytes());
    hasher.update(b"\0profile\0");
    hasher.update(profile.as_bytes());
    if let Some(variant) = variant {
        for arg in &variant.args {
            hasher.update(b"\0arg\0");
            hasher.update(arg.as_bytes());
        }
        for (key, value) in &variant.env {
            hasher.update(b"\0env\0");
            hasher.update(key.as_bytes());
            hasher.update(b"\0value\0");
            hasher.update(value.as_bytes());
        }
    }
    Some(
        hasher
            .finalize()
            .iter()
            .map(|byte| format!("{byte:02x}"))
            .collect(),
    )
}

pub fn read_attachment(
    state: &V5State,
    workspace_id: &str,
    scope_id: &str,
    run_id: &str,
    name: &str,
) -> Result<RunAttachmentContent, HostError> {
    let paths = run_paths(state, workspace_id, scope_id, run_id);
    let relative = safe_attachment_name(name)
        .ok_or_else(|| HostError::new("E_INVALID_PARAMS", "附件名非法。"))?;
    let base = fs::canonicalize(&paths.attachments)
        .map_err(|_| HostError::new("E_V5_NOT_FOUND", "该运行没有附件目录。"))?;
    let target = fs::canonicalize(paths.attachments.join(&relative))
        .map_err(|_| HostError::new("E_V5_NOT_FOUND", format!("附件不存在：{name}")))?;
    if !target.starts_with(&base) {
        return Err(HostError::new("E_V5_FILE_OUTSIDE", "附件路径越界。"));
    }
    let metadata = fs::metadata(&target)
        .map_err(|error| HostError::new("E_V5_FILE_IO", format!("无法读取附件：{error}")))?;
    if !metadata.is_file() {
        return Err(HostError::new("E_V5_NOT_FOUND", "附件不是普通文件。"));
    }
    let mime = mime_for(name);
    let file = fs::File::open(&target)
        .map_err(|error| HostError::new("E_V5_FILE_IO", format!("无法打开附件：{error}")))?;
    let mut buffer = Vec::new();
    file.take(MAX_ATTACHMENT_PREVIEW_BYTES)
        .read_to_end(&mut buffer)
        .map_err(|error| {
            HostError::new("E_V5_FILE_IO", format!("附件读取失败：{error}"))
        })?;
    let truncated = metadata.len() > MAX_ATTACHMENT_PREVIEW_BYTES;
    let (encoding, data) = if mime.starts_with("text/")
        || mime == "application/json"
        || mime == "application/javascript"
    {
        (
            "utf8".to_string(),
            Some(String::from_utf8_lossy(&buffer).into_owned()),
        )
    } else if mime.starts_with("image/") {
        ("base64".to_string(), Some(base64_encode(&buffer)))
    } else {
        ("none".to_string(), None)
    };
    Ok(RunAttachmentContent {
        name: name.to_string(),
        size: metadata.len(),
        mime: mime.to_string(),
        encoding,
        data,
        truncated,
    })
}

/// Start a pytest run for a scope. Returns immediately with the running record.
pub fn start_run(
    state: &V5State,
    workspace: &Workspace,
    component: &Component,
    scope: &TestScope,
    request: &RunRequest,
    config_fingerprint: Option<String>,
) -> Result<RunRecord, HostError> {
    if scope.runner != "pytest" {
        return Err(HostError::new(
            "E_V5_UNSUPPORTED",
            format!(
                "首期只内置 pytest 执行适配器；{} 仅识别、暂不支持运行。",
                scope.runner
            ),
        ));
    }
    if scope.status != super::model::ItemStatus::Present {
        return Err(HostError::new(
            "E_V5_SCOPE_MISSING",
            "测试作用域目录缺失，不能启动运行。",
        ));
    }
    let workspace_root = PathBuf::from(&workspace.root)
        .canonicalize()
        .map(simplify_path)
        .unwrap_or_else(|_| PathBuf::from(&workspace.root));
    let scope_root = if scope.root == "." {
        workspace_root.clone()
    } else {
        workspace_root.join(&scope.root)
    };
    let cwd = scope_root
        .canonicalize()
        .map(simplify_path)
        .unwrap_or(scope_root);
    let execution_targets = validate_request(&workspace_root, &cwd, scope, request)?;
    let profile = request
        .profile
        .as_deref()
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .map(str::to_string);
    let variant: Option<&ScopeVariant> = profile
        .as_deref()
        .and_then(|id| scope.variants.iter().find(|variant| variant.id == id));
    let config_fingerprint = profile_fingerprint(
        config_fingerprint.as_deref(),
        profile.as_deref(),
        variant,
    );

    let runtime_report = runtime::detect_python(
        state,
        workspace,
        &component.id,
        &scope.root,
    )?;
    if !runtime_report.is_ready() {
        return Err(HostError::new(
            "E_V5_RUNTIME",
            runtime_report
                .message
                .unwrap_or_else(|| "没有可用的 Python/pytest 运行时。".into()),
        )
        .with_detail(runtime_report.requirement));
    }
    let runtime = runtime_report.selected.clone().expect("ready runtime");

    let run_lock = state
        .lock(&run_lock_name(&scope.id), Duration::from_millis(0))
        .map_err(|_| {
            HostError::new(
                "E_V5_RUN_ACTIVE",
                "该测试作用域已有运行中的任务；同一作用域同一时间只允许一个运行。",
            )
        })?;
    recover_scope_locked(
        state,
        &workspace.id,
        &scope.id,
        Some(LEASE_RELEASE_GRACE),
    )?;

    let run_id = new_run_id();
    let paths = run_paths(state, &workspace.id, &scope.id, &run_id);
    fs::create_dir_all(&paths.dir).map_err(|error| {
        HostError::new(
            "E_V5_STATE",
            format!("无法创建运行目录 {}：{error}", paths.dir.display()),
        )
    })?;
    fs::create_dir_all(&paths.attachments).map_err(|error| {
        HostError::new(
            "E_V5_STATE",
            format!("无法创建附件目录 {}：{error}", paths.attachments.display()),
        )
    })?;
    let _ = fs::remove_file(&paths.events);
    let _ = fs::remove_file(&paths.junit);
    let cache_dir = state.scope_dir(&workspace.id, &scope.id).join("cache");
    fs::create_dir_all(&cache_dir).map_err(|error| {
        HostError::new(
            "E_V5_STATE",
            format!("无法创建缓存目录：{error}"),
        )
    })?;

    let adapter_files = adapters::ensure_pytest(state)?;
    let mut runner_args: Vec<String> = vec![
        "-o".into(),
        format!("cache_dir={}", display_path(&cache_dir.join("pytest"))),
        format!("--junitxml={}", display_path(&paths.junit)),
    ];
    if let Some(markers) = request.markers.as_ref().map(|value| value.trim()).filter(|value| !value.is_empty()) {
        runner_args.push("-m".into());
        runner_args.push(markers.to_string());
    }
    if let Some(keyword) = request.keyword.as_ref().map(|value| value.trim()).filter(|value| !value.is_empty()) {
        runner_args.push("-k".into());
        runner_args.push(keyword.to_string());
    }
    if let Some(variant) = variant {
        runner_args.extend(variant.args.iter().cloned());
    }
    for target in &execution_targets {
        runner_args.push(target.clone());
    }
    let command_args = vec![
        runtime.path.clone(),
        display_path(&adapter_files.runner),
        display_path(&adapter_files.event_plugin),
    ];
    let command = {
        let mut all = command_args.clone();
        all.extend(runner_args.clone());
        all
    };

    let log = OpenOptions::new()
        .create(true)
        .truncate(true)
        .write(true)
        .open(&paths.log)
        .map_err(|error| {
            HostError::new(
                "E_V5_STATE",
                format!("无法创建运行日志：{error}"),
            )
        })?;
    let log_err = log.try_clone().map_err(|error| {
        HostError::new("E_V5_STATE", format!("无法重定向运行日志：{error}"))
    })?;
    let mut process = process::supervisor_command(
        Path::new(&runtime.path),
        adapter_files.supervisor_script.as_path(),
    );
    process
        .arg("--lease")
        .arg(&paths.lease)
        .arg("--ready")
        .arg(&paths.ready)
        .arg("--cancel")
        .arg(&paths.cancel)
        .arg("--exit-file")
        .arg(&paths.exit_file)
        .arg("--")
        .arg(&runtime.path)
        .arg(&adapter_files.runner)
        .arg(&adapter_files.event_plugin)
        .args(&runner_args)
        .current_dir(&cwd)
        .stdout(Stdio::from(log))
        .stderr(Stdio::from(log_err));
    if let Some(variant) = variant {
        process.envs(&variant.env);
    }
    let data_root = workspace_root.join(semantic::analysis_data_root(&workspace_root, scope));
    configure_child_environment(
        &mut process,
        state,
        workspace,
        scope,
        &runtime,
        &paths,
        &run_id,
        &adapter_files.builtin_plugin,
        &data_root,
    );
    let started_at = now_iso8601();
    let started_at_unix_ms = unix_ms();
    let started = Instant::now();
    let mut child = process::spawn_supervised(&mut process).map_err(|error| {
        HostError::new(
            "E_V5_RUN_START",
            format!("无法启动 pytest：{error}"),
        )
        .with_detail(runtime.path.clone())
    })?;
    if let Err(error) = wait_for_supervisor_ready(&mut child, &paths.ready, START_READY_TIMEOUT) {
        let detail = read_log_tail(&paths.log).unwrap_or_default();
        abort_start(&mut child, &paths.dir);
        return Err(if detail.is_empty() {
            error
        } else {
            error.with_detail(detail)
        });
    }
    let process_group = if cfg!(unix) {
        Some(child.pid())
    } else {
        None
    };
    let execution = RunExecution {
        schema_version: 1,
        supervisor_pid: child.pid(),
        process_group,
        started_at_unix_ms,
        started_at: started_at.clone(),
    };
    if let Err(error) = state.write_json(&paths.execution, &execution) {
        abort_start(&mut child, &paths.dir);
        return Err(error);
    }
    let record = RunRecord {
        schema_version: RUN_SCHEMA_VERSION,
        id: run_id.clone(),
        workspace_id: workspace.id.clone(),
        component_id: component.id.clone(),
        scope_id: scope.id.clone(),
        runner: scope.runner.clone(),
        adapter_version: adapters::ADAPTER_VERSION.into(),
        profile: profile.clone(),
        targets: request.targets.clone(),
        markers: request.markers.clone(),
        keyword: request.keyword.clone(),
        timeout_secs: request.timeout_secs,
        state: RunState::Running,
        exit_code: None,
        reason: None,
        command,
        cwd: display_path(&cwd),
        runtime: Some(runtime.clone()),
        config_fingerprint,
        started_at,
        finished_at: None,
        duration_ms: 0,
        counts: RunCounts::default(),
        cases: Vec::new(),
        attachments: Vec::new(),
        result_source: ResultSource::Pending,
        detail_unavailable: Vec::new(),
        log_path: display_path(&paths.log),
        junit_path: display_path(&paths.junit),
        events_path: display_path(&paths.events),
    };
    if let Err(error) = state.write_json(&paths.record, &record) {
        abort_start(&mut child, &paths.dir);
        return Err(error);
    }

    let control = Arc::new(RunControl::default());
    let manager_ref = manager().clone();
    manager_ref.insert(&run_id, control.clone());
    if let Err(error) = child.write_go() {
        manager_ref.remove(&run_id);
        abort_start(&mut child, &paths.dir);
        return Err(HostError::new("E_V5_RUN_START", error));
    }
    let state_for_thread = state.clone();
    let paths_for_thread = paths;
    let request_for_thread = request.clone();
    let mut record_for_thread = record.clone();
    let run_id_for_thread = run_id.clone();
    std::thread::spawn(move || {
        let status: Option<ExitStatus>;
        let mut canceled = false;
        let mut timed_out = false;
        let mut wait_error: Option<String> = None;
        let deadline = request_for_thread
            .timeout_secs
            .map(|seconds| started + Duration::from_secs(seconds));
        loop {
            match child.try_wait() {
                Ok(Some(value)) => {
                    status = Some(value);
                    break;
                }
                Ok(None) => {}
                Err(error) => {
                    wait_error = Some(error.to_string());
                    child.kill_tree();
                    status = child.wait().ok();
                    break;
                }
            }
            if control.cancel.load(Ordering::SeqCst) || paths_for_thread.cancel.exists() {
                canceled = true;
                let _ = fs::write(&paths_for_thread.cancel, b"cancel\n");
                child.kill_tree();
                status = child.wait().ok();
                break;
            }
            if deadline.map(|deadline| Instant::now() >= deadline).unwrap_or(false) {
                timed_out = true;
                let _ = fs::write(&paths_for_thread.timeout, b"timeout\n");
                child.kill_tree();
                status = child.wait().ok();
                break;
            }
            std::thread::sleep(Duration::from_millis(100));
        }
        let finished_at = now_iso8601();
        let duration_ms = started.elapsed().as_millis() as u64;
        let exit_code = status.and_then(|status| status.code());
        let final_state = if canceled {
            RunState::Canceled
        } else if timed_out {
            RunState::TimedOut
        } else if wait_error.is_some() {
            RunState::Error
        } else {
            run_state_from_exit(exit_code, false)
        };
        let completed = matches!(
            final_state,
            RunState::Passed | RunState::Failed | RunState::NoTests | RunState::Error
        );
        let (cases, result_source, detail_unavailable) = collect_results(
            &paths_for_thread.events,
            &paths_for_thread.junit,
            completed,
        );
        let counts = RunCounts::from_cases(&cases);
        record_for_thread.state = final_state;
        record_for_thread.exit_code = exit_code;
        record_for_thread.reason = wait_error.or_else(|| {
            reason_for_state(
                final_state,
                exit_code,
                request_for_thread.timeout_secs,
            )
        });
        record_for_thread.finished_at = Some(finished_at);
        record_for_thread.duration_ms = duration_ms;
        record_for_thread.counts = counts;
        record_for_thread.cases = cases;
        record_for_thread.attachments = collect_attachments(&paths_for_thread.attachments);
        record_for_thread.result_source = result_source;
        record_for_thread.detail_unavailable = detail_unavailable;
        let _ = fs::remove_file(&paths_for_thread.cancel);
        let _ = fs::remove_file(&paths_for_thread.timeout);
        if let Err(error) = state_for_thread.write_json(&paths_for_thread.record, &record_for_thread) {
            log::log(
                "ERROR",
                "v5.run",
                &format!(
                    "无法写回运行 {} 的终态：{}",
                    run_id_for_thread, error.message
                ),
            );
        }
        manager_ref.remove(&run_id_for_thread);
        if let Err(error) = prune_runs(
            &state_for_thread,
            &record_for_thread.workspace_id,
            &record_for_thread.scope_id,
            &run_id_for_thread,
        ) {
            log::log(
                "ERROR",
                "v5.run",
                &format!(
                    "运行保留清理失败（{}）：{}",
                    run_id_for_thread, error.message
                ),
            );
        }
        drop(run_lock);
    });
    Ok(record)
}

fn wait_for_supervisor_ready(
    child: &mut SupervisedChild,
    ready: &Path,
    timeout: Duration,
) -> Result<(), HostError> {
    let deadline = Instant::now() + timeout;
    loop {
        if ready.is_file() {
            return Ok(());
        }
        match child.try_wait() {
            Ok(Some(status)) => {
                return Err(HostError::new(
                    "E_V5_RUN_START",
                    format!("pytest supervisor 在就绪前退出（退出码 {:?}）。", status.code()),
                ));
            }
            Ok(None) => {}
            Err(error) => {
                return Err(HostError::new(
                    "E_V5_RUN_START",
                    format!("等待 pytest supervisor 失败：{error}"),
                ));
            }
        }
        if Instant::now() >= deadline {
            return Err(HostError::new(
                "E_V5_RUN_START",
                format!("pytest supervisor 未在 {} 秒内就绪。", timeout.as_secs()),
            ));
        }
        std::thread::sleep(Duration::from_millis(20));
    }
}

fn abort_start(child: &mut SupervisedChild, run_dir: &Path) {
    child.kill_tree();
    let _ = child.wait();
    let _ = fs::remove_dir_all(run_dir);
}

fn read_log_tail(path: &Path) -> Result<String, HostError> {
    let mut file = fs::File::open(path).map_err(|error| {
        HostError::new(
            "E_V5_STATE",
            format!("无法读取运行日志：{error}"),
        )
    })?;
    let length = file
        .metadata()
        .map_err(|error| HostError::new("E_V5_STATE", format!("无法读取运行日志信息：{error}")))?
        .len();
    let start = length.saturating_sub(MAX_LOG_TAIL_BYTES);
    file.seek(SeekFrom::Start(start))
        .map_err(|error| HostError::new("E_V5_STATE", format!("无法定位运行日志：{error}")))?;
    let mut bytes = Vec::new();
    file.take(MAX_LOG_TAIL_BYTES)
        .read_to_end(&mut bytes)
        .map_err(|error| HostError::new("E_V5_STATE", format!("无法读取运行日志：{error}")))?;
    Ok(String::from_utf8_lossy(&bytes).into_owned())
}

fn configure_child_environment(
    command: &mut Command,
    state: &V5State,
    workspace: &Workspace,
    scope: &TestScope,
    runtime: &RuntimeCandidate,
    paths: &RunPaths,
    run_id: &str,
    builtin_plugin: &Path,
    data_root: &Path,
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
    command.env("AUTOTEST_EVENTS_OUT", &paths.events);
    command.env("AUTOTEST_ADAPTER_VERSION", adapters::ADAPTER_VERSION);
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
    command.env("AUTOTEST_RUN_ID", run_id);
    command.env("AUTOTEST_ATTACHMENTS_DIR", &paths.attachments);
    command.env("AUTOTEST_V5_BUILTIN_PLUGIN", builtin_plugin);
    command.env("AUTOTEST_V5_DATA_ROOT", data_root);
}

fn validate_request(
    workspace_root: &Path,
    cwd: &Path,
    scope: &TestScope,
    request: &RunRequest,
) -> Result<Vec<String>, HostError> {
    if request.targets.len() > MAX_TARGETS {
        return Err(HostError::new(
            "E_INVALID_PARAMS",
            format!("本次目标数量超过上限 {MAX_TARGETS}。"),
        ));
    }
    let mut execution_targets = Vec::new();
    for target in &request.targets {
        let value = target.trim();
        if value.is_empty() {
            return Err(HostError::new("E_INVALID_PARAMS", "运行目标不能为空。"));
        }
        if value.starts_with('-') || value.chars().any(|c| c.is_control()) {
            return Err(HostError::new(
                "E_INVALID_PARAMS",
                format!("运行目标非法或看起来像选项：{value}"),
            ));
        }
        let (path_part, suffix) = match value.find("::") {
            Some(index) => (&value[..index], &value[index..]),
            None => (value, ""),
        };
        if path_part.is_empty() {
            return Err(HostError::new(
                "E_INVALID_PARAMS",
                format!("运行目标缺少文件路径：{value}"),
            ));
        }
        let candidate = Path::new(path_part);
        let components: Vec<PathComponent> = candidate.components().collect();
        if components
            .iter()
            .any(|component| matches!(component, PathComponent::ParentDir))
        {
            return Err(HostError::new(
                "E_INVALID_PARAMS",
                format!("运行目标不能通过 .. 逃出工作区：{value}"),
            ));
        }
        if !candidate.is_absolute()
            && components.iter().any(|component| {
                matches!(
                    component,
                    PathComponent::Prefix(_) | PathComponent::RootDir
                )
            })
        {
            return Err(HostError::new(
                "E_INVALID_PARAMS",
                format!("运行目标必须是工作目录内路径或已授权的绝对路径：{value}"),
            ));
        }
        let resolved = if candidate.is_absolute() {
            candidate.to_path_buf()
        } else {
            cwd.join(candidate)
        };
        let canonical = fs::canonicalize(&resolved)
            .map(simplify_path)
            .map_err(|_| {
                HostError::new(
                    "E_INVALID_PARAMS",
                    format!("运行目标不存在或无法解析：{value}"),
                )
            })?;
        let in_external = scope.external_paths.iter().any(|external| {
            let raw = Path::new(external);
            let absolute = if raw.is_absolute() {
                raw.to_path_buf()
            } else {
                workspace_root.join(raw)
            };
            absolute
                .canonicalize()
                .map(simplify_path)
                .map(|root| canonical.starts_with(root))
                .unwrap_or(false)
        });
        if !canonical.starts_with(workspace_root) && !in_external {
            return Err(HostError::new(
                "E_INVALID_PARAMS",
                format!("运行目标在工作区外且未授权：{value}"),
            ));
        }
        execution_targets.push(format!("{}{}", display_path(&canonical), suffix));
    }
    for (name, value) in [("markers", &request.markers), ("keyword", &request.keyword)] {
        if let Some(value) = value {
            if value.chars().any(|c| c.is_control()) {
                return Err(HostError::new(
                    "E_INVALID_PARAMS",
                    format!("{name} 表达式不能包含控制字符。"),
                ));
            }
            if value.chars().count() > MAX_FILTER_CHARS {
                return Err(HostError::new(
                    "E_INVALID_PARAMS",
                    format!("{name} 表达式过长。"),
                ));
            }
        }
    }
    if let Some(timeout) = request.timeout_secs {
        if timeout == 0 || timeout > MAX_TIMEOUT_SECS {
            return Err(HostError::new(
                "E_INVALID_PARAMS",
                format!("timeoutSecs 必须在 1..={MAX_TIMEOUT_SECS} 秒之间。"),
            ));
        }
    }
    if let Some(profile) = request
        .profile
        .as_deref()
        .map(str::trim)
        .filter(|value| !value.is_empty())
    {
        if !scope.variants.iter().any(|variant| variant.id == profile) {
            return Err(HostError::new(
                "E_V5_PROFILE_NOT_FOUND",
                format!("执行配置变体不存在：{profile}"),
            ));
        }
    }
    Ok(execution_targets)
}

fn run_state_from_exit(exit_code: Option<i32>, canceled: bool) -> RunState {
    if canceled {
        return RunState::Canceled;
    }
    match exit_code {
        Some(0) => RunState::Passed,
        Some(1) => RunState::Failed,
        Some(2) => RunState::Interrupted,
        Some(3) | Some(4) => RunState::Error,
        Some(5) => RunState::NoTests,
        Some(130) => RunState::Interrupted,
        Some(124) => RunState::TimedOut,
        _ => RunState::Error,
    }
}

fn reason_for_state(
    state: RunState,
    exit_code: Option<i32>,
    timeout_secs: Option<u64>,
) -> Option<String> {
    match state {
        RunState::Passed => None,
        RunState::Failed => Some("pytest 有失败用例（退出码 1）".into()),
        RunState::NoTests => Some("pytest 没有收集到测试（退出码 5）".into()),
        RunState::Canceled => Some("用户取消".into()),
        RunState::TimedOut => Some(format!(
            "运行超过配置的超时时间（{} 秒）",
            timeout_secs.unwrap_or(0)
        )),
        RunState::Interrupted => Some("pytest 被中断（退出码 2/130）".into()),
        RunState::Error => Some(match exit_code {
            Some(3) => "pytest 内部错误（退出码 3）".into(),
            Some(4) => "pytest 用法或配置错误（退出码 4）".into(),
            _ => "运行进程异常结束".into(),
        }),
        RunState::Queued | RunState::Running => None,
    }
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct RawEvent {
    #[serde(rename = "type")]
    kind: String,
    #[serde(default)]
    nodeid: Option<String>,
    #[serde(default)]
    when: Option<String>,
    #[serde(default)]
    outcome: Option<String>,
    #[serde(default)]
    duration: Option<f64>,
    #[serde(default)]
    wasxfail: Option<String>,
    #[serde(default)]
    longrepr: Option<String>,
    #[serde(default)]
    sections: Vec<OutputSection>,
    #[serde(default)]
    schema_version: Option<u32>,
}

struct EventScan {
    reports: BTreeMap<String, BTreeMap<String, RawEvent>>,
    report_count: usize,
    parse_errors: usize,
    schema_errors: usize,
    saw_event: bool,
    stream_limit_hit: bool,
    line_limit_hit: bool,
    report_limit_hit: bool,
}

impl EventScan {
    fn incomplete(&self) -> bool {
        self.stream_limit_hit
            || self.line_limit_hit
            || self.report_limit_hit
            || self.parse_errors > 0
            || self.schema_errors > 0
    }
}

enum LineRead {
    Eof,
    Line,
    TooLong,
    Limit,
}

fn read_bounded_line(
    reader: &mut impl BufRead,
    line: &mut Vec<u8>,
    max_line: usize,
    total: &mut u64,
    max_total: u64,
) -> std::io::Result<LineRead> {
    line.clear();
    let mut saw_any = false;
    let mut too_long = false;
    loop {
        let buffer = reader.fill_buf()?;
        if buffer.is_empty() {
            if !saw_any {
                return Ok(LineRead::Eof);
            }
            return Ok(if too_long {
                LineRead::TooLong
            } else {
                LineRead::Line
            });
        }
        let newline = buffer.iter().position(|byte| *byte == b'\n');
        let content_len = newline.unwrap_or(buffer.len());
        let consume = newline.map(|index| index + 1).unwrap_or(buffer.len());
        if !too_long {
            if line.len().saturating_add(content_len) > max_line {
                line.clear();
                too_long = true;
            } else {
                line.extend_from_slice(&buffer[..content_len]);
            }
        }
        *total = total.saturating_add(consume as u64);
        reader.consume(consume);
        saw_any = true;
        if *total > max_total {
            return Ok(LineRead::Limit);
        }
        if newline.is_some() {
            return Ok(if too_long {
                LineRead::TooLong
            } else {
                LineRead::Line
            });
        }
    }
}

fn scan_events(path: &Path) -> EventScan {
    let mut scan = EventScan {
        reports: BTreeMap::new(),
        report_count: 0,
        parse_errors: 0,
        schema_errors: 0,
        saw_event: false,
        stream_limit_hit: false,
        line_limit_hit: false,
        report_limit_hit: false,
    };
    let Ok(file) = fs::File::open(path) else {
        return scan;
    };
    let mut reader = BufReader::new(file);
    let mut total = 0u64;
    let mut lines = 0usize;
    let mut line = Vec::new();
    loop {
        if lines >= MAX_EVENT_LINES {
            scan.stream_limit_hit = true;
            break;
        }
        let read = match read_bounded_line(
            &mut reader,
            &mut line,
            MAX_EVENT_LINE_BYTES,
            &mut total,
            MAX_EVENT_STREAM_BYTES,
        ) {
            Ok(read) => read,
            Err(_) => {
                scan.parse_errors += 1;
                break;
            }
        };
        match read {
            LineRead::Eof => break,
            LineRead::Limit => {
                scan.stream_limit_hit = true;
                break;
            }
            LineRead::TooLong => {
                lines += 1;
                scan.line_limit_hit = true;
                continue;
            }
            LineRead::Line => {
                lines += 1;
                if line.iter().all(|byte| byte.is_ascii_whitespace()) {
                    continue;
                }
                let event = match serde_json::from_slice::<RawEvent>(&line) {
                    Ok(event) => event,
                    Err(_) => {
                        scan.parse_errors += 1;
                        continue;
                    }
                };
                scan.saw_event = true;
                if event.schema_version.unwrap_or(1) != 1 {
                    scan.schema_errors += 1;
                    continue;
                }
                if event.kind != "test.report" {
                    continue;
                }
                let Some(nodeid) = event.nodeid.clone().filter(|value| !value.is_empty()) else {
                    continue;
                };
                if scan.report_count >= MAX_EVENT_REPORTS {
                    scan.report_limit_hit = true;
                    break;
                }
                if !scan.reports.contains_key(&nodeid) && scan.reports.len() >= MAX_CASES {
                    scan.report_limit_hit = true;
                    break;
                }
                let when = event
                    .when
                    .clone()
                    .unwrap_or_else(|| "call".to_string());
                scan.reports
                    .entry(nodeid)
                    .or_default()
                    .insert(when, event);
                scan.report_count += 1;
            }
        }
    }
    scan
}

fn collect_results(
    events_path: &Path,
    junit_path: &Path,
    completed: bool,
) -> (Vec<RunCase>, ResultSource, Vec<String>) {
    let mut scan = scan_events(events_path);
    let mut unavailable = Vec::new();
    if scan.parse_errors > 0 {
        unavailable.push(format!("事件流有 {} 行无法解析", scan.parse_errors));
    }
    if scan.schema_errors > 0 {
        unavailable.push(format!(
            "事件流有 {} 条使用不支持的 schemaVersion",
            scan.schema_errors
        ));
    }
    if scan.stream_limit_hit {
        unavailable.push(format!(
            "事件流超过读取上限（{} MB / {} 行），后续事件已忽略",
            MAX_EVENT_STREAM_BYTES / (1024 * 1024),
            MAX_EVENT_LINES
        ));
    }
    if scan.line_limit_hit {
        unavailable.push(format!(
            "事件流存在超过 {} MB 的单行，已跳过",
            MAX_EVENT_LINE_BYTES / (1024 * 1024)
        ));
    }
    if scan.report_limit_hit {
        unavailable.push(format!(
            "事件报告数超过上限（{} 条 / {} 个用例）",
            MAX_EVENT_REPORTS, MAX_CASES
        ));
    }

    let event_cases = if scan.report_count > 0 {
        build_cases_from_events(std::mem::take(&mut scan.reports))
    } else {
        Vec::new()
    };
    let junit_cases = match crate::v5::junit::parse_junit_file(junit_path, MAX_CASES) {
        Ok(entries) if !entries.is_empty() => Some(build_cases_from_junit(&entries)),
        Ok(_) => None,
        Err(_) => {
            unavailable.push("JUnit 结果文件不可用".into());
            None
        }
    };
    let events_incomplete = scan.incomplete();
    let replace_events_with_junit = match junit_cases.as_ref() {
        Some(junit) => {
            junit.len() > event_cases.len() && (events_incomplete || !completed)
        }
        None => event_cases.is_empty(),
    };

    if let Some(junit) = junit_cases {
        if replace_events_with_junit || event_cases.is_empty() {
            unavailable.push(
                if event_cases.is_empty() {
                    "事件流缺失，结果降级为 JUnit".to_string()
                } else {
                    "事件流不完整，结果降级为 JUnit".to_string()
                },
            );
            unavailable.push("JUnit 不包含逐阶段 stdout/stderr 与附件详情".into());
            return (junit, ResultSource::Junit, unavailable);
        }
    }
    if !event_cases.is_empty() {
        return (event_cases, ResultSource::Events, unavailable);
    }
    if scan.saw_event {
        if event_cases.is_empty() {
            unavailable.push("事件流没有逐用例结果".into());
        }
        return (Vec::new(), ResultSource::Events, unavailable);
    }
    unavailable.push("没有逐用例结果（事件流与 JUnit 均缺失）".into());
    (Vec::new(), ResultSource::None, unavailable)
}

fn build_cases_from_events(
    reports: BTreeMap<String, BTreeMap<String, RawEvent>>,
) -> Vec<RunCase> {
    let mut cases = Vec::new();
    for (nodeid, phases) in reports {
        let setup = phases.get("setup");
        let call = phases.get("call");
        let teardown = phases.get("teardown");
        let setup_outcome = setup.and_then(|event| event.outcome.clone());
        let call_outcome = call.and_then(|event| event.outcome.clone());
        let teardown_outcome = teardown.and_then(|event| event.outcome.clone());
        let was_xfail = call
            .and_then(|event| event.wasxfail.as_deref())
            .or_else(|| setup.and_then(|event| event.wasxfail.as_deref()))
            .map(|value| !value.trim().is_empty())
            .unwrap_or(false);
        let state = if setup_outcome.as_deref() == Some("failed")
            || teardown_outcome.as_deref() == Some("failed")
        {
            CaseState::Error
        } else if call_outcome.as_deref() == Some("failed") {
            if was_xfail {
                CaseState::XPassed
            } else {
                CaseState::Failed
            }
        } else if call_outcome.as_deref() == Some("skipped")
            || setup_outcome.as_deref() == Some("skipped")
        {
            if was_xfail {
                CaseState::XFailed
            } else {
                CaseState::Skipped
            }
        } else if call_outcome.as_deref() == Some("passed") {
            if was_xfail {
                CaseState::XPassed
            } else {
                CaseState::Passed
            }
        } else if setup_outcome.is_none() && call_outcome.is_none() {
            CaseState::Unknown
        } else if call_outcome.is_none() {
            CaseState::Unknown
        } else {
            CaseState::Unknown
        };
        let message = ["setup", "call", "teardown"]
            .iter()
            .find_map(|phase| {
                phases.get(*phase).and_then(|event| {
                    if event.outcome.as_deref() == Some("failed") {
                        event.longrepr.clone().filter(|value| !value.is_empty())
                    } else {
                        None
                    }
                })
            })
            .or_else(|| {
                call.and_then(|event| event.longrepr.clone())
                    .filter(|value| !value.is_empty())
            });
        let mut stdout = String::new();
        let mut stderr = String::new();
        let mut sections = Vec::new();
        let mut duration = 0.0f64;
        for phase in ["setup", "call", "teardown"] {
            if let Some(event) = phases.get(phase) {
                duration += event.duration.unwrap_or(0.0);
                for section in &event.sections {
                    let lower = section.title.to_ascii_lowercase();
                    if lower.contains("stdout") {
                        if !stdout.is_empty() {
                            stdout.push('\n');
                        }
                        stdout.push_str(&section.content);
                    } else if lower.contains("stderr") {
                        if !stderr.is_empty() {
                            stderr.push('\n');
                        }
                        stderr.push_str(&section.content);
                    }
                    sections.push(OutputSection {
                        title: format!("{} / {}", phase, section.title),
                        content: section.content.clone(),
                    });
                }
            }
        }
        cases.push(RunCase {
            nodeid: nodeid.clone(),
            state,
            duration_ms: (duration * 1000.0).round().max(0.0) as u64,
            setup_outcome,
            call_outcome,
            teardown_outcome,
            message,
            stdout,
            stderr,
            sections,
            result_keys: vec![nodeid],
            was_xfail,
        });
    }
    cases
}

fn build_cases_from_junit(entries: &[serde_json::Value]) -> Vec<RunCase> {
    entries
        .iter()
        .map(|entry| {
            let status = entry
                .get("status")
                .and_then(serde_json::Value::as_str)
                .unwrap_or("unknown");
            let state = match status {
                "passed" => CaseState::Passed,
                "failed" => CaseState::Failed,
                "skipped" => CaseState::Skipped,
                "error" | "broken" => CaseState::Error,
                _ => CaseState::Unknown,
            };
            let keys: Vec<String> = entry
                .get("resultKeys")
                .and_then(serde_json::Value::as_array)
                .map(|values| {
                    values
                        .iter()
                        .filter_map(serde_json::Value::as_str)
                        .map(str::to_string)
                        .collect()
                })
                .unwrap_or_default();
            let nodeid = keys
                .first()
                .cloned()
                .or_else(|| entry.get("title").and_then(serde_json::Value::as_str).map(str::to_string))
                .unwrap_or_else(|| "junit:unknown".into());
            RunCase {
                nodeid,
                state,
                duration_ms: entry
                    .get("durationMs")
                    .and_then(serde_json::Value::as_u64)
                    .unwrap_or(0),
                setup_outcome: None,
                call_outcome: None,
                teardown_outcome: None,
                message: entry
                    .get("message")
                    .and_then(serde_json::Value::as_str)
                    .map(str::to_string),
                stdout: entry
                    .get("stdout")
                    .and_then(serde_json::Value::as_str)
                    .unwrap_or("")
                    .to_string(),
                stderr: String::new(),
                sections: Vec::new(),
                result_keys: keys,
                was_xfail: false,
            }
        })
        .collect()
}

pub fn get_run(
    state: &V5State,
    workspace_id: &str,
    scope_id: &str,
    run_id: &str,
) -> Result<Option<RunRecord>, HostError> {
    let paths = run_paths(state, workspace_id, scope_id, run_id);
    if !paths.record.is_file() {
        return Ok(None);
    }
    let mut record: RunRecord = state.read_json(&paths.record)?;
    if record.schema_version != RUN_SCHEMA_VERSION {
        recover_scope_if_idle(state, workspace_id, scope_id)?;
        return Ok(None);
    }
    if matches!(record.state, RunState::Running | RunState::Queued) {
        recover_scope_if_idle(state, workspace_id, scope_id)?;
        if !paths.record.is_file() {
            return Ok(None);
        }
        record = state.read_json(&paths.record)?;
        if record.schema_version != RUN_SCHEMA_VERSION {
            return Ok(None);
        }
    }
    Ok(Some(record))
}

fn recover_scope_if_idle(
    state: &V5State,
    workspace_id: &str,
    scope_id: &str,
) -> Result<(), HostError> {
    let lock_name = run_lock_name(scope_id);
    let guard = match state.lock(&lock_name, Duration::from_millis(0)) {
        Ok(guard) => guard,
        Err(error) => {
            if state.is_lock_held(&lock_name) {
                return Ok(());
            }
            return Err(error);
        }
    };
    recover_scope_locked(state, workspace_id, scope_id, None)?;
    drop(guard);
    Ok(())
}

fn recover_scope_locked(
    state: &V5State,
    workspace_id: &str,
    scope_id: &str,
    lease_wait: Option<Duration>,
) -> Result<(), HostError> {
    let runs_dir = state.scope_dir(workspace_id, scope_id).join("runs");
    if !runs_dir.is_dir() {
        return Ok(());
    }
    for entry in fs::read_dir(&runs_dir).map_err(|error| {
        HostError::new(
            "E_V5_STATE",
            format!("无法读取运行目录 {}：{error}", runs_dir.display()),
        )
    })? {
        let Ok(entry) = entry else { continue };
        if !entry
            .file_type()
            .map(|kind| kind.is_dir())
            .unwrap_or(false)
        {
            continue;
        }
        let directory = entry.path();
        let record_path = directory.join("run.json");
        let Ok(bytes) = fs::read(&record_path) else {
            continue;
        };
        let Ok(value) = serde_json::from_slice::<serde_json::Value>(&bytes) else {
            continue;
        };
        let schema = value
            .get("schemaVersion")
            .and_then(serde_json::Value::as_u64)
            .unwrap_or(0);
        if schema != RUN_SCHEMA_VERSION as u64 {
            if let Err(error) = fs::remove_dir_all(&directory) {
                log::log(
                    "WARN",
                    "v5.run",
                    &format!(
                        "无法清理旧运行目录 {}：{error}",
                        directory.display()
                    ),
                );
            }
            continue;
        }
        let mut record: RunRecord = match serde_json::from_value(value) {
            Ok(record) => record,
            Err(error) => {
                log::log(
                    "WARN",
                    "v5.run",
                    &format!(
                        "忽略无法解析的运行记录 {}：{error}",
                        record_path.display()
                    ),
                );
                continue;
            }
        };
        if record.workspace_id != workspace_id || record.scope_id != scope_id {
            continue;
        }
        if !matches!(record.state, RunState::Running | RunState::Queued) {
            continue;
        }
        if manager().is_active(&record.id) {
            continue;
        }
        let paths = run_paths(state, workspace_id, scope_id, &record.id);
        if lease_is_held(&paths.lease) {
            let Some(wait) = lease_wait else {
                continue;
            };
            let deadline = Instant::now() + wait;
            while lease_is_held(&paths.lease) {
                if Instant::now() >= deadline {
                    return Err(HostError::new(
                        "E_V5_RUN_ACTIVE",
                        "上一个运行进程尚未退出，暂不能启动新运行。",
                    ));
                }
                std::thread::sleep(Duration::from_millis(50));
            }
        }
        finalize_recovered_run(state, &mut record, &paths)?;
    }
    Ok(())
}

fn finalize_recovered_run(
    state: &V5State,
    record: &mut RunRecord,
    paths: &RunPaths,
) -> Result<(), HostError> {
    let canceled = paths.cancel.is_file();
    let timed_out = paths.timeout.is_file();
    let completion = read_completion(&paths.exit_file);
    let final_state = if canceled {
        RunState::Canceled
    } else if timed_out {
        RunState::TimedOut
    } else if let Some(completion) = completion.as_ref() {
        if completion.error.is_some() {
            RunState::Error
        } else {
            run_state_from_exit(Some(completion.exit_code), false)
        }
    } else {
        RunState::Interrupted
    };
    let completed = completion.is_some() && !canceled && !timed_out;
    let (cases, result_source, mut detail_unavailable) =
        collect_results(&paths.events, &paths.junit, completed);
    let counts = RunCounts::from_cases(&cases);
    record.state = final_state;
    record.exit_code = completion
        .as_ref()
        .map(|completion| completion.exit_code);
    record.finished_at = completion
        .as_ref()
        .and_then(|completion| completion.finished_at.clone())
        .or_else(|| Some(now_iso8601()));
    let started_ms = execution_started_ms(state, &paths.execution);
    let finished_ms = completion
        .as_ref()
        .map(|completion| completion.finished_at_unix_ms)
        .unwrap_or(0);
    if let Some(started_ms) = started_ms {
        if started_ms > 0 && finished_ms >= started_ms {
            record.duration_ms = finished_ms - started_ms;
        }
    }
    record.counts = counts;
    record.cases = cases;
    record.attachments = collect_attachments(&paths.attachments);
    record.result_source = result_source;
    record.reason = if completion.is_none() {
        if canceled {
            Some("用户取消（宿主中断后按取消标记恢复）".into())
        } else if timed_out {
            Some(format!(
                "运行超过配置的超时时间（{} 秒，宿主中断后按超时标记恢复）",
                record.timeout_secs.unwrap_or(0)
            ))
        } else {
            Some("宿主进程中断，已回收已落盘的结果。".into())
        }
    } else {
        reason_for_state(final_state, record.exit_code, record.timeout_secs)
    };
    if completion.is_none() {
        detail_unavailable.push("宿主中断，结果来自已落盘的事件流/JUnit".into());
    }
    record.detail_unavailable = detail_unavailable;
    state.write_json(&paths.record, record)?;
    let _ = fs::remove_file(&paths.cancel);
    let _ = fs::remove_file(&paths.timeout);
    Ok(())
}

pub fn list_runs(
    state: &V5State,
    workspace_id: &str,
    scope_id: &str,
    limit: Option<usize>,
) -> Result<Vec<RunSummary>, HostError> {
    let runs_dir = state.scope_dir(workspace_id, scope_id).join("runs");
    if !runs_dir.is_dir() {
        return Ok(Vec::new());
    }
    recover_scope_if_idle(state, workspace_id, scope_id)?;
    let mut summaries = Vec::new();
    for entry in fs::read_dir(&runs_dir).map_err(|error| {
        HostError::new(
            "E_V5_STATE",
            format!("无法读取运行目录 {}：{error}", runs_dir.display()),
        )
    })? {
        let Ok(entry) = entry else { continue };
        if !entry.file_type().map(|kind| kind.is_dir()).unwrap_or(false) {
            continue;
        }
        let Some(run_id) = entry.file_name().to_str().map(str::to_string) else {
            continue;
        };
        let paths = run_paths(state, workspace_id, scope_id, &run_id);
        if let Ok(record) = state.read_json::<RunRecord>(&paths.record) {
            if record.schema_version != RUN_SCHEMA_VERSION
                || record.workspace_id != workspace_id
                || record.scope_id != scope_id
            {
                continue;
            }
            summaries.push(record.summary());
        }
    }
    summaries.sort_by(|left, right| {
        right
            .started_at
            .cmp(&left.started_at)
            .then(right.id.cmp(&left.id))
    });
    if let Some(limit) = limit {
        summaries.truncate(limit);
    }
    Ok(summaries)
}

pub fn prune_runs(
    state: &V5State,
    workspace_id: &str,
    scope_id: &str,
    current_run_id: &str,
) -> Result<usize, HostError> {
    prune_runs_with_limits(
        state,
        workspace_id,
        scope_id,
        current_run_id,
        RUN_RETENTION_COUNT,
        RUN_RETENTION_BYTES,
    )
}

fn prune_runs_with_limits(
    state: &V5State,
    workspace_id: &str,
    scope_id: &str,
    current_run_id: &str,
    keep_count: usize,
    max_bytes: u64,
) -> Result<usize, HostError> {
    let runs_dir = state.scope_dir(workspace_id, scope_id).join("runs");
    if !runs_dir.is_dir() {
        return Ok(0);
    }
    let summaries = list_runs(state, workspace_id, scope_id, None)?;
    let mut total = 0u64;
    let mut terminal = Vec::new();
    for summary in &summaries {
        let (measured, complete) = directory_size(&runs_dir.join(&summary.id));
        // An incomplete scan must not make a run look small. Treat it as over
        // budget so it is evicted before a fully measured run.
        let size = if complete {
            measured
        } else {
            max_bytes.saturating_add(1)
        };
        total = total.saturating_add(size);
        if summary.state.is_terminal() {
            terminal.push((summary.id.clone(), size));
        }
    }
    let mut remove: Vec<(String, u64)> = Vec::new();
    let mut freed = 0u64;
    for (index, (id, size)) in terminal.iter().enumerate() {
        if index >= keep_count && id != current_run_id {
            remove.push((id.clone(), *size));
            freed = freed.saturating_add(*size);
        }
    }
    let mut remaining = total.saturating_sub(freed);
    for (id, size) in terminal.iter().rev() {
        if remaining <= max_bytes {
            break;
        }
        if id == current_run_id || remove.iter().any(|(existing, _)| existing == id) {
            continue;
        }
        remove.push((id.clone(), *size));
        remaining = remaining.saturating_sub(*size);
    }
    let mut deleted = 0usize;
    for (id, _) in remove {
        let directory = runs_dir.join(&id);
        if directory.is_dir() && fs::remove_dir_all(&directory).is_ok() {
            deleted += 1;
        }
    }
    Ok(deleted)
}

fn directory_size(path: &Path) -> (u64, bool) {
    let mut total = 0u64;
    let mut seen_entries = 0usize;
    let mut complete = true;
    let mut stack = vec![(path.to_path_buf(), 0usize)];
    while let Some((directory, depth)) = stack.pop() {
        if depth > MAX_SIZE_SCAN_DEPTH {
            complete = false;
            continue;
        }
        let Ok(entries) = fs::read_dir(&directory) else {
            complete = false;
            continue;
        };
        for entry in entries.filter_map(Result::ok) {
            seen_entries = seen_entries.saturating_add(1);
            if seen_entries > MAX_SIZE_SCAN_ENTRIES {
                return (total, false);
            }
            let Ok(file_type) = entry.file_type() else {
                complete = false;
                continue;
            };
            if file_type.is_symlink() {
                continue;
            }
            if file_type.is_dir() {
                stack.push((entry.path(), depth + 1));
            } else if file_type.is_file() {
                let Ok(metadata) = entry.metadata() else {
                    complete = false;
                    continue;
                };
                total = total.saturating_add(metadata.len());
            }
        }
    }
    (total, complete)
}

/// Run index for every scope in the workspace. The run center uses this view;
/// it is derived from the same canonical records as per-scope queries.
pub fn list_workspace_runs(
    state: &V5State,
    workspace: &Workspace,
    limit: Option<usize>,
) -> Result<Vec<RunSummary>, HostError> {
    let per_scope = limit.unwrap_or(500).max(1);
    let mut summaries = Vec::new();
    for component in &workspace.components {
        for scope in &component.test_scopes {
            summaries.extend(list_runs(
                state,
                &workspace.id,
                &scope.id,
                Some(per_scope),
            )?);
        }
    }
    summaries.sort_by(|left, right| {
        right
            .started_at
            .cmp(&left.started_at)
            .then_with(|| right.id.cmp(&left.id))
    });
    if let Some(limit) = limit {
        summaries.truncate(limit);
    }
    Ok(summaries)
}

pub fn cancel_run(run_id: &str) -> bool {
    manager().cancel(run_id)
}

/// Cancel a run that may belong to another host process.
///
/// Same-process runs are canceled through the in-memory manager. For another
/// process, a marker file in the run directory is observed by the running
/// process on its next poll. A terminal or orphaned run cannot be canceled.
pub fn request_cancel(
    state: &V5State,
    workspace_id: &str,
    scope_id: &str,
    run_id: &str,
) -> Result<bool, HostError> {
    let paths = run_paths(state, workspace_id, scope_id, run_id);
    if !paths.record.is_file() {
        return Ok(false);
    }
    let record: RunRecord = state.read_json(&paths.record)?;
    if record.workspace_id != workspace_id
        || record.scope_id != scope_id
        || record.schema_version != RUN_SCHEMA_VERSION
        || record.state.is_terminal()
    {
        return Ok(false);
    }
    let managed = manager().cancel(run_id);
    let active = managed
        || state.is_lock_held(&run_lock_name(scope_id))
        || lease_is_held(&paths.lease);
    if !active {
        return Ok(false);
    }
    fs::write(&paths.cancel, b"cancel\n").map_err(|error| {
        HostError::new(
            "E_V5_STATE",
            format!("无法写入运行取消请求：{error}"),
        )
    })?;
    Ok(true)
}

pub fn read_run_log(
    state: &V5State,
    workspace_id: &str,
    scope_id: &str,
    run_id: &str,
) -> Result<Option<String>, HostError> {
    let paths = run_paths(state, workspace_id, scope_id, run_id);
    if !paths.log.is_file() {
        return Ok(None);
    }
    read_log_tail(&paths.log).map(Some)
}

pub fn config_fingerprint(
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

fn display_path(path: &Path) -> String {
    let text = path.to_string_lossy();
    text.strip_prefix(r"\\?\")
        .unwrap_or(&text)
        .replace('\\', "/")
}

fn simplify_path(path: PathBuf) -> PathBuf {
    let text = path.to_string_lossy();
    if let Some(rest) = text.strip_prefix(r"\\?\") {
        return PathBuf::from(rest);
    }
    path
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::v5::model::{
        GitKind, ItemStatus, Role, TestScope, Workspace, SCANNER_VERSION,
    };
    use crate::v5::runtime;
    use std::sync::atomic::{AtomicU64, Ordering};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_dir(label: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!(
            "autotest-v5-run-{label}-{}-{}",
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

    fn fixture(root: &Path) -> (Workspace, String) {
        let scope = TestScope {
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
        };
        let workspace = Workspace {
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
                test_scopes: vec![scope],
                confidence: 1.0,
                evidence: Vec::new(),
                status: ItemStatus::Present,
                override_source: false,
                package_name: None,
                version: None,
            }],
            warnings: Vec::new(),
            stats: Default::default(),
        };
        (workspace, "scope-test".into())
    }

    fn prepare(root: &Path, state: &V5State) -> (Workspace, String) {
        let Some(python) = usable_python() else {
            panic!("the repository development venv must provide pytest");
        };
        let (workspace, scope_id) = fixture(root);
        runtime::select_python(
            state,
            &workspace,
            "cmp-test",
            Some(&display_path(&python)),
            ".",
        )
        .expect("select");
        (workspace, scope_id)
    }

    fn wait_for(
        state: &V5State,
        workspace_id: &str,
        scope_id: &str,
        run_id: &str,
        timeout: Duration,
    ) -> RunRecord {
        let started = Instant::now();
        loop {
            let record = get_run(state, workspace_id, scope_id, run_id)
                .expect("read run")
                .expect("run exists");
            if record.state.is_terminal() {
                return record;
            }
            if started.elapsed() > timeout {
                panic!("run did not finish: {:?}", record.state);
            }
            std::thread::sleep(Duration::from_millis(40));
        }
    }

    #[test]
    fn a_real_pytest_run_produces_events_and_redirects_artifacts() {
        let root = temp_dir("project");
        write(&root, "pytest.ini", "[pytest]\ntestpaths = tests\n");
        write(
            &root,
            "tests/test_ok.py",
            "def test_one():\n    assert 1 == 1\n\ndef test_two():\n    assert 2 == 2\n",
        );
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        let (workspace, scope_id) = prepare(&root, &state);
        let component = &workspace.components[0];
        let scope = &component.test_scopes[0];
        let record = start_run(
            &state,
            &workspace,
            component,
            scope,
            &RunRequest::default(),
            None,
        )
        .expect("start");
        assert_eq!(record.state, RunState::Running);
        let finished = wait_for(
            &state,
            &workspace.id,
            &scope_id,
            &record.id,
            Duration::from_secs(30),
        );
        assert_eq!(finished.state, RunState::Passed, "{:?}", finished.reason);
        assert_eq!(finished.counts.total, 2);
        assert_eq!(finished.counts.passed, 2);
        assert_eq!(finished.result_source, ResultSource::Events);
        assert_eq!(finished.cases.len(), 2);
        assert!(finished
            .cases
            .iter()
            .all(|case| case.state == CaseState::Passed));
        assert!(finished.events_path.ends_with("events.jsonl"));
        assert!(Path::new(&finished.events_path).exists());
        assert!(!root.join(".pytest_cache").exists());
        assert!(!root.join("tests").join("__pycache__").exists());
        let mut orphaned = finished.clone();
        orphaned.state = RunState::Running;
        orphaned.finished_at = None;
        orphaned.reason = None;
        orphaned.result_source = ResultSource::Pending;
        let paths = run_paths(&state, &workspace.id, &scope_id, &orphaned.id);
        state.write_json(&paths.record, &orphaned).expect("rewrite");
        let recovered = get_run(&state, &workspace.id, &scope_id, &orphaned.id)
            .expect("recover")
            .expect("record");
        assert_eq!(
            recovered.state,
            RunState::Passed,
            "a run that already wrote its exit marker must recover its real terminal state"
        );
        assert_eq!(recovered.counts.passed, 2);
        let indexed = list_workspace_runs(&state, &workspace, Some(10)).expect("index");
        assert!(indexed.iter().any(|summary| summary.id == finished.id));
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn a_failing_case_is_reported_and_cancel_stops_a_long_run() {
        let root = temp_dir("fail");
        write(&root, "pytest.ini", "[pytest]\ntestpaths = tests\n");
        write(
            &root,
            "tests/test_mixed.py",
            "import time\n\ndef test_fail():\n    assert 1 == 2\n\ndef test_slow():\n    time.sleep(20)\n",
        );
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        let (workspace, scope_id) = prepare(&root, &state);
        let component = &workspace.components[0];
        let scope = &component.test_scopes[0];
        let record = start_run(
            &state,
            &workspace,
            component,
            scope,
            &RunRequest {
                keyword: Some("test_fail".into()),
                ..Default::default()
            },
            None,
        )
        .expect("start failing run");
        let finished = wait_for(
            &state,
            &workspace.id,
            &scope_id,
            &record.id,
            Duration::from_secs(30),
        );
        assert_eq!(finished.state, RunState::Failed);
        assert_eq!(finished.counts.failed, 1);

        let slow = start_run(
            &state,
            &workspace,
            component,
            scope,
            &RunRequest {
                keyword: Some("test_slow".into()),
                ..Default::default()
            },
            None,
        )
        .expect("start slow run");
        let canceled_before_start = cancel_run(&slow.id);
        assert!(canceled_before_start);
        let finished = wait_for(
            &state,
            &workspace.id,
            &scope_id,
            &slow.id,
            Duration::from_secs(30),
        );
        assert_eq!(finished.state, RunState::Canceled, "{:?}", finished.reason);

        let timed = start_run(
            &state,
            &workspace,
            component,
            scope,
            &RunRequest {
                keyword: Some("test_slow".into()),
                timeout_secs: Some(1),
                ..Default::default()
            },
            None,
        )
        .expect("start timed run");
        let finished = wait_for(
            &state,
            &workspace.id,
            &scope_id,
            &timed.id,
            Duration::from_secs(30),
        );
        assert_eq!(finished.state, RunState::TimedOut, "{:?}", finished.reason);
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn missing_events_fall_back_to_junit_and_mark_details_degraded() {
        let root = temp_dir("junit");
        fs::write(root.join("events.jsonl"), "").unwrap();
        fs::write(
            root.join("junit.xml"),
            r#"<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testsuite name="pytest" tests="2">
    <testcase classname="tests.test_a" name="test_ok" time="0.010"/>
    <testcase classname="tests.test_a" name="test_bad" time="0.020">
      <failure message="boom">trace</failure>
    </testcase>
  </testsuite>
</testsuites>"#,
        )
        .unwrap();
        let (cases, source, unavailable) =
            collect_results(&root.join("events.jsonl"), &root.join("junit.xml"), false);
        assert_eq!(source, ResultSource::Junit);
        assert_eq!(cases.len(), 2);
        assert_eq!(cases[0].state, CaseState::Passed);
        assert_eq!(cases[1].state, CaseState::Failed);
        assert!(unavailable.iter().any(|item| item.contains("降级")));
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn exit_codes_map_to_the_v5_states() {
        assert_eq!(run_state_from_exit(Some(0), false), RunState::Passed);
        assert_eq!(run_state_from_exit(Some(1), false), RunState::Failed);
        assert_eq!(run_state_from_exit(Some(2), false), RunState::Interrupted);
        assert_eq!(run_state_from_exit(Some(3), false), RunState::Error);
        assert_eq!(run_state_from_exit(Some(4), false), RunState::Error);
        assert_eq!(run_state_from_exit(Some(5), false), RunState::NoTests);
        assert_eq!(run_state_from_exit(Some(130), false), RunState::Interrupted);
        assert_eq!(run_state_from_exit(Some(0), true), RunState::Canceled);
    }

    #[test]
    fn counts_cover_all_case_states() {
        let cases: Vec<RunCase> = [
            CaseState::Passed,
            CaseState::Failed,
            CaseState::Skipped,
            CaseState::XFailed,
            CaseState::XPassed,
            CaseState::Error,
            CaseState::Unknown,
        ]
        .iter()
        .enumerate()
        .map(|(index, state)| RunCase {
            nodeid: format!("test_{index}"),
            state: *state,
            duration_ms: 1,
            setup_outcome: None,
            call_outcome: None,
            teardown_outcome: None,
            message: None,
            stdout: String::new(),
            stderr: String::new(),
            sections: Vec::new(),
            result_keys: Vec::new(),
            was_xfail: false,
        })
        .collect();
        let counts = RunCounts::from_cases(&cases);
        assert_eq!(counts.total, 7);
        assert_eq!(counts.passed, 1);
        assert_eq!(counts.failed, 1);
        assert_eq!(counts.skipped, 1);
        assert_eq!(counts.xfailed, 1);
        assert_eq!(counts.xpassed, 1);
        assert_eq!(counts.errors, 1);
    }

    fn write_retention_run(state: &V5State, run_id: &str, started_at: &str, state_value: RunState) {
        let paths = run_paths(state, "ws-test", "scope-test", run_id);
        fs::create_dir_all(&paths.dir).expect("run dir");
        let record = RunRecord {
            schema_version: RUN_SCHEMA_VERSION,
            id: run_id.into(),
            workspace_id: "ws-test".into(),
            component_id: "cmp-test".into(),
            scope_id: "scope-test".into(),
            runner: "pytest".into(),
            adapter_version: adapters::ADAPTER_VERSION.into(),
            profile: None,
            targets: Vec::new(),
            markers: None,
            keyword: None,
            timeout_secs: None,
            state: state_value,
            exit_code: Some(0),
            reason: None,
            command: Vec::new(),
            cwd: ".".into(),
            runtime: None,
            config_fingerprint: None,
            started_at: started_at.into(),
            finished_at: Some(started_at.into()),
            duration_ms: 0,
            counts: RunCounts::default(),
            cases: Vec::new(),
            attachments: Vec::new(),
            result_source: ResultSource::Events,
            detail_unavailable: Vec::new(),
            log_path: display_path(&paths.log),
            junit_path: display_path(&paths.junit),
            events_path: display_path(&paths.events),
        };
        state.write_json(&paths.record, &record).expect("write run");
    }

    #[test]
    fn retention_keeps_the_newest_50_terminal_runs() {
        let root = temp_dir("retention-count");
        let state = V5State::new(&root);
        state.ensure().expect("state");
        for index in 0..55 {
            write_retention_run(
                &state,
                &format!("run-{index:03}"),
                &format!("2026-01-01T{:02}:{:02}:00Z", index / 60, index % 60),
                RunState::Passed,
            );
        }
        let deleted =
            prune_runs(&state, "ws-test", "scope-test", "run-054").expect("prune");
        assert_eq!(deleted, 5);
        let remaining =
            list_runs(&state, "ws-test", "scope-test", None).expect("list");
        assert_eq!(remaining.len(), 50);
        assert!(remaining.iter().all(|run| run.id != "run-000"));
        assert!(remaining.iter().any(|run| run.id == "run-054"));
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn retention_evicts_oldest_runs_when_the_size_budget_is_exceeded() {
        let root = temp_dir("retention-size");
        let state = V5State::new(&root);
        state.ensure().expect("state");
        for (index, id) in ["run-a", "run-b", "run-c"].iter().enumerate() {
            write_retention_run(
                &state,
                id,
                &format!("2026-01-01T00:0{index}:00Z"),
                RunState::Passed,
            );
        }
        let deleted = prune_runs_with_limits(
            &state,
            "ws-test",
            "scope-test",
            "run-c",
            50,
            0,
        )
        .expect("prune");
        assert_eq!(deleted, 2);
        let remaining =
            list_runs(&state, "ws-test", "scope-test", None).expect("list");
        assert_eq!(remaining.len(), 1);
        assert_eq!(remaining[0].id, "run-c");
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn a_cross_process_cancel_marker_stops_a_long_run() {
        let root = temp_dir("marker-cancel");
        write(&root, "pytest.ini", "[pytest]\ntestpaths = tests\n");
        write(
            &root,
            "tests/test_slow.py",
            "import time\n\ndef test_slow():\n    time.sleep(20)\n",
        );
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        let (workspace, scope_id) = prepare(&root, &state);
        let component = &workspace.components[0];
        let scope = &component.test_scopes[0];
        let record = start_run(
            &state,
            &workspace,
            component,
            scope,
            &RunRequest {
                keyword: Some("test_slow".into()),
                ..Default::default()
            },
            None,
        )
        .expect("start marker cancel run");
        let paths = run_paths(&state, &workspace.id, &scope_id, &record.id);
        fs::write(&paths.cancel, b"cancel\n").expect("write cancel marker");
        let finished = wait_for(
            &state,
            &workspace.id,
            &scope_id,
            &record.id,
            Duration::from_secs(30),
        );
        assert_eq!(
            finished.state,
            RunState::Canceled,
            "{:?}",
            finished.reason
        );
        assert!(!paths.cancel.exists());
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn request_cancel_writes_a_marker_only_for_an_active_run() {
        let root = temp_dir("request-cancel");
        let state = V5State::new(&root);
        state.ensure().expect("state");
        write_retention_run(
            &state,
            "run-fake",
            "2026-01-01T00:00:00Z",
            RunState::Running,
        );
        let run_lock = state
            .lock(&run_lock_name("scope-test"), Duration::from_millis(100))
            .expect("run lock");
        assert!(request_cancel(&state, "ws-test", "scope-test", "run-fake").expect("request"));
        let paths = run_paths(&state, "ws-test", "scope-test", "run-fake");
        assert!(paths.cancel.exists());
        drop(run_lock);
        assert!(!request_cancel(&state, "ws-test", "scope-test", "run-fake").expect("stale"));
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn attachments_are_collected_from_the_run_directory_and_previewed() {
        let root = temp_dir("attachments");
        let state = V5State::new(&root);
        state.ensure().expect("state");
        let paths = run_paths(&state, "ws-test", "scope-test", "run-attachments");
        fs::create_dir_all(&paths.attachments).expect("attachments dir");
        fs::write(paths.attachments.join("shot.txt"), b"hello").expect("text");
        fs::write(
            paths.attachments.join("shot.png"),
            [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a],
        )
        .expect("png");
        fs::create_dir_all(paths.attachments.join("nested")).expect("nested");
        fs::write(paths.attachments.join("nested/result.json"), b"{\"ok\":true}")
            .expect("json");

        let attachments = collect_attachments(&paths.attachments);
        assert_eq!(
            attachments
                .iter()
                .map(|item| item.name.as_str())
                .collect::<Vec<_>>(),
            vec!["nested/result.json", "shot.png", "shot.txt"]
        );
        let text = read_attachment(
            &state,
            "ws-test",
            "scope-test",
            "run-attachments",
            "shot.txt",
        )
        .expect("text attachment");
        assert_eq!(text.encoding, "utf8");
        assert_eq!(text.data.as_deref(), Some("hello"));
        let image = read_attachment(
            &state,
            "ws-test",
            "scope-test",
            "run-attachments",
            "shot.png",
        )
        .expect("image attachment");
        assert_eq!(image.encoding, "base64");
        assert!(image
            .data
            .as_deref()
            .unwrap_or("")
            .starts_with("iVBORw0KGgo"));
        let invalid = read_attachment(
            &state,
            "ws-test",
            "scope-test",
            "run-attachments",
            "../shot.txt",
        )
        .expect_err("invalid path");
        assert_eq!(invalid.code, "E_INVALID_PARAMS");
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn a_run_collects_files_written_to_the_attachments_directory() {
        let root = temp_dir("attachment-run");
        write(&root, "pytest.ini", "[pytest]\ntestpaths = tests\n");
        write(
            &root,
            "tests/test_attachment.py",
            "import os\nfrom pathlib import Path\n\ndef test_writes_attachment():\n    directory = Path(os.environ['AUTOTEST_ATTACHMENTS_DIR'])\n    (directory / 'shot.txt').write_text('hello', encoding='utf-8')\n    assert True\n",
        );
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        let (workspace, scope_id) = prepare(&root, &state);
        let component = &workspace.components[0];
        let scope = &component.test_scopes[0];
        let record = start_run(
            &state,
            &workspace,
            component,
            scope,
            &RunRequest::default(),
            None,
        )
        .expect("start attachment run");
        let finished = wait_for(
            &state,
            &workspace.id,
            &scope_id,
            &record.id,
            Duration::from_secs(30),
        );
        assert_eq!(finished.state, RunState::Passed, "{:?}", finished.reason);
        assert_eq!(finished.attachments.len(), 1);
        assert_eq!(finished.attachments[0].name, "shot.txt");
        assert_eq!(finished.attachments[0].mime, "text/plain");
        assert_eq!(finished.attachments[0].size, 5);
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn a_project_conftest_plugin_coexists_with_the_host_event_plugin() {
        let root = temp_dir("plugin");
        write(&root, "pytest.ini", "[pytest]\ntestpaths = tests\n");
        write(
            &root,
            "conftest.py",
            "import pytest\nfrom pathlib import Path\n\ndef pytest_configure(config):\n    (Path(config.rootpath) / 'project-plugin.marker').write_text('ok', encoding='utf-8')\n\n@pytest.fixture\ndef project_value():\n    return 41\n",
        );
        write(
            &root,
            "tests/test_plugin.py",
            "import pytest\n\ndef test_project_fixture(project_value):\n    assert project_value == 41\n\n@pytest.mark.smoke\ndef test_second():\n    assert True\n",
        );
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        let (workspace, scope_id) = prepare(&root, &state);
        let component = &workspace.components[0];
        let scope = &component.test_scopes[0];
        let record = start_run(
            &state,
            &workspace,
            component,
            scope,
            &RunRequest::default(),
            None,
        )
        .expect("start plugin run");
        let finished = wait_for(
            &state,
            &workspace.id,
            &scope_id,
            &record.id,
            Duration::from_secs(30),
        );
        assert_eq!(finished.state, RunState::Passed, "{:?}", finished.reason);
        assert_eq!(finished.counts.total, 2);
        assert_eq!(finished.result_source, ResultSource::Events);
        assert!(root.join("project-plugin.marker").is_file());
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn a_named_variant_applies_its_args_and_environment() {
        let root = temp_dir("variant");
        write(&root, "pytest.ini", "[pytest]\ntestpaths = tests\n");
        write(
            &root,
            "tests/test_variant.py",
            "import os\n\ndef test_variant_env():\n    assert os.environ.get('VARIANT_VALUE') == 'beta'\n",
        );
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        let (mut workspace, scope_id) = prepare(&root, &state);
        workspace.components[0].test_scopes[0]
            .variants
            .push(ScopeVariant {
                id: "beta".into(),
                args: vec!["-q".into()],
                env: BTreeMap::from([("VARIANT_VALUE".to_string(), "beta".to_string())]),
            });
        let component = &workspace.components[0];
        let scope = &component.test_scopes[0];
        let record = start_run(
            &state,
            &workspace,
            component,
            scope,
            &RunRequest {
                profile: Some("beta".into()),
                ..Default::default()
            },
            None,
        )
        .expect("start variant run");
        assert_eq!(record.profile.as_deref(), Some("beta"));
        assert!(record.command.iter().any(|arg| arg == "-q"));
        let finished = wait_for(
            &state,
            &workspace.id,
            &scope_id,
            &record.id,
            Duration::from_secs(30),
        );
        assert_eq!(finished.state, RunState::Passed, "{:?}", finished.reason);
        assert!(finished.config_fingerprint.is_some());
        let missing = start_run(
            &state,
            &workspace,
            component,
            scope,
            &RunRequest {
                profile: Some("missing".into()),
                ..Default::default()
            },
            None,
        )
        .expect_err("missing profile");
        assert_eq!(missing.code, "E_V5_PROFILE_NOT_FOUND");
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn xdist_workers_are_aggregated_by_the_controller_event_stream() {
        let Some(python) = usable_python() else {
            return;
        };
        let has_xdist = Command::new(&python)
            .args(["-c", "import xdist"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .map(|status| status.success())
            .unwrap_or(false);
        if !has_xdist {
            // CI installs pytest-xdist; local environments without it skip the
            // optional integration path instead of failing the whole suite.
            return;
        }
        let root = temp_dir("xdist");
        write(&root, "pytest.ini", "[pytest]\ntestpaths = tests\n");
        write(
            &root,
            "tests/test_workers.py",
            "def test_one():\n    assert True\n\ndef test_two():\n    assert 2 == 2\n",
        );
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        let (mut workspace, scope_id) = prepare(&root, &state);
        workspace.components[0].test_scopes[0]
            .variants
            .push(ScopeVariant {
                id: "xdist".into(),
                args: vec!["-n".into(), "2".into()],
                env: BTreeMap::new(),
            });
        let component = &workspace.components[0];
        let scope = &component.test_scopes[0];
        let record = start_run(
            &state,
            &workspace,
            component,
            scope,
            &RunRequest {
                profile: Some("xdist".into()),
                ..Default::default()
            },
            None,
        )
        .expect("start xdist run");
        assert!(record.command.iter().any(|arg| arg == "-n"));
        let finished = wait_for(
            &state,
            &workspace.id,
            &scope_id,
            &record.id,
            Duration::from_secs(30),
        );
        assert_eq!(finished.state, RunState::Passed, "{:?}", finished.reason);
        assert_eq!(finished.counts.total, 2);
        assert_eq!(finished.result_source, ResultSource::Events);
        assert_eq!(finished.cases.len(), 2);
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn a_real_pytest_run_supports_yaml_data_without_project_conftest() {
        let root = temp_dir("yaml-data");
        write(&root, "pytest.ini", "[pytest]\ntestpaths = tests\n");
        write(
            &root,
            "test_data/test_cases/users.yaml",
            "login:\n  - id: alice\n    user: alice\n    password: p1\n  - id: bob\n    user: bob\n    password: p2\n  - id: skipped\n    user: carol\n    password: p3\n    _skip: not ready\nsingle:\n  - id: one\n    user: ${AUTOTEST_V5_TEST_USER:-solo}\n",
        );
        write(
            &root,
            "tests/test_yaml.py",
            "import pytest\n\n@pytest.mark.yaml_data(file=\"users.yaml\", group=\"login\")\ndef test_login(user, password):\n    assert user and password\n\n@pytest.mark.yaml_data(file=\"users.yaml\", group=\"single\")\ndef test_single(user):\n    assert user == \"solo\"\n",
        );
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        let (workspace, scope_id) = prepare(&root, &state);
        let component = &workspace.components[0];
        let scope = &component.test_scopes[0];
        let record = start_run(
            &state,
            &workspace,
            component,
            scope,
            &RunRequest::default(),
            None,
        )
        .expect("start");
        let finished = wait_for(
            &state,
            &workspace.id,
            &scope_id,
            &record.id,
            Duration::from_secs(30),
        );
        assert_eq!(finished.state, RunState::Passed, "{:?}", finished.reason);
        assert_eq!(finished.counts.total, 4);
        assert_eq!(finished.counts.passed, 3);
        assert_eq!(finished.counts.skipped, 1);
        assert_eq!(finished.result_source, ResultSource::Events);
        let keys: Vec<&str> = finished.cases.iter().map(|case| case.nodeid.as_str()).collect();
        assert!(keys.iter().any(|key| key.ends_with("[alice]")), "{keys:?}");
        assert!(keys.iter().any(|key| key.ends_with("[bob]")), "{keys:?}");
        assert!(keys.iter().any(|key| key.ends_with("[skipped]")), "{keys:?}");
        assert!(keys.iter().any(|key| key.ends_with("[one]")), "{keys:?}");
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }
}
