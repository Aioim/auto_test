//! Result import (L1): JUnit XML → join with the catalog → ledger record.
//!
//! No process is started: `run.import` parses an existing results directory,
//! joins entries to cases (`key` → `resultKeys` → title heuristic), and writes
//! one normalized ledger record. Mirrors the sidecar's
//! `execution/pipeline.py::import_results`, `results/join.py` and
//! `results/parsers/junit.py`, including the counters rule: status counters
//! cover matched entries only, `unmatched` is its own bucket, and
//! `total == sum(status counts) + unmatched`.

use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant};

use serde_json::{json, Map, Value};

use super::error::HostError;
use super::fs::atomic_write;
use super::manifest::EngineManifest;
use super::time::now_iso8601_ms;

const MAX_ATTACHMENT_BYTES: u64 = 64 * 1024 * 1024;
const MAX_ARTIFACT_FILES: usize = 500;
const LOG_TAIL_LINES: usize = 2000;
const LOG_TAIL_CHARS: usize = 64 * 1024;

#[path = "run_attachments.rs"]
mod run_attachments;
pub use run_attachments::run_attachment;
pub(crate) use run_attachments::{copy_attachments, copy_case_attachments};

#[path = "run_command.rs"]
mod run_command;
use run_command::{build_plan, clean_results, relative_native};
pub(crate) use run_command::{pathext, run_error};

#[path = "run_storage.rs"]
mod run_storage;
pub(crate) use run_storage::ui_status;
use run_storage::{artifacts_info, engine_dir, new_run_id, prune, to_posix, write_run};
pub use run_storage::{run_log, run_record_path, run_status};

#[path = "run_results.rs"]
mod run_results;
use run_results::aggregate_cases;
pub use run_results::import_results;
pub(crate) use run_results::{join_results, parse_junit, results_counts};

#[path = "process_job.rs"]
mod process_job;
use process_job::{ProcessHandle, ProcessJob};

#[derive(Clone)]
enum JobState {
    Running,
    Finished(Value),
    Failed(String),
}

struct Job {
    run_id: String,
    started_at: String,
    label: String,
    pid: u32,
    wake: Arc<Wake>,
    lines: Arc<Mutex<std::collections::VecDeque<String>>>,
    line_count: Arc<AtomicUsize>,
    state: Mutex<JobState>,
}

/// Event-style notification for a run worker.
///
/// Both workers used to sleep for 20 ms and poll a cancel flag / finish flag.
/// `Wake` lets the adapter notification thread and the command waiter thread
/// wake the worker immediately; the only remaining timeout is the actual run
/// deadline.
#[derive(Default)]
struct WakeState {
    revision: u64,
    cancelled: bool,
    finished: bool,
}

struct Wake {
    state: Mutex<WakeState>,
    ready: Condvar,
}

impl Wake {
    fn new() -> Arc<Self> {
        Arc::new(Self {
            state: Mutex::new(WakeState::default()),
            ready: Condvar::new(),
        })
    }

    fn lock(&self) -> std::sync::MutexGuard<'_, WakeState> {
        self.state
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    fn revision(&self) -> u64 {
        self.lock().revision
    }

    fn is_cancelled(&self) -> bool {
        self.lock().cancelled
    }

    fn is_finished(&self) -> bool {
        self.lock().finished
    }

    fn cancel(&self) {
        let mut state = self.lock();
        if !state.cancelled {
            state.cancelled = true;
            state.revision = state.revision.wrapping_add(1);
            self.ready.notify_all();
        }
    }

    fn finish(&self) {
        let mut state = self.lock();
        if !state.finished {
            state.finished = true;
            state.revision = state.revision.wrapping_add(1);
            self.ready.notify_all();
        }
    }

    /// Wait until finished, cancelled, or an explicit timeout. A wake that
    /// races with the check before this call changes `revision` under the same
    /// lock, so it cannot be lost.
    fn wait_change(&self, seen: u64, deadline: Option<Instant>) -> u64 {
        let mut state = self.lock();
        loop {
            if state.finished || state.revision != seen {
                return state.revision;
            }
            let Some(deadline) = deadline else {
                state = self
                    .ready
                    .wait(state)
                    .unwrap_or_else(|poisoned| poisoned.into_inner());
                continue;
            };
            let now = Instant::now();
            if now >= deadline {
                return state.revision;
            }
            let (next, _) = self
                .ready
                .wait_timeout(state, deadline.saturating_duration_since(now))
                .unwrap_or_else(|poisoned| poisoned.into_inner());
            state = next;
        }
    }
}

