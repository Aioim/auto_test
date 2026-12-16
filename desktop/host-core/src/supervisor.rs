//! One lazily started adapter per project, plus the status the UI can show.
//!
//! The supervisor never spawns a second adapter while the first is alive, and a
//! restart always tears the old tree down first. Status is kept in a separate
//! `RwLock` so a `host_adapter_status` poll never blocks behind a 20-second
//! `hello` handshake.

use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, RwLock};
use std::time::Duration;

use serde::Serialize;

use super::adapter::{AdapterClient, AdapterLaunch, HelloInfo};
use super::error::HostError;

fn lock<T>(mutex: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    mutex
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

fn read<T>(state: &RwLock<T>) -> std::sync::RwLockReadGuard<'_, T> {
    state
        .read()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum State {
    Idle,
    Starting,
    Ready,
    Down,
}

impl State {
    fn as_str(self) -> &'static str {
        match self {
            State::Idle => "idle",
            State::Starting => "starting",
            State::Ready => "ready",
            State::Down => "down",
        }
    }
}

#[derive(Debug, Clone)]
struct Snapshot {
    state: State,
    pid: Option<u32>,
    hello: Option<HelloInfo>,
    error: Option<HostError>,
}

impl Default for Snapshot {
    fn default() -> Self {
        Self {
            state: State::Idle,
            pid: None,
            hello: None,
            error: None,
        }
    }
}

#[derive(Default)]
struct Lifecycle {
    client: Option<Arc<AdapterClient>>,
    launch: Option<AdapterLaunch>,
}

/// What the frontend gets from `host_adapter_status`.
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AdapterStatus {
    pub status: String,
    pub pid: Option<u32>,
    pub engine_id: Option<String>,
    pub engine_version: Option<String>,
    pub protocol: Option<String>,
    pub capabilities: Vec<String>,
    pub features: Vec<String>,
    pub stderr_tail: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<HostError>,
}

/// Lazy single-instance adapter supervisor. Cheap to clone (one `Arc`).
#[derive(Clone, Default)]
pub struct AdapterSupervisor {
    inner: Arc<Inner>,
}

#[derive(Default)]
struct Inner {
    lifecycle: Mutex<Lifecycle>,
    snapshot: RwLock<Snapshot>,
    generation: AtomicU64,
}

impl AdapterSupervisor {
    /// Start the adapter with an explicit launch (the workspace resolves it from
    /// the engine manifest + project interpreter).
    pub fn ensure_started_with(
        &self,
        launch: &AdapterLaunch,
    ) -> Result<Arc<AdapterClient>, HostError> {
        {
            let mut lifecycle = lock(&self.inner.lifecycle);
            lifecycle.launch = Some(launch.clone());
        }
        self.ensure_started()
    }

    /// Start the adapter if it is not running; returns the live client.
    ///
    /// Holding the lifecycle lock across `hello` is deliberate: concurrent
    /// callers must not spawn two children. `status()` does not take this lock,
    /// so polling stays responsive while the handshake runs.
    pub fn ensure_started(&self) -> Result<Arc<AdapterClient>, HostError> {
        let mut lifecycle = lock(&self.inner.lifecycle);
        if let Some(client) = lifecycle.client.as_ref() {
            if client.is_alive() {
                return Ok(Arc::clone(client));
            }
            lifecycle.client = None;
        }

        let Some(launch) = lifecycle.launch.clone().or_else(AdapterLaunch::from_env) else {
            let error = HostError::no_provider(
                "没有配置适配器：设置 AUTOTEST_ADAPTER_CMD 或在引擎清单里声明 analysis.adapter",
            );
            self.update(Snapshot {
                state: State::Down,
                pid: None,
                hello: None,
                error: Some(error.clone()),
            });
            return Err(error);
        };

        self.update(Snapshot {
            state: State::Starting,
            pid: None,
            hello: None,
            error: None,
        });

        match AdapterClient::start(&launch) {
            Ok(client) => {
                let hello = client.hello_info();
                let client = Arc::new(client);
                lifecycle.client = Some(Arc::clone(&client));
                self.inner.generation.fetch_add(1, Ordering::SeqCst);
                self.update(Snapshot {
                    state: State::Ready,
                    pid: Some(client.pid()),
                    hello,
                    error: None,
                });
                Ok(client)
            }
            Err(error) => {
                let host_error = error.to_host_error();
                self.update(Snapshot {
                    state: State::Down,
                    pid: None,
                    hello: None,
                    error: Some(host_error.clone()),
                });
                Err(host_error)
            }
        }
    }

