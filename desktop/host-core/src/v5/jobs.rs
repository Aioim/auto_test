//! Background workspace scan jobs.
//!
//! A job owns a `ScanControl`, exposes coarse phase progress, and runs the
//! normal workspace service in a worker thread. The map is process-local;
//! workspace metadata still uses the cross-process state lock.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::error::HostError;
use crate::time::now_iso8601;
use crate::v5::scan::{ScanOptions, ScanProgress};
use crate::v5::scan_control::ScanControl;
use crate::v5::scaffold::{self, ProjectInitRequest};
use crate::v5::service::WorkspaceService;
use crate::v5::state::V5State;

pub const JOB_SCHEMA_VERSION: u32 = 1;
pub const SCAN_TIMEOUT: Duration = Duration::from_secs(120);

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum ScanJobState {
    Queued,
    Running,
    Done,
    Failed,
    Canceled,
    TimedOut,
}

impl ScanJobState {
    pub fn is_terminal(self) -> bool {
        !matches!(self, ScanJobState::Queued | ScanJobState::Running)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ScanJobError {
    pub code: String,
    pub message: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub detail: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ScanJob {
    pub schema_version: u32,
    pub id: String,
    /// `add` or `rescan` or `init`.
    pub kind: String,
    pub state: ScanJobState,
    pub phase: String,
    pub message: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub percent: Option<u8>,
    pub path: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub workspace_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub nested_path: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub created: Option<bool>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub error: Option<ScanJobError>,
    pub created_at: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub started_at: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub finished_at: Option<String>,
}

#[derive(Default)]
pub struct ScanJobManager {
    jobs: Mutex<BTreeMap<String, ScanJob>>,
    controls: Mutex<BTreeMap<String, ScanControl>>,
}

impl ScanJobManager {
    pub fn global() -> &'static Arc<Self> {
        static MANAGER: OnceLock<Arc<ScanJobManager>> = OnceLock::new();
        MANAGER.get_or_init(|| Arc::new(ScanJobManager::default()))
    }

    pub fn get(&self, id: &str) -> Option<ScanJob> {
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

    pub fn start_add(self: &Arc<Self>, state: V5State, path: PathBuf) -> ScanJob {
        let job = new_job("add", display_path(&path), None);
        self.start(job, state, Some(path), None)
    }

    pub fn start_init(self: &Arc<Self>, state: V5State, request: ProjectInitRequest) -> ScanJob {
        let path = scaffold::target_path(&request)
            .map(|target| display_path(&target))
            .unwrap_or_else(|_| {
                format!("{}/{}", request.parent_dir.trim(), request.name.trim())
            });
        let job = new_job("init", path, None);
        self.start(job, state, None, Some(request))
    }

    pub fn start_rescan(
        self: &Arc<Self>,
        state: V5State,
        workspace_id: &str,
        path: PathBuf,
    ) -> ScanJob {
        let job = new_job("rescan", display_path(&path), Some(workspace_id.to_string()));
        self.start(job, state, Some(path), None)
    }

    fn start(
        self: &Arc<Self>,
        mut job: ScanJob,
        state: V5State,
        path: Option<PathBuf>,
        init_request: Option<ProjectInitRequest>,
    ) -> ScanJob {
        let control = ScanControl::new(Some(Instant::now() + SCAN_TIMEOUT));
        let id = job.id.clone();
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
        let progress_control = control.clone();
        std::thread::spawn(move || {
            manager.mark_running(&id);
            let progress_manager = Arc::clone(&manager);
            let progress_job = id.clone();
            let progress: ScanProgress = Arc::new(move |phase, percent, message| {
                progress_manager.update_progress(&progress_job, phase, percent, message);
            });
            let options = ScanOptions {
                control: Some(progress_control.clone()),
                progress: Some(progress),
                ..Default::default()
            };
            let service = WorkspaceService::new(state).with_options(options);
            let result: Result<(crate::v5::model::Workspace, Option<String>, Option<bool>), HostError> =
                match thread_job.kind.as_str() {
                    "rescan" => thread_job
                        .workspace_id
                        .as_deref()
                        .ok_or_else(|| {
                            HostError::new("E_V5_WORKSPACE_NOT_FOUND", "缺少工作区 ID")
                        })
                        .and_then(|workspace_id| service.rescan(workspace_id))
                        .map(|workspace| (workspace, None, None)),
                    "init" => init_request
                        .ok_or_else(|| HostError::new("E_INVALID_PARAMS", "缺少项目初始化参数"))
                        .and_then(|request| service.create_project(request))
                        .map(|outcome| {
                            (
                                outcome.workspace,
                                outcome.nested.map(|nested| nested.path),
                                Some(outcome.created),
                            )
                        }),
                    _ => path
                        .as_deref()
                        .ok_or_else(|| HostError::new("E_INVALID_PARAMS", "缺少工作区目录"))
                        .and_then(|path| service.add(path))
                        .map(|outcome| {
                            (
                                outcome.workspace,
                                outcome.nested.map(|nested| nested.path),
                                Some(outcome.created),
                            )
                        }),
                };
            match result {
                Ok((workspace, nested, created)) => {
                    manager.finish(&id, |job| {
                        job.state = ScanJobState::Done;
                        job.phase = "done".into();
                        job.message = if nested.is_some() {
                            "目录已归入现有工作区".into()
                        } else if job.kind == "init" {
                            "测试项目已创建并扫描完成".into()
                        } else if job.kind == "add" {
                            "工作区已添加并扫描完成".into()
                        } else {
                            "工作区已重新扫描".into()
                        };
                        job.percent = Some(100);
                        job.workspace_id = Some(workspace.id);
                        job.nested_path = nested;
                        job.created = created;
                        job.error = None;
                    });
                }
                Err(error) => {
                    let canceled = progress_control.is_cancelled();
                    let timed_out = !canceled
                        && progress_control
                            .deadline()
                            .map(|deadline| Instant::now() >= deadline)
                            .unwrap_or(false);
                    manager.finish(&id, |job| {
                        job.state = if canceled {
                            ScanJobState::Canceled
                        } else if timed_out {
                            ScanJobState::TimedOut
                        } else {
                            ScanJobState::Failed
                        };
                        job.phase = match job.state {
                            ScanJobState::Canceled => "canceled",
                            ScanJobState::TimedOut => "timed-out",
                            _ => "failed",
                        }
                        .into();
                        job.message = if canceled {
                            "扫描已取消".into()
                        } else if timed_out {
                            format!("扫描超过 {} 秒上限", SCAN_TIMEOUT.as_secs())
                        } else {
                            error.message.clone()
                        };
                        job.error = if canceled {
                            None
                        } else {
                            Some(ScanJobError {
                                code: error.code,
                                message: error.message,
                                detail: error
                                    .data
                                    .and_then(|data| {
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
        job.state = ScanJobState::Queued;
        job
    }

    fn mark_running(&self, id: &str) {
        self.update(id, |job| {
            if !job.state.is_terminal() {
                job.state = ScanJobState::Running;
                job.phase = "running".into();
                job.message = "扫描中".into();
                job.started_at = Some(now_iso8601());
            }
        });
    }

    fn update_progress(&self, id: &str, phase: &str, percent: Option<u8>, message: &str) {
        self.update(id, |job| {
            if !job.state.is_terminal() {
                job.phase = phase.to_string();
                job.percent = percent;
                job.message = message.to_string();
            }
        });
    }

    fn finish(&self, id: &str, apply: impl FnOnce(&mut ScanJob)) {
        self.update(id, |job| {
            apply(job);
            job.finished_at = Some(now_iso8601());
        });
    }

    fn update(&self, id: &str, apply: impl FnOnce(&mut ScanJob)) {
        let mut jobs = self
            .jobs
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        if let Some(job) = jobs.get_mut(id) {
            apply(job);
        }
    }
}

fn new_job(kind: &str, path: String, workspace_id: Option<String>) -> ScanJob {
    let created_at = now_iso8601();
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|duration| duration.as_nanos())
        .unwrap_or(0);
    let digest = Sha256::digest(format!("{kind}\0{path}\0{now}\0{}", std::process::id()).as_bytes());
    let hex: String = digest
        .iter()
        .take(8)
        .map(|byte| format!("{byte:02x}"))
        .collect();
    ScanJob {
        schema_version: JOB_SCHEMA_VERSION,
        id: format!("scan-{hex}"),
        kind: kind.to_string(),
        state: ScanJobState::Queued,
        phase: "queued".into(),
        message: "等待扫描".into(),
        percent: None,
        path,
        workspace_id,
        nested_path: None,
        created: None,
        error: None,
        created_at,
        started_at: None,
        finished_at: None,
    }
}

fn display_path(path: &Path) -> String {
    let text = path.to_string_lossy();
    text.strip_prefix(r"\\?\")
        .unwrap_or(&text)
        .replace('\\', "/")
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::v5::state::V5State;
    use std::fs;

    fn temp_dir(label: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!(
            "autotest-v5-job-{label}-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|duration| duration.as_nanos())
                .unwrap_or(0)
        ));
        fs::create_dir_all(&path).expect("temp dir");
        path
    }

    fn wait(manager: &ScanJobManager, id: &str) -> ScanJob {
        let started = Instant::now();
        loop {
            let job = manager.get(id).expect("job exists");
            if job.state.is_terminal() {
                return job;
            }
            if started.elapsed() > Duration::from_secs(30) {
                panic!("scan job did not finish: {:?}", job.state);
            }
            std::thread::sleep(Duration::from_millis(20));
        }
    }

    #[test]
    fn add_job_scans_and_returns_a_workspace() {
        let root = temp_dir("add");
        fs::create_dir_all(root.join("apps/web")).unwrap();
        fs::write(
            root.join("apps/web/package.json"),
            r#"{"name":"web","dependencies":{"react":"^19"}}"#,
        )
        .unwrap();
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        let manager = Arc::new(ScanJobManager::default());
        let job = manager.start_add(state.clone(), root.clone());
        let done = wait(&manager, &job.id);
        assert_eq!(done.state, ScanJobState::Done, "{:?}", done.error);
        assert!(done.workspace_id.is_some());
        assert_eq!(done.percent, Some(100));
        let workspace = state.load_model(done.workspace_id.as_deref().unwrap()).unwrap();
        assert!(workspace.components.iter().any(|component| component.path == "apps/web"));
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn init_job_scaffolds_and_scans_a_new_project() {
        let parent = temp_dir("init-parent");
        let state_root = temp_dir("init-state");
        let state = V5State::new(&state_root);
        let manager = Arc::new(ScanJobManager::default());
        let job = manager.start_init(
            state.clone(),
            ProjectInitRequest {
                parent_dir: display_path(&parent),
                name: "new-project".into(),
                template: None,
                python: None,
                git_init: false,
            },
        );
        assert_eq!(job.kind, "init");
        let done = wait(&manager, &job.id);
        assert_eq!(done.state, ScanJobState::Done, "{:?}", done.error);
        assert!(done.workspace_id.is_some());
        assert_eq!(done.created, Some(true));
        let workspace = state
            .load_model(done.workspace_id.as_deref().unwrap())
            .unwrap();
        assert!(workspace
            .components
            .iter()
            .any(|component| component.test_scopes.iter().any(|scope| scope.runner == "pytest")));
        assert!(parent.join("new-project/pytest.ini").is_file());
        let _ = fs::remove_dir_all(&parent);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn rescan_job_updates_an_existing_workspace() {
        let root = temp_dir("rescan");
        fs::write(root.join("package.json"), r#"{"name":"demo"}"#).unwrap();
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        let manager = Arc::new(ScanJobManager::default());
        let added = manager.start_add(state.clone(), root.clone());
        let added = wait(&manager, &added.id);
        let workspace_id = added.workspace_id.expect("workspace id");
        fs::create_dir_all(root.join("new-app")).unwrap();
        fs::write(
            root.join("new-app/package.json"),
            r#"{"name":"new-app","dependencies":{"react":"^19"}}"#,
        )
        .unwrap();
        let job = manager.start_rescan(state, &workspace_id, root.clone());
        let done = wait(&manager, &job.id);
        assert_eq!(done.state, ScanJobState::Done);
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }
}