type EventSink = Option<Arc<dyn Fn(&str, Value) + Send + Sync>>;

/// One live command run at a time (same rule as the sidecar).
pub struct RunService {
    project_root: PathBuf,
    app_data: PathBuf,
    manifest: EngineManifest,
    python: String,
    cases: Mutex<Vec<Value>>,
    sink: EventSink,
    adapter: Option<super::supervisor::AdapterSupervisor>,
    active: Mutex<Option<Arc<Job>>>,
}

impl RunService {
    pub fn new(
        project_root: PathBuf,
        app_data: PathBuf,
        manifest: EngineManifest,
        python: String,
        cases: Vec<Value>,
        sink: EventSink,
        adapter: Option<super::supervisor::AdapterSupervisor>,
    ) -> Self {
        Self {
            project_root,
            app_data,
            manifest,
            python,
            cases: Mutex::new(cases),
            sink,
            adapter,
            active: Mutex::new(None),
        }
    }

    /// Short lock: is another run still executing?
    fn ensure_idle(&self) -> Result<(), HostError> {
        let active = self
            .active
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        if let Some(job) = active.as_ref() {
            let running = matches!(
                &*job
                    .state
                    .lock()
                    .unwrap_or_else(|poisoned| poisoned.into_inner()),
                JobState::Running
            );
            if running {
                return Err(run_error("E_RUN_BUSY", "已有运行在进行中"));
            }
        }
        Ok(())
    }

    /// Atomic check-and-install; never held while spawning or planning.
    fn install_job(&self, job: &Arc<Job>) -> Result<(), HostError> {
        let mut active = self
            .active
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        if let Some(existing) = active.as_ref() {
            let running = matches!(
                &*existing
                    .state
                    .lock()
                    .unwrap_or_else(|poisoned| poisoned.into_inner()),
                JobState::Running
            );
            if running {
                return Err(run_error("E_RUN_BUSY", "已有运行在进行中"));
            }
        }
        *active = Some(job.clone());
        Ok(())
    }