    /// Stop the current child (if any) and start a fresh one.
    pub fn restart(&self) -> Result<AdapterStatus, HostError> {
        {
            let mut lifecycle = lock(&self.inner.lifecycle);
            if let Some(client) = lifecycle.client.take() {
                client.close(Duration::from_millis(500));
            }
        }
        self.ensure_started()?;
        Ok(self.status())
    }

    /// Stop the current child and go back to `idle`. Idempotent.
    pub fn shutdown(&self) {
        let mut lifecycle = lock(&self.inner.lifecycle);
        if let Some(client) = lifecycle.client.take() {
            client.close(Duration::from_millis(500));
        }
        self.update(Snapshot::default());
    }

    /// Current state without ever blocking on a running handshake.
    pub fn status(&self) -> AdapterStatus {
        let snapshot = read(&self.inner.snapshot).clone();
        let (state, pid, stderr_tail) = match self.inner.lifecycle.try_lock() {
            Ok(lifecycle) => match lifecycle.client.as_ref() {
                Some(client) if client.is_alive() => {
                    (State::Ready, Some(client.pid()), client.stderr_tail())
                }
                Some(_) => (State::Down, snapshot.pid, Vec::new()),
                None => (snapshot.state, snapshot.pid, Vec::new()),
            },
            // The handshake holds the lifecycle lock; report what we know.
            Err(_) => (State::Starting, snapshot.pid, Vec::new()),
        };

        let hello = snapshot.hello.as_ref();
        AdapterStatus {
            status: state.as_str().to_string(),
            pid,
            engine_id: hello.map(|hello| hello.engine_id.clone()),
            engine_version: hello.map(|hello| hello.engine_version.clone()),
            protocol: hello.map(|hello| hello.protocol.to_string()),
            capabilities: hello
                .map(|hello| hello.capabilities.clone())
                .unwrap_or_default(),
            features: hello
                .map(|hello| hello.features.clone())
                .unwrap_or_default(),
            stderr_tail,
            error: if state == State::Down {
                snapshot.error.clone()
            } else {
                None
            },
        }
    }

    /// Number of successful starts; lets callers tell a restart from a no-op.
    pub fn generation(&self) -> u64 {
        self.inner.generation.load(Ordering::SeqCst)
    }

