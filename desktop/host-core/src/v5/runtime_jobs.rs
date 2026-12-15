//! Background runtime bootstrap jobs.
//!
//! Mirrors the workspace scan job manager: a job owns a `ScanControl`, runs the
//! runtime bootstrap on a worker thread, exposes phase progress and logs, and
//! keeps the final `RuntimeReport` for the frontend.

use std::collections::BTreeMap;
use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::error::HostError;
use crate::time::now_iso8601;
use crate::v5::jobs::ScanJobError;
use crate::v5::runtime::{
    self, BootstrapUpdate, RuntimeBootstrapOptions, RuntimeReport,
};
use crate::v5::scan_control::ScanControl;
use crate::v5::service::WorkspaceService;
use crate::v5::state::V5State;

pub const RUNTIME_JOB_SCHEMA_VERSION: u32 = 1;
pub const BOOTSTRAP_TIMEOUT: Duration = Duration::from_secs(600);
const MAX_LOGS: usize = 120;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum RuntimeJobState {
    Queued,
    Running,
    Done,
    Failed,
    Canceled,
    TimedOut,
}

impl RuntimeJobState {
    pub fn is_terminal(self) -> bool {
        !matches!(self, RuntimeJobState::Queued | RuntimeJobState::Running)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RuntimeBootstrapJob {
    pub schema_version: u32,
    pub id: String,
    pub kind: String,
    pub state: RuntimeJobState,
    pub phase: String,
    pub message: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub percent: Option<u8>,
    pub workspace_id: String,
    pub component_id: String,
    pub language: String,
    #[serde(default)]
    pub logs: Vec<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub report: Option<RuntimeReport>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub error: Option<ScanJobError>,
    pub created_at: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub started_at: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub finished_at: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RuntimeBootstrapRequest {
    pub workspace_id: String,
    pub component_id: String,
    #[serde(default)]
    pub config_root: Option<String>,
    #[serde(default)]
    pub options: RuntimeBootstrapOptions,
}

#[derive(Default)]
pub struct RuntimeJobManager {
    jobs: Mutex<BTreeMap<String, RuntimeBootstrapJob>>,
    controls: Mutex<BTreeMap<String, ScanControl>>,
}

impl RuntimeJobManager {
    pub fn global() -> &'static Arc<Self> {
        static MANAGER: OnceLock<Arc<RuntimeJobManager>> = OnceLock::new();
        MANAGER.get_or_init(|| Arc::new(RuntimeJobManager::default()))
    }

    pub fn get(&self, id: &str) -> Option<RuntimeBootstrapJob> {
        self.jobs
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .get(id)
            .cloned()
    }

    pub fn cancel(&self, id: &str) -> bool {
        let jobs = self
            .jobs
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        let Some(job) = jobs.get(id) else {
            return false;
        };
        if job.state.is_terminal() {
            return false;
        }
        let controls = self
            .controls
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        if let Some(control) = controls.get(id) {
            control.cancel();
            true
        } else {
            false
        }
    }

    pub fn start(
        self: &Arc<Self>,
        state: V5State,
        request: RuntimeBootstrapRequest,
    ) -> RuntimeBootstrapJob {
        let job = new_job(&request);
        let id = job.id.clone();
        let control = ScanControl::new(Some(Instant::now() + BOOTSTRAP_TIMEOUT));
        {
            let mut jobs = self
                .jobs
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner());
            jobs.insert(id.clone(), job.clone());
            let terminal: Vec<String> = jobs
                .iter()
                .filter(|(_, value)| value.state.is_terminal())
                .map(|(key, _)| key.clone())
                .collect();
            if terminal.len() > 50 {
                for key in terminal.iter().take(terminal.len() - 50) {
                    jobs.remove(key);
                }
            }
        }
        {
            self.controls
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner())
                .insert(id.clone(), control.clone());
        }
        let thread_job = job.clone();
        let manager = Arc::clone(self);
        std::thread::spawn(move || {
            manager.mark_running(&id);
            let progress_manager = Arc::clone(&manager);
            let progress_job = id.clone();
            let progress = move |update: BootstrapUpdate| {
                progress_manager.update_progress(&progress_job, update);
            };
            let service = WorkspaceService::new(state);
            let result = service.bootstrap_runtime(
                &thread_job.workspace_id,
                &thread_job.component_id,
                request.config_root.as_deref(),
                &request.options,
                Some(&control),
                Some(&progress),
            );
            match result {
                Ok(report) => {
                    manager.finish(&id, |job| {
                        job.state = RuntimeJobState::Done;
                        job.phase = "done".into();
                        job.message = "运行环境已就绪".into();
                        job.percent = Some(100);
                        job.report = Some(report);
                        job.error = None;
                    });
                }
                Err(error) => {
                    let canceled = control.is_cancelled();
                    let timed_out = !canceled
                        && control
                            .deadline()
                            .map(|deadline| Instant::now() >= deadline)
                            .unwrap_or(false);
                    manager.finish(&id, |job| {
                        job.state = if canceled {
                            RuntimeJobState::Canceled
                        } else if timed_out {
                            RuntimeJobState::TimedOut
                        } else {
                            RuntimeJobState::Failed
                        };
                        job.phase = match job.state {
                            RuntimeJobState::Canceled => "canceled",
                            RuntimeJobState::TimedOut => "timed-out",
                            _ => "failed",
                        }
                        .into();
                        job.message = if canceled {
                            "环境初始化已取消".into()
                        } else if timed_out {
                            format!("环境初始化超过 {} 秒上限", BOOTSTRAP_TIMEOUT.as_secs())
                        } else {
                            error.message.clone()
                        };
                        job.error = if canceled {
                            None
                        } else {
                            Some(ScanJobError {
                                code: error.code,
                                message: error.message,
                                detail: error.data.and_then(|data| {
                                    data.get("detail")
                                        .and_then(|value| value.as_str())
                                        .map(str::to_string)
                                }),
                            })
                        };
                    });
                }
            }
            manager
                .controls
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner())
                .remove(&id);
        });
        job
    }

    fn mark_running(&self, id: &str) {
        self.update(id, |job| {
            if !job.state.is_terminal() {
                job.state = RuntimeJobState::Running;
                job.phase = "running".into();
                job.message = "正在初始化运行环境".into();
                job.started_at = Some(now_iso8601());
            }
        });
    }

    fn update_progress(&self, id: &str, update: BootstrapUpdate) {
        self.update(id, |job| {
            if job.state.is_terminal() {
                return;
            }
            job.phase = update.phase;
            job.percent = update.percent;
            job.message = update.message;
            if let Some(log) = update.log {
                if !log.is_empty() {
                    job.logs.push(log);
                    if job.logs.len() > MAX_LOGS {
                        let excess = job.logs.len() - MAX_LOGS;
                        job.logs.drain(..excess);
                    }
                }
            }
        });
    }

    fn finish(&self, id: &str, apply: impl FnOnce(&mut RuntimeBootstrapJob)) {
        self.update(id, |job| {
            apply(job);
            job.finished_at = Some(now_iso8601());
        });
    }

    fn update(&self, id: &str, apply: impl FnOnce(&mut RuntimeBootstrapJob)) {
        let mut jobs = self
            .jobs
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        if let Some(job) = jobs.get_mut(id) {
            apply(job);
        }
    }
}