    pub fn start(&self, params: &Value) -> Result<Value, HostError> {
        self.ensure_idle()?;
        let targets: Vec<String> = params
            .get("targets")
            .and_then(Value::as_array)
            .map(|items| {
                items
                    .iter()
                    .filter_map(Value::as_str)
                    .map(str::to_string)
                    .collect()
            })
            .unwrap_or_default();
        let filters = params.get("filters").cloned().unwrap_or(json!({}));
        let env_label = params.get("env").and_then(Value::as_str);
        let label = params
            .get("label")
            .and_then(Value::as_str)
            .filter(|label| !label.is_empty())
            .unwrap_or("运行")
            .to_string();
        let timeout_sec = params
            .get("timeoutSec")
            .and_then(Value::as_u64)
            .unwrap_or(1800)
            .clamp(1, 7200);
        if self.manifest.execution.mode == "adapter" {
            return self.start_adapter(params, targets, filters, env_label, label, timeout_sec);
        }
        let plan = build_plan(
            &self.manifest,
            &self.project_root,
            &self.python,
            &targets,
            &filters,
            env_label,
        )?;
        let command_for_record = plan.argv.clone();
        let cwd_for_record = relative_native(&plan.cwd, &self.project_root);
        let results_for_record = plan.results_dir.clone();
        if let Some(spec) = self.manifest.execution.results.as_ref() {
            if spec.clean == "run" {
                if let Some(directory) = plan.results_dir.as_ref() {
                    clean_results(directory, &self.project_root);
                }
            }
        }

        let run_id = new_run_id();
        let started_at = now_iso8601_ms();
        let mut command = Command::new(&plan.argv[0]);
        if plan.raw_arg.is_some() {
            command.args(&plan.argv[1..4]);
        } else {
            command.args(&plan.argv[1..]);
        }
        command
            .current_dir(&plan.cwd)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .env_clear()
            .envs(plan.env.iter().map(|(key, value)| (key, value)));
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x0800_0000);
            if let Some(raw_arg) = &plan.raw_arg {
                command.raw_arg(raw_arg);
            }
        }
        let mut child = command
            .spawn()
            .map_err(|error| run_error("E_TOOLCHAIN", format!("无法启动命令：{error}")))?;
        let process_job = ProcessJob::attach(&child);
        let pid = child.id();
        let lines = Arc::new(Mutex::new(std::collections::VecDeque::new()));
        let line_count = Arc::new(AtomicUsize::new(0));
        let job = Arc::new(Job {
            run_id: run_id.clone(),
            started_at: started_at.clone(),
            label: label.clone(),
            pid,
            wake: Wake::new(),
            lines: lines.clone(),
            line_count: line_count.clone(),
            state: Mutex::new(JobState::Running),
        });
        if let Err(error) = self.install_job(&job) {
            terminate_process(&mut child, pid, process_job.as_ref());
            return Err(error);
        }

        let stdout = child.stdout.take();
        let stderr = child.stderr.take();
        let inner = Worker {
            project_root: self.project_root.clone(),
            app_data: self.app_data.clone(),
            manifest: self.manifest.clone(),
            cases: self.cases_snapshot(),
            sink: self.sink.clone(),
            job: job.clone(),
            run_id,
            command: command_for_record,
            cwd: cwd_for_record,
            results_dir: results_for_record,
            env: env_label.map(str::to_string),
        };
        std::thread::spawn(move || inner.run(child, stdout, stderr, timeout_sec, process_job));

        Ok(json!({
            "runId": job.run_id,
            "state": "running",
            "status": "running",
            "startedAt": started_at,
            "label": label,
        }))
    }

    /// Replace the catalog snapshot used by the next run (the workspace calls
    /// this right before `start`, so edits made since the service was created
    /// still join correctly).
    pub fn set_cases(&self, cases: Vec<Value>) {
        *self
            .cases
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner()) = cases;
    }

    /// The interpreter this service was created with.
    pub fn python(&self) -> &str {
        &self.python
    }

    /// Run id currently executing, if any.
    pub fn active_run_id(&self) -> Option<String> {
        let active = self
            .active
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .clone()?;
        let running = matches!(
            &*active
                .state
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner()),
            JobState::Running
        );
        running.then(|| active.run_id.clone())
    }

    fn cases_snapshot(&self) -> Vec<Value> {
        self.cases
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .clone()
    }

    pub fn cancel(&self, run_id: &str) -> Result<Value, HostError> {
        let active = self
            .active
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .clone();
        let Some(job) = active.filter(|job| job.run_id == run_id) else {
            return self
                .status(run_id, false)
                .or_else(|_| Err(run_error("E_RUN_NOT_FOUND", "运行不存在")));
        };
        let running = matches!(
            &*job
                .state
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner()),
            JobState::Running
        );
        if !running {
            return self.status(run_id, false);
        }
        job.wake.cancel();
        // The worker owns process termination. Waking its condvar lets it stop
        // the child immediately, while cancel itself returns without waiting
        // for an external `taskkill`/`kill` process.
        Ok(json!({ "runId": run_id, "state": "canceling", "status": "running" }))
    }

    /// Adapter-mode start: `run.start` goes to the analyzer process, results
    /// arrive through `run.finished` notifications.
    fn start_adapter(
        &self,
        _params: &Value,
        targets: Vec<String>,
        filters: Value,
        env: Option<&str>,
        label: String,
        timeout_sec: u64,
    ) -> Result<Value, HostError> {
        let Some(supervisor) = self.adapter.clone() else {
            return Err(run_error("E_ENGINE_UNAVAILABLE", "没有可用的适配器进程"));
        };
        self.ensure_idle()?;
        let run_id = new_run_id();
        let started_at = now_iso8601_ms();
        let job = Arc::new(Job {
            run_id: run_id.clone(),
            started_at: started_at.clone(),
            label: label.clone(),
            pid: 0,
            wake: Wake::new(),
            lines: Arc::new(Mutex::new(std::collections::VecDeque::new())),
            line_count: Arc::new(AtomicUsize::new(0)),
            state: Mutex::new(JobState::Running),
        });
        self.install_job(&job)?;
        let worker = AdapterWorker {
            supervisor,
            manifest: self.manifest.clone(),
            project_root: self.project_root.clone(),
            app_data: self.app_data.clone(),
            python: self.python.clone(),
            cases: self.cases_snapshot(),
            sink: self.sink.clone(),
            job: job.clone(),
            run_id,
            targets,
            filters,
            env: env.map(str::to_string),
            timeout_sec,
        };
        std::thread::spawn(move || worker.run());
        Ok(json!({
            "runId": job.run_id,
            "state": "running",
            "status": "running",
            "startedAt": started_at,
            "label": label,
        }))
    }

    /// Status of a live run or a finished ledger record.
    ///
    /// `include_tail` is off for normal polling: status readers only need the
    /// state/counts, while log diagnostics are fetched explicitly through
    /// `run.log` or `includeTail: true`. Skipping the tail also skips reading
    /// `run.log` for a finished run.
    pub fn status(&self, run_id: &str, include_tail: bool) -> Result<Value, HostError> {
        let active = self
            .active
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .clone();
        if let Some(job) = active.filter(|job| job.run_id == run_id) {
            let state = job
                .state
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner())
                .clone();
            let mut payload = match state {
                JobState::Running => json!({
                    "runId": run_id,
                    "state": "running",
                    "status": "running",
                    "startedAt": job.started_at,
                }),
                JobState::Finished(record) => record,
                JobState::Failed(message) => json!({
                    "runId": run_id,
                    "state": "failed",
                    "status": "failed",
                    "startedAt": job.started_at,
                    "message": message,
                }),
            };
            if include_tail {
                let tail = tail_of(&job.lines, 80);
                payload["logTail"] = Value::Array(tail);
                if payload.get("state").and_then(Value::as_str) == Some("running") {
                    payload["logLines"] = json!(job.line_count.load(Ordering::SeqCst));
                }
            }
            return Ok(payload);
        }
        run_status(&self.app_data, &self.manifest.id, run_id, include_tail)
            .ok_or_else(|| run_error("E_RUN_NOT_FOUND", "运行不存在"))
    }

    pub fn log(&self, run_id: &str) -> Value {
        self.active
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .as_ref()
            .filter(|job| job.run_id == run_id)
            .map(|job| {
                let text = tail_text(&job.lines);
                json!({
                    "runId": run_id,
                    "text": text,
                    "path": Value::Null,
                    "lines": job.line_count.load(Ordering::SeqCst),
                })
            })
            .unwrap_or_else(|| {
                run_log(&self.app_data, &self.manifest.id, run_id).unwrap_or(json!({
                    "runId": run_id,
                    "text": "",
                    "path": Value::Null,
                    "lines": 0,
                }))
            })
    }
}