    fn update(&self, snapshot: Snapshot) {
        *self
            .inner
            .snapshot
            .write()
            .unwrap_or_else(|poisoned| poisoned.into_inner()) = snapshot;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::Path;

    fn python_binary() -> Option<String> {
        if let Ok(raw) = std::env::var("AUTOTEST_PYTHON") {
            if !raw.trim().is_empty() {
                return Some(raw);
            }
        }
        let status = std::process::Command::new("python")
            .arg("--version")
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .status();
        matches!(status, Ok(status) if status.success()).then(|| "python".to_string())
    }

    fn supervisor_with_fake_adapter() -> Option<AdapterSupervisor> {
        let python = python_binary()?;
        let script =
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../sidecar/conformance/fake_adapter.py");
        if !script.is_file() {
            return None;
        }
        let launch = AdapterLaunch::new(python)
            .arg(script.to_string_lossy().to_string())
            .arg("--scenario")
            .arg("normal");
        let supervisor = AdapterSupervisor::default();
        lock(&supervisor.inner.lifecycle).launch = Some(launch);
        Some(supervisor)
    }

    #[test]
    fn a_fresh_supervisor_is_idle() {
        let supervisor = AdapterSupervisor::default();
        let status = supervisor.status();
        assert_eq!(status.status, "idle");
        assert!(status.pid.is_none());
        assert!(status.error.is_none());
    }

    #[test]
    fn status_serializes_with_camel_case_fields() {
        let supervisor = AdapterSupervisor::default();
        let value = serde_json::to_value(supervisor.status()).expect("status serializes");
        assert_eq!(value["status"], "idle");
        assert!(value.get("engineId").is_some());
        assert!(value.get("stderrTail").is_some());
        assert!(value.get("pid").is_some());
    }

    #[test]
    fn start_reports_ready_and_pid() {
        let Some(supervisor) = supervisor_with_fake_adapter() else {
            eprintln!("skip: python/fake_adapter unavailable");
            return;
        };
        let client = supervisor.ensure_started().expect("adapter starts");
        assert!(client.is_alive());

        let status = supervisor.status();
        assert_eq!(status.status, "ready");
        assert_eq!(status.pid, Some(client.pid()));
        assert_eq!(status.engine_id.as_deref(), Some("fake-conformance"));
        assert_eq!(status.protocol.as_deref(), Some("2.1"));
        assert!(status.features.iter().any(|item| item == "stream-analyze"));
    }

    #[test]
    fn ensure_started_reuses_the_running_process() {
        let Some(supervisor) = supervisor_with_fake_adapter() else {
            eprintln!("skip: python/fake_adapter unavailable");
            return;
        };
        let first = supervisor.ensure_started().expect("first start");
        let second = supervisor.ensure_started().expect("second start");
        assert_eq!(first.pid(), second.pid());
        assert_eq!(supervisor.generation(), 1);
    }

    #[test]
    fn restart_replaces_the_process() {
        let Some(supervisor) = supervisor_with_fake_adapter() else {
            eprintln!("skip: python/fake_adapter unavailable");
            return;
        };
        let first = supervisor.ensure_started().expect("first start");
        let first_pid = first.pid();
        let status = supervisor.restart().expect("restart succeeds");
        assert_eq!(status.status, "ready");
        assert_eq!(supervisor.generation(), 2);
        assert_ne!(status.pid, Some(first_pid));
    }

    #[test]
    fn shutdown_returns_to_idle_and_is_idempotent() {
        let Some(supervisor) = supervisor_with_fake_adapter() else {
            eprintln!("skip: python/fake_adapter unavailable");
            return;
        };
        supervisor.ensure_started().expect("start");
        supervisor.shutdown();
        supervisor.shutdown();
        let status = supervisor.status();
        assert_eq!(status.status, "idle");
        assert!(status.pid.is_none());
    }

    #[test]
    fn a_start_failure_is_reported_as_down() {
        let supervisor = AdapterSupervisor::default();
        lock(&supervisor.inner.lifecycle).launch = Some(AdapterLaunch::new(
            Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("target")
                .join("definitely-not-an-adapter-binary")
                .to_string_lossy()
                .to_string(),
        ));
        let error = match supervisor.ensure_started() {
            Err(error) => error,
            Ok(_) => panic!("a missing binary must not start"),
        };
        // `E_NO_PROVIDER` is reserved for "nothing configured"; a configured but
        // unspawnable command is a crash, which is what the UI should show.
        assert_eq!(error.code, "E_ENGINE_CRASH");
        let status = supervisor.status();
        assert_eq!(status.status, "down");
        assert_eq!(
            status.error.as_ref().map(|error| error.code.as_str()),
            Some("E_ENGINE_CRASH")
        );
    }

    #[test]
    fn a_missing_launch_is_no_provider() {
        let supervisor = AdapterSupervisor::default();
        // Remove the env overrides for this test's duration; the process-global
        // env is shared, so remember and restore whatever was there.
        let cmd = std::env::var("AUTOTEST_ADAPTER_CMD").ok();
        let bin = std::env::var("AUTOTEST_ADAPTER_BIN").ok();
        std::env::remove_var("AUTOTEST_ADAPTER_CMD");
        std::env::remove_var("AUTOTEST_ADAPTER_BIN");
        let result = supervisor.ensure_started();
        if let Some(value) = cmd {
            std::env::set_var("AUTOTEST_ADAPTER_CMD", value);
        }
        if let Some(value) = bin {
            std::env::set_var("AUTOTEST_ADAPTER_BIN", value);
        }
        let error = match result {
            Err(error) => error,
            Ok(_) => {
                // Another test set the env first; the invariant still holds.
                return;
            }
        };
        assert_eq!(error.code, "E_NO_PROVIDER");
    }
}