fn new_job(request: &RuntimeBootstrapRequest) -> RuntimeBootstrapJob {
    let created_at = now_iso8601();
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|duration| duration.as_nanos())
        .unwrap_or(0);
    let digest = Sha256::digest(
        format!(
            "runtime-bootstrap\0{}\0{}\0{now}\0{}",
            request.workspace_id,
            request.component_id,
            std::process::id()
        )
        .as_bytes(),
    );
    let hex: String = digest
        .iter()
        .take(8)
        .map(|byte| format!("{byte:02x}"))
        .collect();
    RuntimeBootstrapJob {
        schema_version: RUNTIME_JOB_SCHEMA_VERSION,
        id: format!("runtime-{hex}"),
        kind: "runtime-bootstrap".into(),
        state: RuntimeJobState::Queued,
        phase: "queued".into(),
        message: "等待初始化运行环境".into(),
        percent: None,
        workspace_id: request.workspace_id.clone(),
        component_id: request.component_id.clone(),
        language: "python".into(),
        logs: Vec::new(),
        report: None,
        error: None,
        created_at,
        started_at: None,
        finished_at: None,
    }
}

/// Validate request options before a job is started, so obviously bad input
/// fails synchronously instead of inside the worker thread.
pub fn validate_request(request: &RuntimeBootstrapRequest) -> Result<(), HostError> {
    if request.workspace_id.trim().is_empty() {
        return Err(HostError::invalid_params("缺少工作区 ID"));
    }
    if request.component_id.trim().is_empty() {
        return Err(HostError::invalid_params("缺少组件 ID"));
    }
    if let Some(raw) = request.options.index_url.as_deref() {
        let value = raw.trim();
        if !value.is_empty() {
            let lower = value.to_ascii_lowercase();
            if value
                .chars()
                .any(|character| character.is_control() || character.is_whitespace())
                || (!lower.starts_with("http://") && !lower.starts_with("https://"))
            {
                return Err(HostError::new(
                    runtime::BOOTSTRAP_ERROR,
                    "indexUrl 必须是 http:// 或 https:// 地址，且不能包含空白。",
                ));
            }
        }
    }
    if let Some(raw) = request.options.offline_wheels.as_deref() {
        let value = raw.trim();
        if !value.is_empty() {
            let path = std::path::Path::new(value);
            if !path.is_dir() {
                return Err(HostError::new(
                    runtime::BOOTSTRAP_ERROR,
                    format!("离线 wheel 目录不存在或不是目录：{value}"),
                ));
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::path::PathBuf;

    fn temp_dir(label: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!(
            "autotest-v5-runtime-job-{label}-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|duration| duration.as_nanos())
                .unwrap_or(0)
        ));
        fs::create_dir_all(&path).expect("temp dir");
        path
    }

    fn wait(manager: &RuntimeJobManager, id: &str) -> RuntimeBootstrapJob {
        let started = Instant::now();
        loop {
            let job = manager.get(id).expect("job exists");
            if job.state.is_terminal() {
                return job;
            }
            if started.elapsed() > Duration::from_secs(30) {
                panic!("runtime job did not finish: {:?}", job.state);
            }
            std::thread::sleep(Duration::from_millis(20));
        }
    }

    #[test]
    fn request_validation_rejects_bad_options() {
        let base = RuntimeBootstrapRequest {
            workspace_id: "ws".into(),
            component_id: "cmp".into(),
            config_root: None,
            options: RuntimeBootstrapOptions::default(),
        };
        assert!(validate_request(&base).is_ok());

        let bad_url = RuntimeBootstrapRequest {
            options: RuntimeBootstrapOptions {
                index_url: Some("file:///tmp/simple".into()),
                ..Default::default()
            },
            ..base.clone()
        };
        assert!(validate_request(&bad_url).is_err());

        let missing_wheels = RuntimeBootstrapRequest {
            options: RuntimeBootstrapOptions {
                offline_wheels: Some("/definitely/missing/wheels".into()),
                ..Default::default()
            },
            ..base
        };
        assert!(validate_request(&missing_wheels).is_err());
    }

    #[test]
    fn failed_bootstrap_job_records_error_state() {
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        let manager = Arc::new(RuntimeJobManager::default());
        let job = manager.start(
            state,
            RuntimeBootstrapRequest {
                workspace_id: "missing-workspace".into(),
                component_id: "missing-component".into(),
                config_root: None,
                options: RuntimeBootstrapOptions::default(),
            },
        );
        assert_eq!(job.kind, "runtime-bootstrap");
        let done = wait(&manager, &job.id);
        assert_eq!(done.state, RuntimeJobState::Failed);
        assert!(done.error.is_some());
        assert!(done.report.is_none());
        let _ = fs::remove_dir_all(&state_root);
    }
}