struct Worker {
    project_root: PathBuf,
    app_data: PathBuf,
    manifest: EngineManifest,
    cases: Vec<Value>,
    sink: EventSink,
    job: Arc<Job>,
    run_id: String,
    command: Vec<String>,
    cwd: String,
    results_dir: Option<PathBuf>,
    env: Option<String>,
}

struct AdapterWorker {
    supervisor: super::supervisor::AdapterSupervisor,
    manifest: EngineManifest,
    project_root: PathBuf,
    app_data: PathBuf,
    python: String,
    cases: Vec<Value>,
    sink: EventSink,
    job: Arc<Job>,
    run_id: String,
    targets: Vec<String>,
    filters: Value,
    env: Option<String>,
    timeout_sec: u64,
}

impl AdapterWorker {
    fn emit(&self, event: &str, payload: Value) {
        if let Some(sink) = &self.sink {
            sink(event, payload);
        }
    }

    fn fail(&self, message: String) {
        *self
            .job
            .state
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner()) = JobState::Failed(message.clone());
        self.emit(
            "run.finished",
            json!({ "runId": self.run_id, "state": "failed", "message": message }),
        );
    }

    fn run(self) {
        let Some(launch) = self.manifest.adapter_launch(&self.python) else {
            self.fail("适配器未配置启动命令".to_string());
            return;
        };
        let client = match self.supervisor.ensure_started_with(&launch) {
            Ok(client) => client,
            Err(error) => {
                self.fail(error.message);
                return;
            }
        };

        let outcome = Arc::new(Mutex::new(None::<Value>));
        let wake = self.job.wake.clone();
        let sink_wake = wake.clone();
        let sink_outcome = outcome.clone();
        let lines = self.job.lines.clone();
        let counter = self.job.line_count.clone();
        let run_id = self.run_id.clone();
        client.set_notification_sink(Some(Arc::new(move |method, params| match method {
            "run.log" => {
                if params.get("runId").and_then(Value::as_str) != Some(run_id.as_str()) {
                    return;
                }
                let Some(line) = params.get("line").and_then(Value::as_str) else {
                    return;
                };
                counter.fetch_add(1, Ordering::SeqCst);
                let mut lines = lines
                    .lock()
                    .unwrap_or_else(|poisoned| poisoned.into_inner());
                if lines.len() == LOG_TAIL_LINES {
                    lines.pop_front();
                }
                lines.push_back(line.to_string());
            }
            "run.finished" => {
                if params.get("runId").and_then(Value::as_str) != Some(run_id.as_str()) {
                    return;
                }
                *sink_outcome
                    .lock()
                    .unwrap_or_else(|poisoned| poisoned.into_inner()) = Some(params.clone());
                sink_wake.finish();
            }
            _ => {}
        })));

        let params = json!({
            "runId": self.run_id,
            "targets": self.targets,
            "filters": self.filters,
            "env": self.env,
            "timeoutSec": self.timeout_sec,
        });
        if let Err(error) = client.call("run.start", params) {
            client.set_notification_sink(None);
            self.fail(error.message);
            return;
        }

        let deadline = Instant::now() + Duration::from_secs(self.timeout_sec + 30);
        let mut cancel_sent = false;
        let mut seen = wake.revision();
        loop {
            if wake.is_finished() {
                break;
            }
            if wake.is_cancelled() && !cancel_sent {
                cancel_sent = true;
                let _ = client.call("run.cancel", json!({ "runId": self.run_id }));
            }
            if Instant::now() >= deadline {
                break;
            }
            seen = wake.wait_change(seen, Some(deadline));
        }
        client.set_notification_sink(None);

        let outcome = outcome
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .take();
        let Some(outcome) = outcome else {
            self.fail("适配器没有在超时前报告 run.finished".to_string());
            return;
        };
        match self.record(&outcome) {
            Ok(record) => {
                *self
                    .job
                    .state
                    .lock()
                    .unwrap_or_else(|poisoned| poisoned.into_inner()) =
                    JobState::Finished(record.clone());
                self.emit(
                    "run.finished",
                    json!({
                        "runId": self.run_id,
                        "state": record["state"],
                        "status": record["status"],
                        "exitCode": record["exitCode"],
                        "durationMs": record["durationMs"],
                        "counts": record["counts"],
                        "unmatched": record["unmatched"].as_array().map(Vec::len).unwrap_or(0),
                    }),
                );
            }
            Err(error) => self.fail(error.message),
        }
    }

    fn record(&self, outcome: &Value) -> Result<Value, HostError> {
        let state = match outcome
            .get("state")
            .and_then(Value::as_str)
            .unwrap_or("failed")
        {
            "passed" => "succeeded",
            "failed" | "error" => "failed",
            "canceled" => "canceled",
            _ => "failed",
        };
        let mut cases: Vec<Value> = outcome
            .get("cases")
            .and_then(Value::as_array)
            .map(|items| {
                items
                    .iter()
                    .filter(|item| item.get("key").and_then(Value::as_str).is_some())
                    .cloned()
                    .collect()
            })
            .unwrap_or_default();
        let mut counts = Map::new();
        let source_counts = outcome.get("counts").cloned().unwrap_or(json!({}));
        for key in [
            "passed",
            "failed",
            "skipped",
            "broken",
            "error",
            "unknown",
            "unmatched",
        ] {
            let value = source_counts.get(key).and_then(Value::as_i64).unwrap_or(0);
            counts.insert(key.into(), json!(value));
        }
        let total = source_counts
            .get("total")
            .and_then(Value::as_i64)
            .unwrap_or(cases.len() as i64);
        counts.insert("total".into(), json!(total));
        let unmatched: Vec<Value> = outcome
            .get("unmatched")
            .and_then(Value::as_array)
            .map(|items| {
                items
                    .iter()
                    .filter(|item| item.is_object())
                    .cloned()
                    .collect()
            })
            .unwrap_or_default();
        let finished_at = now_iso8601_ms();
        let mut record = Map::new();
        record.insert("id".into(), json!(self.run_id));
        record.insert("source".into(), json!("live"));
        record.insert(
            "engine".into(),
            json!({ "id": self.manifest.id, "version": self.manifest.version }),
        );
        record.insert("label".into(), json!(self.job.label));
        record.insert("env".into(), json!(self.env));
        record.insert(
            "command".into(),
            outcome.get("command").cloned().unwrap_or(json!([])),
        );
        record.insert("cwd".into(), json!(self.manifest.execution.cwd));
        record.insert(
            "startedAt".into(),
            outcome
                .get("startedAt")
                .cloned()
                .unwrap_or_else(|| json!(self.job.started_at)),
        );
        record.insert("finishedAt".into(), json!(finished_at));
        record.insert(
            "durationMs".into(),
            json!(outcome
                .get("durationMs")
                .and_then(Value::as_u64)
                .unwrap_or(0)),
        );
        record.insert("state".into(), json!(state));
        record.insert("mode".into(), json!("adapter"));
        record.insert(
            "exitCode".into(),
            outcome.get("exitCode").cloned().unwrap_or(Value::Null),
        );
        record.insert("counts".into(), Value::Object(counts));
        record.insert("catalogCount".into(), json!(self.cases.len()));
        copy_case_attachments(
            &self.app_data,
            &self.manifest.id,
            &self.run_id,
            &self.project_root,
            &mut cases,
        );
        record.insert("cases".into(), Value::Array(cases));
        record.insert("unmatched".into(), Value::Array(unmatched));
        let top_attachments: Vec<Value> = outcome
            .get("attachments")
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default();
        let copied = copy_attachments(
            &self.app_data,
            &self.manifest.id,
            &self.run_id,
            &self.project_root,
            &top_attachments,
        );
        if !copied.is_empty() {
            record.insert("attachments".into(), Value::Array(copied));
        }
        let mut record = Value::Object(record);
        let tail = tail_text(&self.job.lines);
        if !tail.is_empty() {
            if let Some(log) = write_run_log(&self.app_data, &self.manifest.id, &self.run_id, &tail)
            {
                record["log"] = json!(log);
            }
        }
        let status = ui_status(&record);
        record["status"] = json!(status);
        write_run(&self.app_data, &self.manifest.id, &self.run_id, &record)?;
        if let Some(spec) = self.manifest.execution.results.as_ref() {
            prune(
                &self.app_data,
                &self.manifest.id,
                spec.max_runs,
                spec.max_bytes,
            );
        } else {
            prune(
                &self.app_data,
                &self.manifest.id,
                50,
                2 * 1024 * 1024 * 1024,
            );
        }
        Ok(record)
    }
}

impl Worker {
    fn emit(&self, event: &str, payload: Value) {
        if let Some(sink) = &self.sink {
            sink(event, payload);
        }
    }

    fn run(
        self,
        mut child: std::process::Child,
        stdout: Option<std::process::ChildStdout>,
        stderr: Option<std::process::ChildStderr>,
        timeout_sec: u64,
        mut process_job: Option<ProcessJob>,
    ) {
        let readers = read_lines(stdout, self.job.lines.clone(), self.job.line_count.clone())
            .into_iter()
            .chain(read_lines(
                stderr,
                self.job.lines.clone(),
                self.job.line_count.clone(),
            ))
            .collect::<Vec<_>>();

        // `Child::wait` blocks and needs ownership. The worker keeps a second
        // way to terminate the process and waits on `Wake`; the waiter only
        // reports the exit, so there is no 20 ms `try_wait` loop anymore.
        let process_handle = ProcessHandle::from_child(&child);
        let exit = Arc::new(Mutex::new(
            None::<std::io::Result<std::process::ExitStatus>>,
        ));
        let waiter_exit = exit.clone();
        let waiter_wake = self.job.wake.clone();
        let waiter = std::thread::spawn(move || {
            let status = child.wait();
            *waiter_exit
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner()) = Some(status);
            waiter_wake.finish();
        });

        let started = Instant::now();
        let deadline = started + Duration::from_secs(timeout_sec);
        let wake = self.job.wake.clone();
        let mut seen = wake.revision();
        let mut canceled = false;
        let mut timed_out = false;
        loop {
            if !canceled && wake.is_cancelled() {
                canceled = true;
                terminate_detached(self.job.pid, process_job.as_ref(), process_handle.as_ref());
            }
            if wake.is_finished() {
                break;
            }
            if !canceled && !timed_out && Instant::now() >= deadline {
                timed_out = true;
                terminate_detached(self.job.pid, process_job.as_ref(), process_handle.as_ref());
            }
            let wait_deadline = if canceled || timed_out {
                None
            } else {
                Some(deadline)
            };
            seen = wake.wait_change(seen, wait_deadline);
        }
        let _ = waiter.join();
        let exit_code = exit
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .take()
            .and_then(|status| status.ok())
            .and_then(|status| status.code());
        // A descendant that inherited stdout/stderr would otherwise keep the
        // readers blocked forever after the direct child exited. The job owns
        // the whole tree, so closing/terminating it cleans up those leftovers.
        if let Some(process_job) = process_job.take() {
            process_job.terminate();
        }
        for reader in readers {
            let _ = reader.join();
        }
        let finished_at = now_iso8601_ms();
        let duration_ms = started.elapsed().as_millis() as u64;
        let state = if canceled || timed_out {
            "canceled"
        } else if exit_code == Some(0) {
            "succeeded"
        } else {
            "failed"
        };
        let tail_text = tail_text(&self.job.lines);
        let result = (|| -> Result<Value, HostError> {
            let entries = match self.manifest.execution.results.as_ref() {
                Some(spec) => {
                    let directory = self.project_root.join(&spec.dir);
                    if directory.exists() {
                        parse_junit(&directory)?
                    } else {
                        Vec::new()
                    }
                }
                None => Vec::new(),
            };
            let order = self
                .manifest
                .execution
                .results
                .as_ref()
                .map(|spec| spec.join.clone())
                .unwrap_or_else(|| vec!["key".into(), "resultKeys".into(), "title".into()]);
            let join = join_results(&self.cases, &entries, &order);
            let results = self
                .manifest
                .execution
                .results
                .as_ref()
                .map(|spec| json!({ "format": spec.format, "dir": spec.dir }));
            let mut record = Map::new();
            record.insert("id".into(), json!(self.run_id));
            record.insert("source".into(), json!("live"));
            record.insert(
                "engine".into(),
                json!({ "id": self.manifest.id, "version": self.manifest.version }),
            );
            record.insert("label".into(), json!(self.job.label));
            record.insert("env".into(), json!(self.env));
            record.insert(
                "command".into(),
                Value::Array(self.command.iter().cloned().map(Value::String).collect()),
            );
            record.insert("cwd".into(), json!(self.cwd));
            record.insert("startedAt".into(), json!(self.job.started_at));
            record.insert("finishedAt".into(), json!(finished_at));
            record.insert("durationMs".into(), json!(duration_ms));
            record.insert("state".into(), json!(state));
            record.insert("exitCode".into(), json!(exit_code));
            record.insert("counts".into(), results_counts(&entries, &join));
            record.insert("catalogCount".into(), json!(self.cases.len()));
            record.insert("cases".into(), aggregate_cases(&self.cases, &join));
            record.insert("unmatched".into(), Value::Array(join.unmatched));
            if let Some(results) = results {
                record.insert("results".into(), results);
            }
            record.insert("mode".into(), json!(self.manifest.execution.mode));
            let mut record = Value::Object(record);
            if !tail_text.is_empty() {
                if let Some(log) =
                    write_run_log(&self.app_data, &self.manifest.id, &self.run_id, &tail_text)
                {
                    record["log"] = json!(log);
                }
            }
            let spec = self.manifest.execution.results.as_ref();
            if let Some(spec) = spec {
                if let Some(dir) = self.results_dir.as_ref() {
                    if let Some(info) =
                        artifacts_info(&self.app_data, &self.manifest.id, &self.run_id, &dir, spec)
                    {
                        record["artifacts"] = info;
                    }
                }
            }
            let status = ui_status(&record);
            record["status"] = json!(status);
            write_run(&self.app_data, &self.manifest.id, &self.run_id, &record)?;
            prune(
                &self.app_data,
                &self.manifest.id,
                spec.map(|spec| spec.max_runs).unwrap_or(50),
                spec.map(|spec| spec.max_bytes).unwrap_or(512 * 1024 * 1024),
            );
            Ok(record)
        })();

        match result {
            Ok(record) => {
                *self
                    .job
                    .state
                    .lock()
                    .unwrap_or_else(|poisoned| poisoned.into_inner()) =
                    JobState::Finished(record.clone());
                self.emit(
                    "run.finished",
                    json!({
                        "runId": self.run_id,
                        "state": record["state"],
                        "status": record["status"],
                        "exitCode": record["exitCode"],
                        "durationMs": record["durationMs"],
                        "counts": record["counts"],
                        "unmatched": record["unmatched"].as_array().map(Vec::len).unwrap_or(0),
                    }),
                );
            }
            Err(error) => {
                let message = error.message.clone();
                *self
                    .job
                    .state
                    .lock()
                    .unwrap_or_else(|poisoned| poisoned.into_inner()) =
                    JobState::Failed(message.clone());
                self.emit(
                    "run.finished",
                    json!({ "runId": self.run_id, "state": "failed", "message": message }),
                );
            }
        }
    }
}

fn read_lines<T: std::io::Read + Send + 'static>(
    stream: Option<T>,
    lines: Arc<Mutex<std::collections::VecDeque<String>>>,
    counter: Arc<AtomicUsize>,
) -> Option<std::thread::JoinHandle<()>> {
    let stream = stream?;
    Some(std::thread::spawn(move || {
        for line in BufReader::new(stream).lines().map_while(Result::ok) {
            counter.fetch_add(1, Ordering::SeqCst);
            let mut lines = lines
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner());
            if lines.len() == LOG_TAIL_LINES {
                lines.pop_front();
            }
            lines.push_back(line);
        }
    }))
}

fn tail_of(lines: &Arc<Mutex<std::collections::VecDeque<String>>>, limit: usize) -> Vec<Value> {
    let lines = lines
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    lines
        .iter()
        .rev()
        .take(limit)
        .rev()
        .map(|line| json!(line))
        .collect()
}

fn tail_text(lines: &Arc<Mutex<std::collections::VecDeque<String>>>) -> String {
    let lines = lines
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    let text = lines.iter().cloned().collect::<Vec<_>>().join("\n");
    if text.chars().count() <= LOG_TAIL_CHARS {
        text
    } else {
        let mut tail: Vec<char> = text.chars().rev().take(LOG_TAIL_CHARS).collect();
        tail.reverse();
        tail.into_iter().collect()
    }
}

fn write_run_log(app_data: &Path, engine_id: &str, run_id: &str, text: &str) -> Option<String> {
    let directory = engine_dir(app_data, engine_id)
        .join("artifacts")
        .join(run_id);
    std::fs::create_dir_all(&directory).ok()?;
    atomic_write(&directory.join("run.log"), text.as_bytes()).ok()?;
    Some(format!("artifacts/{run_id}/run.log"))
}

pub(crate) fn kill_tree(pid: u32) {
    #[cfg(windows)]
    {
        let _ = Command::new("taskkill")
            .args(["/T", "/F", "/PID", &pid.to_string()])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }
    #[cfg(unix)]
    {
        let _ = Command::new("kill")
            .args(["-KILL", &pid.to_string()])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }
}

/// Terminate the direct child through its owned handle first, then try to take
/// its descendants down with the platform tree-killer.
///
/// `taskkill` can be unavailable (restricted Windows sandboxes, stripped
/// images). The handle in `Child` still carries PROCESS_TERMINATE, so using it
/// keeps cancel/timeout reliable even when the external helper cannot run.
fn terminate_child(child: &mut std::process::Child, pid: u32) {
    let _ = child.kill();
    if pid != 0 {
        kill_tree(pid);
    }
}

/// Terminate a child whose `Child` handle was moved to the exit waiter.
fn terminate_detached(
    pid: u32,
    process_job: Option<&ProcessJob>,
    process_handle: Option<&ProcessHandle>,
) {
    if process_job.map(ProcessJob::terminate).unwrap_or(false) {
        return;
    }
    if process_handle
        .map(ProcessHandle::terminate)
        .unwrap_or(false)
    {
        return;
    }
    if pid != 0 {
        kill_tree(pid);
    }
}

/// Terminate the whole run through its Job Object when Windows gave us one;
/// otherwise use the direct child handle and the platform tree-killer.
fn terminate_process(child: &mut std::process::Child, pid: u32, process_job: Option<&ProcessJob>) {
    if process_job.map(ProcessJob::terminate).unwrap_or(false) {
        return;
    }
    terminate_child(child, pid);
}

#[cfg(test)]
#[path = "run_tests.rs"]
mod tests;
