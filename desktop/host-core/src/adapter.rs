//! NDJSON/JSON-RPC 2.0 client for one engine adapter process.
//!
//! One client owns exactly one child (`project × engine`). It mirrors the
//! sidecar's `analysis/client.py` behaviour that the conformance suite already
//! pins down:
//!
//! * the handshake is validated here (protocol major 2, minor negotiation,
//!   feature intersection, `analyze` capability);
//! * requests are matched by id and each method has its own timeout;
//! * streaming `analyze` receives an ack, then `analyze.batch` notifications,
//!   then the final response with the same id — the requester only sees batches
//!   and the final result;
//! * non-JSON stdout lines are skipped (with evidence), malformed frames fail
//!   every pending request as `E_ENGINE_PROTOCOL`;
//! * a crash or early exit fails pending requests as `E_ENGINE_CRASH`;
//! * `close` asks for `shutdown`, then kills the whole process tree.

use std::collections::{HashMap, VecDeque};
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender};
use std::sync::{Arc, Mutex, MutexGuard};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

use serde_json::{json, Map, Value};

use super::error::HostError;
use super::frame::{encode_frame, line_preview, FrameReader};

/// The host speaks protocol major 2 only.
pub const SUPPORTED_MAJOR: u32 = 2;
/// Minor implemented by this host; the effective minor is `min` of both sides.
pub const LATEST_MINOR: u32 = 1;
/// Features offered by the host in `hello`; the effective list is the intersection.
pub const HOST_FEATURES: &[&str] = &["stream-analyze"];

const HELLO_TIMEOUT: Duration = Duration::from_secs(20);
const DEFAULT_TIMEOUT: Duration = Duration::from_secs(30);
const STDERR_TAIL_LINES: usize = 200;
const CLOSE_GRACE: Duration = Duration::from_millis(500);
const TERMINATE_GRACE: Duration = Duration::from_secs(2);

/// Windows: no console window for an adapter, and its own process group so a
/// `taskkill /T` can reap pytest/playwright grandchildren.
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;
#[cfg(windows)]
const CREATE_NEW_PROCESS_GROUP: u32 = 0x0000_0200;

fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    // A panic in one helper thread must not poison every later call: the host
    // still needs to report the failure instead of panicking itself.
    mutex
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

/// A `major.minor` adapter protocol version.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct ProtocolVersion {
    pub major: u32,
    pub minor: u32,
}

impl std::fmt::Display for ProtocolVersion {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(formatter, "{}.{}", self.major, self.minor)
    }
}

/// The validated result of `hello`.
#[derive(Debug, Clone)]
pub struct HelloInfo {
    pub engine_id: String,
    pub engine_version: String,
    pub capabilities: Vec<String>,
    pub protocol: ProtocolVersion,
    pub features: Vec<String>,
    pub limits: Value,
}

/// A transport failure. `code` is the same `E_*` token the sidecar emitted for
/// the same situation, so the frontend keeps one vocabulary.
#[derive(Debug, Clone)]
pub struct AdapterError {
    pub code: &'static str,
    pub message: String,
    pub detail: Option<String>,
}

impl AdapterError {
    pub fn crash(message: impl Into<String>, detail: Option<String>) -> Self {
        Self {
            code: "E_ENGINE_CRASH",
            message: message.into(),
            detail,
        }
    }

    pub fn timeout(message: impl Into<String>, detail: Option<String>) -> Self {
        Self {
            code: "E_ENGINE_TIMEOUT",
            message: message.into(),
            detail,
        }
    }

    pub fn protocol(message: impl Into<String>, detail: Option<String>) -> Self {
        Self {
            code: "E_ENGINE_PROTOCOL",
            message: message.into(),
            detail,
        }
    }

    pub fn to_host_error(&self) -> HostError {
        let error = HostError::new(self.code, self.message.clone());
        match &self.detail {
            Some(detail) => error.with_detail(detail.clone()),
            None => error,
        }
    }
}

/// How to start one adapter process. Resolved by the host, never by the WebView.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AdapterLaunch {
    pub program: String,
    pub args: Vec<String>,
    pub cwd: Option<PathBuf>,
    pub env: Vec<(String, String)>,
}

impl AdapterLaunch {
    pub fn new(program: impl Into<String>) -> Self {
        Self {
            program: program.into(),
            args: Vec::new(),
            cwd: None,
            env: Vec::new(),
        }
    }

    pub fn arg(mut self, arg: impl Into<String>) -> Self {
        self.args.push(arg.into());
        self
    }

    pub fn args<I, S>(mut self, args: I) -> Self
    where
        I: IntoIterator<Item = S>,
        S: Into<String>,
    {
        self.args.extend(args.into_iter().map(Into::into));
        self
    }

    pub fn cwd(mut self, cwd: impl Into<PathBuf>) -> Self {
        self.cwd = Some(cwd.into());
        self
    }

    pub fn env(mut self, key: impl Into<String>, value: impl Into<String>) -> Self {
        self.env.push((key.into(), value.into()));
        self
    }

    /// Resolve the dev/packaged launch from the environment.
    ///
    /// `AUTOTEST_ADAPTER_CMD` wins (full command line, for custom setups), then
    /// `AUTOTEST_ADAPTER_BIN` (an already-built adapter executable). There is no
    /// fallback to an arbitrary program: without either variable the host
    /// reports `E_NO_PROVIDER` and does not spawn anything.
    pub fn from_env() -> Option<Self> {
        if let Ok(raw) = std::env::var("AUTOTEST_ADAPTER_CMD") {
            let mut parts = crate::command_line::split_command_line(&raw);
            if !parts.is_empty() {
                let program = parts.remove(0);
                return Some(Self {
                    program,
                    args: parts,
                    cwd: None,
                    env: Vec::new(),
                });
            }
        }
        if let Ok(raw) = std::env::var("AUTOTEST_ADAPTER_BIN") {
            if !raw.trim().is_empty() {
                return Some(Self {
                    program: raw,
                    args: Vec::new(),
                    cwd: None,
                    env: Vec::new(),
                });
            }
        }
        None
    }
}

#[derive(Debug)]
enum AdapterEvent {
    Batch(Value),
    Done(Result<Value, AdapterError>),
}

struct Pending {
    sender: Sender<AdapterEvent>,
    /// Streaming `analyze`: the first response is an ack, not the result.
    expect_done: bool,
}

struct Shared {
    child: Mutex<Child>,
    pending: Mutex<HashMap<u64, Pending>>,
    /// `analysisId -> request id`, so `analyze.batch` finds its stream.
    routes: Mutex<HashMap<String, u64>>,
    next_id: AtomicU64,
    stderr_tail: Mutex<VecDeque<String>>,
    notification_sink: Mutex<Option<Arc<dyn Fn(&str, &Value) + Send + Sync>>>,
    closed: AtomicBool,
}

impl Shared {
    fn new(child: Child) -> Self {
        Self {
            child: Mutex::new(child),
            pending: Mutex::new(HashMap::new()),
            routes: Mutex::new(HashMap::new()),
            next_id: AtomicU64::new(0),
            stderr_tail: Mutex::new(VecDeque::new()),
            notification_sink: Mutex::new(None),
            closed: AtomicBool::new(false),
        }
    }

    fn finish(&self, request_id: u64, result: Result<Value, AdapterError>) {
        let pending = lock(&self.pending).remove(&request_id);
        if let Some(pending) = pending {
            let _ = pending.sender.send(AdapterEvent::Done(result));
        }
    }

    fn dispatch(&self, frame: Value) {
        let Some(object) = frame.as_object() else {
            return;
        };

        let is_response = object.contains_key("id")
            && (object.contains_key("result") || object.contains_key("error"));
        if is_response {
            let Some(request_id) = object.get("id").and_then(Value::as_u64) else {
                return;
            };
            if let Some(error) = object.get("error") {
                let message = error
                    .get("message")
                    .and_then(Value::as_str)
                    .unwrap_or("适配器返回错误");
                let code = error
                    .get("code")
                    .map(|code| code.to_string())
                    .unwrap_or_else(|| "null".into());
                self.finish(
                    request_id,
                    Err(AdapterError::protocol(
                        format!("适配器错误：{message}"),
                        Some(format!("code={code}")),
                    )),
                );
                return;
            }

            let result = object.get("result").cloned().unwrap_or(Value::Null);
            let expect_done = lock(&self.pending)
                .get(&request_id)
                .map(|pending| pending.expect_done)
                .unwrap_or(false);
            if expect_done {
                let done = result.get("done").and_then(Value::as_bool) == Some(true)
                    || result.get("units").is_some();
                if !done {
                    let analysis_id = result
                        .get("analysisId")
                        .and_then(Value::as_str)
                        .filter(|value| !value.is_empty());
                    if analysis_id.is_none() {
                        self.finish(
                            request_id,
                            Err(AdapterError::protocol("流式确认响应缺少 analysisId", None)),
                        );
                    }
                    // Keep the pending request alive: batches and the final
                    // response follow with the same id.
                    return;
                }
            }
            self.finish(request_id, Ok(result));
            return;
        }

        let Some(method) = object.get("method").and_then(Value::as_str) else {
            return;
        };
        let params = object.get("params").cloned().unwrap_or(Value::Null);

        if method == "analyze.batch" {
            let Some(analysis_id) = params.get("analysisId").and_then(Value::as_str) else {
                return;
            };
            let request_id = lock(&self.routes).get(analysis_id).copied();
            if let Some(request_id) = request_id {
                let sender = lock(&self.pending)
                    .get(&request_id)
                    .map(|pending| pending.sender.clone());
                if let Some(sender) = sender {
                    let _ = sender.send(AdapterEvent::Batch(params));
                }
            }
            return;
        }

        let sink = lock(&self.notification_sink).clone();
        if let Some(sink) = sink {
            sink(method, &params);
        }
    }

    fn fail_all(&self, error: AdapterError) {
        let pending: Vec<Pending> = lock(&self.pending)
            .drain()
            .map(|(_id, pending)| pending)
            .collect();
        lock(&self.routes).clear();
        for pending in pending {
            let _ = pending.sender.send(AdapterEvent::Done(Err(error.clone())));
        }
    }

    fn push_stderr(&self, line: &str) {
        let mut tail = lock(&self.stderr_tail);
        if tail.len() == STDERR_TAIL_LINES {
            tail.pop_front();
        }
        tail.push_back(line.to_string());
    }

    fn stderr_tail(&self) -> Vec<String> {
        lock(&self.stderr_tail).iter().cloned().collect()
    }

    fn exit_detail(&self) -> String {
        let code = {
            let mut child = lock(&self.child);
            match child.try_wait() {
                Ok(Some(status)) => status
                    .code()
                    .map(|code| code.to_string())
                    .unwrap_or_else(|| "signal".into()),
                Ok(None) => "running".into(),
                Err(error) => format!("unknown ({error})"),
            }
        };
        let tail: Vec<String> = {
            let tail = lock(&self.stderr_tail);
            tail.iter()
                .rev()
                .take(3)
                .cloned()
                .collect::<Vec<_>>()
                .into_iter()
                .rev()
                .collect()
        };
        if tail.is_empty() {
            format!("exit={code}")
        } else {
            format!("exit={code} stderr={}", tail.join(" | "))
        }
    }
}

/// One adapter process plus its reader threads.
pub struct AdapterClient {
    shared: Arc<Shared>,
    stdin: Mutex<Option<ChildStdin>>,
    pid: u32,
    closed: AtomicBool,
    hello: Mutex<Option<HelloInfo>>,
    reader_thread: Mutex<Option<JoinHandle<()>>>,
    stderr_thread: Mutex<Option<JoinHandle<()>>>,
}

impl AdapterClient {
    /// Spawn the adapter and perform `hello`. On any handshake failure the
    /// process tree is terminated before the error is returned.
    pub fn start(launch: &AdapterLaunch) -> Result<Self, AdapterError> {
        if launch.program.trim().is_empty() {
            return Err(AdapterError::crash("适配器命令为空", None));
        }
        let mut command = Command::new(&launch.program);
        command
            .args(&launch.args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        if let Some(cwd) = &launch.cwd {
            command.current_dir(cwd);
        }
        // The adapter is Python in the common case; fixing UTF-8 keeps Windows'
        // ANSI code page out of the protocol stream.
        command
            .env("PYTHONUTF8", "1")
            .env("PYTHONIOENCODING", "utf-8");
        for (key, value) in &launch.env {
            command.env(key, value);
        }
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP);
        }
        #[cfg(unix)]
        {
            use std::os::unix::process::CommandExt;
            command.process_group(0);
        }

        let mut child = command.spawn().map_err(|error| {
            AdapterError::crash(
                format!("无法启动 analyzer：{error}"),
                Some(error.to_string()),
            )
        })?;
        let pid = child.id();
        let stdin = child
            .stdin
            .take()
            .ok_or_else(|| AdapterError::crash("analyzer stdin 不可用", None))?;
        let stdout = child
            .stdout
            .take()
            .ok_or_else(|| AdapterError::crash("analyzer stdout 不可用", None))?;
        let stderr = child
            .stderr
            .take()
            .ok_or_else(|| AdapterError::crash("analyzer stderr 不可用", None))?;

        let shared = Arc::new(Shared::new(child));
        let reader_thread = {
            let thread_shared = Arc::clone(&shared);
            let cleanup = Arc::clone(&shared);
            match std::thread::Builder::new()
                .name("host-adapter-stdout".into())
                .spawn(move || read_stdout(thread_shared, stdout))
            {
                Ok(handle) => handle,
                Err(error) => {
                    terminate_tree(pid);
                    let _ = lock(&cleanup.child).kill();
                    return Err(AdapterError::crash(
                        "无法启动 analyzer 读线程",
                        Some(error.to_string()),
                    ));
                }
            }
        };
        let stderr_thread = {
            let thread_shared = Arc::clone(&shared);
            let cleanup = Arc::clone(&shared);
            match std::thread::Builder::new()
                .name("host-adapter-stderr".into())
                .spawn(move || read_stderr(thread_shared, stderr))
            {
                Ok(handle) => handle,
                Err(error) => {
                    cleanup.closed.store(true, Ordering::SeqCst);
                    terminate_tree(pid);
                    let _ = lock(&cleanup.child).kill();
                    let _ = reader_thread.join();
                    return Err(AdapterError::crash(
                        "无法启动 analyzer 日志线程",
                        Some(error.to_string()),
                    ));
                }
            }
        };

        let client = Self {
            shared,
            stdin: Mutex::new(Some(stdin)),
            pid,
            closed: AtomicBool::new(false),
            hello: Mutex::new(None),
            reader_thread: Mutex::new(Some(reader_thread)),
            stderr_thread: Mutex::new(Some(stderr_thread)),
        };

        match client.hello() {
            Ok(hello) => {
                if !hello.capabilities.iter().any(|item| item == "analyze") {
                    client.close(CLOSE_GRACE);
                    return Err(AdapterError::protocol("适配器没有声明 analyze 能力", None));
                }
                *lock(&client.hello) = Some(hello);
                Ok(client)
            }
            Err(error) => {
                client.close(CLOSE_GRACE);
                Err(error)
            }
        }
    }

    pub fn pid(&self) -> u32 {
        self.pid
    }

    pub fn hello_info(&self) -> Option<HelloInfo> {
        lock(&self.hello).clone()
    }

    /// `true` while the process exists and the client was not closed.
    pub fn is_alive(&self) -> bool {
        !self.closed.load(Ordering::SeqCst) && self.process_running()
    }

    fn process_running(&self) -> bool {
        let mut child = lock(&self.shared.child);
        match child.try_wait() {
            Ok(status) => status.is_none(),
            Err(_) => false,
        }
    }

    pub fn stderr_tail(&self) -> Vec<String> {
        self.shared.stderr_tail()
    }

    /// Route non-batch notifications (`run.log` / `run.finished` / ...).
    pub fn set_notification_sink(&self, sink: Option<Arc<dyn Fn(&str, &Value) + Send + Sync>>) {
        *lock(&self.shared.notification_sink) = sink;
    }

    /// Ask the adapter to shut down, then kill whatever is left of its tree.
    pub fn close(&self, grace: Duration) {
        if self.closed.swap(true, Ordering::SeqCst) {
            return;
        }
        if self.process_running() {
            // Best effort: the tree is terminated below either way.
            let _ = self.request("shutdown", json!({}), grace);
        }
        self.shared.closed.store(true, Ordering::SeqCst);
        self.terminate();
        self.join_threads();
        self.shared.fail_all(AdapterError::crash(
            "analyzer 已关闭",
            Some(format!("pid={}", self.pid)),
        ));
        lock(&self.stdin).take();
    }

    fn terminate(&self) {
        if self.process_running() {
            terminate_tree(self.pid);
        }
        let deadline = Instant::now() + TERMINATE_GRACE;
        while self.process_running() && Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(20));
        }
        let mut child = lock(&self.shared.child);
        if child.try_wait().ok().flatten().is_none() {
            let _ = child.kill();
        }
        let _ = child.wait();
    }

    fn join_threads(&self) {
        for handle in [
            lock(&self.reader_thread).take(),
            lock(&self.stderr_thread).take(),
        ]
        .into_iter()
        .flatten()
        {
            let _ = handle.join();
        }
    }

    // -- requests ---------------------------------------------------------

    /// One request/response round trip with an explicit timeout.
    pub fn request(
        &self,
        method: &str,
        params: Value,
        timeout: Duration,
    ) -> Result<Value, AdapterError> {
        let (request_id, receiver) = self.begin_request(method, params, false, None)?;
        let outcome = self.collect(receiver, timeout, method, |_| {});
        lock(&self.shared.pending).remove(&request_id);
        outcome
    }

    /// Call with the per-method default timeout (20s hello, 120s analyze, ...).
    pub fn call(&self, method: &str, params: Value) -> Result<Value, AdapterError> {
        self.request(method, params, default_timeout(method))
    }

    /// Streaming `analyze`: `on_batch` receives every `analyze.batch` payload,
    /// the return value is the final response.
    ///
    /// The analysis id is taken from `params.analysisId`, because that is the
    /// id the adapter echoes in every batch; keeping one source of truth means
    /// a caller cannot register the stream under a different name than it sends.
    pub fn analyze_streaming<F: FnMut(&Value)>(
        &self,
        params: Value,
        timeout: Duration,
        on_batch: F,
    ) -> Result<Value, AdapterError> {
        let analysis_id = params
            .get("analysisId")
            .and_then(Value::as_str)
            .filter(|value| !value.is_empty())
            .ok_or_else(|| AdapterError::protocol("analyze 缺少 analysisId", None))?
            .to_string();
        let (request_id, receiver) =
            self.begin_request("analyze", params, true, Some(analysis_id.as_str()))?;
        let outcome = self.collect(receiver, timeout, "analyze", on_batch);
        lock(&self.shared.pending).remove(&request_id);
        lock(&self.shared.routes).remove(&analysis_id);
        outcome
    }

    pub fn hello(&self) -> Result<HelloInfo, AdapterError> {
        let params = json!({
            "protocol": {"major": SUPPORTED_MAJOR, "minor": LATEST_MINOR},
            "features": HOST_FEATURES,
        });
        let result = self.request("hello", params, HELLO_TIMEOUT)?;
        parse_hello(&result)
    }

    fn begin_request(
        &self,
        method: &str,
        params: Value,
        expect_done: bool,
        analysis_id: Option<&str>,
    ) -> Result<(u64, Receiver<AdapterEvent>), AdapterError> {
        let request_id = self.shared.next_id.fetch_add(1, Ordering::SeqCst) + 1;
        let (sender, receiver) = mpsc::channel();
        lock(&self.shared.pending).insert(
            request_id,
            Pending {
                sender,
                expect_done,
            },
        );
        if let Some(analysis_id) = analysis_id {
            lock(&self.shared.routes).insert(analysis_id.to_string(), request_id);
        }

        let frame = json!({
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": params,
        });
        if let Err(error) = self.write_frame(&frame) {
            lock(&self.shared.pending).remove(&request_id);
            if let Some(analysis_id) = analysis_id {
                lock(&self.shared.routes).remove(analysis_id);
            }
            return Err(error);
        }
        Ok((request_id, receiver))
    }

    fn collect<F: FnMut(&Value)>(
        &self,
        receiver: Receiver<AdapterEvent>,
        timeout: Duration,
        method: &str,
        mut on_batch: F,
    ) -> Result<Value, AdapterError> {
        let deadline = Instant::now() + timeout;
        loop {
            let remaining = deadline.saturating_duration_since(Instant::now());
            if remaining.is_zero() {
                return Err(AdapterError::timeout(
                    format!("analyzer 方法 {method} 超时"),
                    Some(format!("timeout={timeout:?}")),
                ));
            }
            match receiver.recv_timeout(remaining) {
                Ok(AdapterEvent::Batch(batch)) => on_batch(&batch),
                Ok(AdapterEvent::Done(Ok(result))) => return Ok(result),
                Ok(AdapterEvent::Done(Err(error))) => return Err(error),
                Err(RecvTimeoutError::Timeout) => {
                    return Err(AdapterError::timeout(
                        format!("analyzer 方法 {method} 超时"),
                        Some(format!("timeout={timeout:?}")),
                    ));
                }
                Err(RecvTimeoutError::Disconnected) => {
                    return Err(AdapterError::crash("analyzer 已关闭", None));
                }
            }
        }
    }

    fn write_frame(&self, frame: &Value) -> Result<(), AdapterError> {
        let bytes = encode_frame(frame)
            .map_err(|error| AdapterError::protocol(error.message, error.detail))?;
        let mut guard = lock(&self.stdin);
        let Some(stdin) = guard.as_mut() else {
            return Err(AdapterError::crash("analyzer stdin 不可用", None));
        };
        stdin
            .write_all(&bytes)
            .and_then(|()| stdin.flush())
            .map_err(|error| {
                AdapterError::crash(
                    format!("写入 analyzer 失败：{error}"),
                    Some(error.to_string()),
                )
            })
    }
}

impl Drop for AdapterClient {
    fn drop(&mut self) {
        self.close(Duration::from_millis(150));
    }
}

fn read_stdout(shared: Arc<Shared>, stdout: std::process::ChildStdout) {
    let mut frames = FrameReader::new(BufReader::new(stdout));
    let mut noise_lines = 0usize;
    loop {
        let next = frames.next_frame(|line| {
            noise_lines += 1;
            // A user `conftest.py` printing to fd 1 can repeat forever; log the
            // first few and keep the stream moving.
            if noise_lines <= 20 {
                crate::log::log(
                    "WARN",
                    "adapter",
                    &format!("stdout 混入非协议行（已跳过）：{}", line_preview(line, 200)),
                );
            }
        });
        match next {
            Ok(Some(frame)) => shared.dispatch(frame),
            Ok(None) => break,
            Err(error) => {
                if !shared.closed.load(Ordering::SeqCst) {
                    shared.fail_all(AdapterError::protocol(error.message, error.detail));
                }
                return;
            }
        }
    }
    if !shared.closed.load(Ordering::SeqCst) {
        shared.fail_all(AdapterError::crash(
            "analyzer 提前退出",
            Some(shared.exit_detail()),
        ));
    }
}

fn read_stderr(shared: Arc<Shared>, stderr: std::process::ChildStderr) {
    let reader = BufReader::new(stderr);
    for line in reader.lines() {
        match line {
            Ok(line) => {
                shared.push_stderr(&line);
                crate::log::log("INFO", "adapter", &line);
            }
            Err(_) => return,
        }
    }
}

/// Per-method default timeouts (design doc §6.3).
pub fn default_timeout(method: &str) -> Duration {
    match method {
        "hello" => HELLO_TIMEOUT,
        "analyze" => Duration::from_secs(120),
        "rows" => Duration::from_secs(30),
        "validate" => Duration::from_secs(10),
        "doctor" => Duration::from_secs(30),
        "shutdown" => Duration::from_secs(5),
        _ => DEFAULT_TIMEOUT,
    }
}

/// Kill the whole process tree, not only the direct child.
fn terminate_tree(pid: u32) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        let _ = Command::new("taskkill")
            .args(["/PID", &pid.to_string(), "/T", "/F"])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(CREATE_NO_WINDOW)
            .status();
    }
    #[cfg(unix)]
    {
        // The adapter was spawned in its own process group, so a negative pid
        // reaches its descendants too.
        let _ = Command::new("kill")
            .args(["-KILL", &format!("-{pid}")])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }
    #[cfg(not(any(windows, unix)))]
    {
        let _ = pid;
    }
}

// -- hello parsing --------------------------------------------------------

fn parse_hello(value: &Value) -> Result<HelloInfo, AdapterError> {
    let protocol = value
        .get("protocol")
        .and_then(Value::as_object)
        .ok_or_else(|| AdapterError::protocol("hello.protocol 必须是对象", None))?;
    let major = protocol
        .get("major")
        .and_then(Value::as_u64)
        .ok_or_else(|| AdapterError::protocol("hello.protocol.major 必须是非负整数", None))?;
    let minor = protocol
        .get("minor")
        .and_then(Value::as_u64)
        .ok_or_else(|| AdapterError::protocol("hello.protocol.minor 必须是非负整数", None))?;
    if major != u64::from(SUPPORTED_MAJOR) {
        return Err(AdapterError::protocol(
            format!("适配器协议主版本不受支持（需要 {SUPPORTED_MAJOR}.x）"),
            Some(format!("适配器声明 {major}.{minor}")),
        ));
    }

    let engine = value
        .get("engine")
        .and_then(Value::as_object)
        .ok_or_else(|| AdapterError::protocol("hello.engine 必须是对象", None))?;
    let engine_id = engine
        .get("id")
        .and_then(Value::as_str)
        .filter(|id| !id.is_empty())
        .ok_or_else(|| AdapterError::protocol("hello.engine.id 必须是非空字符串", None))?
        .to_string();
    let engine_version = match engine.get("version") {
        None | Some(Value::Null) => String::new(),
        Some(Value::String(version)) => version.clone(),
        Some(_) => {
            return Err(AdapterError::protocol(
                "hello.engine.version 必须是字符串",
                None,
            ))
        }
    };

    let capabilities = string_array(value.get("capabilities"), "hello.capabilities")?;
    let adapter_features = string_array(value.get("features"), "hello.features")?;
    let features = HOST_FEATURES
        .iter()
        .filter(|feature| adapter_features.iter().any(|item| item == *feature))
        .map(|feature| (*feature).to_string())
        .collect();

    let limits = match value.get("limits") {
        None | Some(Value::Null) => Value::Object(Map::new()),
        Some(Value::Object(map)) => Value::Object(map.clone()),
        Some(_) => {
            return Err(AdapterError::protocol("hello.limits 必须是对象", None));
        }
    };

    Ok(HelloInfo {
        engine_id,
        engine_version,
        capabilities,
        protocol: ProtocolVersion {
            major: major as u32,
            minor: (minor as u32).min(LATEST_MINOR),
        },
        features,
        limits,
    })
}

fn string_array(value: Option<&Value>, field: &str) -> Result<Vec<String>, AdapterError> {
    match value {
        None | Some(Value::Null) => Ok(Vec::new()),
        Some(Value::Array(items)) => items
            .iter()
            .map(|item| {
                item.as_str().map(str::to_string).ok_or_else(|| {
                    AdapterError::protocol(format!("{field} 必须是字符串数组"), None)
                })
            })
            .collect(),
        Some(_) => Err(AdapterError::protocol(
            format!("{field} 必须是字符串数组"),
            None,
        )),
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
        let status = Command::new("python")
            .arg("--version")
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
        matches!(status, Ok(status) if status.success()).then(|| "python".to_string())
    }

    fn fake_adapter(scenario: &str) -> Option<AdapterLaunch> {
        let python = python_binary()?;
        let script =
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../sidecar/conformance/fake_adapter.py");
        if !script.is_file() {
            return None;
        }
        Some(
            AdapterLaunch::new(python)
                .arg(script.to_string_lossy().to_string())
                .arg("--scenario")
                .arg(scenario),
        )
    }

    fn analyze_params(stream: bool) -> Value {
        json!({
            "analysisId": "an-test",
            "stream": stream,
            "mode": "all",
            "files": [],
            "hashes": {},
            "roots": [],
            "options": {},
        })
    }

    fn start(scenario: &str) -> Option<AdapterClient> {
        let launch = fake_adapter(scenario)?;
        match AdapterClient::start(&launch) {
            Ok(client) => Some(client),
            Err(error) => panic!("adapter failed to start: {error:?}"),
        }
    }

    #[test]
    fn hello_negotiates_protocol_and_features() {
        let Some(client) = start("normal") else {
            eprintln!("skip: python/fake_adapter unavailable");
            return;
        };
        let hello = client.hello_info().expect("hello info is recorded");
        assert_eq!(hello.engine_id, "fake-conformance");
        assert_eq!(hello.engine_version, "1.0.0");
        assert_eq!(hello.protocol, ProtocolVersion { major: 2, minor: 1 });
        assert_eq!(hello.features, vec!["stream-analyze".to_string()]);
        assert!(hello.capabilities.iter().any(|item| item == "analyze"));
        assert_eq!(hello.limits["maxAnalyzeMs"], 10_000);
    }

    #[test]
    fn analyze_all_returns_units() {
        let Some(client) = start("normal") else {
            eprintln!("skip: python/fake_adapter unavailable");
            return;
        };
        let result = client
            .call("analyze", analyze_params(false))
            .expect("analyze succeeds");
        assert_eq!(result["units"].as_array().map(Vec::len), Some(3));
        assert_eq!(result["stale"].as_array().map(Vec::len), Some(0));
    }

    #[test]
    fn files_mode_reports_stale_paths() {
        let Some(client) = start("normal") else {
            eprintln!("skip: python/fake_adapter unavailable");
            return;
        };
        let result = client
            .call(
                "analyze",
                json!({
                    "analysisId": "an-files",
                    "stream": false,
                    "mode": "files",
                    "files": ["pkg/user_test.go", "pkg/missing_test.go"],
                    "hashes": {},
                    "roots": [],
                    "options": {},
                }),
            )
            .expect("analyze succeeds");
        assert_eq!(result["units"].as_array().map(Vec::len), Some(1));
        assert_eq!(result["stale"], json!(["pkg/missing_test.go"]));
    }

    #[test]
    fn streaming_analyze_delivers_batches_then_final_result() {
        let Some(client) = start("normal") else {
            eprintln!("skip: python/fake_adapter unavailable");
            return;
        };
        let mut seen = Vec::new();
        let result = client
            .analyze_streaming(analyze_params(true), Duration::from_secs(10), |batch| {
                seen.push(batch.clone())
            })
            .expect("streaming analyze succeeds");
        assert_eq!(seen.len(), 3, "one batch per unit");
        assert_eq!(seen[0]["analysisId"], "an-test");
        assert_eq!(seen[0]["seq"], 1);
        assert_eq!(result["done"], true);
        assert_eq!(result["count"], 3);
    }

    #[test]
    fn unknown_method_is_a_protocol_error() {
        let Some(client) = start("normal") else {
            eprintln!("skip: python/fake_adapter unavailable");
            return;
        };
        let error = client
            .call("nope", json!({}))
            .expect_err("unknown method fails");
        assert_eq!(error.code, "E_ENGINE_PROTOCOL");
        assert!(error.message.contains("Method not found"), "{error:?}");
    }

    #[test]
    fn rows_round_trip_returns_parameters() {
        let Some(client) = start("normal") else {
            eprintln!("skip: python/fake_adapter unavailable");
            return;
        };
        let result = client
            .call(
                "rows",
                json!({"groups": [{"id": "testdata/users.csv#create", "offset": 0, "limit": 2}]}),
            )
            .expect("rows succeed");
        let group = &result["groups"]["testdata/users.csv#create"];
        assert_eq!(group["rows"].as_array().map(Vec::len), Some(2));
        assert_eq!(group["total"], 3);
    }

    #[test]
    fn validate_returns_diagnostics() {
        let Some(client) = start("normal") else {
            eprintln!("skip: python/fake_adapter unavailable");
            return;
        };
        let result = client
            .call(
                "validate",
                json!({"files": [{"uri": "a.py", "text": "SYNTAX_ERROR"}], "level": "syntax"}),
            )
            .expect("validate succeeds");
        assert_eq!(result["diagnostics"][0]["code"], "FAKE_SYNTAX");
    }

    #[test]
    fn run_start_routes_log_and_finished_notifications() {
        let Some(client) = start("normal") else {
            eprintln!("skip: python/fake_adapter unavailable");
            return;
        };
        let events: Arc<Mutex<Vec<(String, Value)>>> = Arc::new(Mutex::new(Vec::new()));
        let sink_events = Arc::clone(&events);
        client.set_notification_sink(Some(Arc::new(move |method, params| {
            sink_events
                .lock()
                .unwrap()
                .push((method.to_string(), params.clone()));
        })));

        let result = client
            .call(
                "run.start",
                json!({"runId": "run-1", "targets": [], "filters": {}, "env": null, "timeoutSec": 5}),
            )
            .expect("run starts");
        assert_eq!(result["runId"], "run-1");

        // Notifications follow the response; give the reader a moment.
        let deadline = Instant::now() + Duration::from_secs(2);
        while events.lock().unwrap().len() < 2 && Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(20));
        }

        let events = events.lock().unwrap();
        assert!(
            events.iter().any(|(method, _)| method == "run.log"),
            "{events:?}"
        );
        let (_, finished) = events
            .iter()
            .find(|(method, _)| method == "run.finished")
            .expect("run.finished is routed");
        assert_eq!(finished["state"], "passed");
        assert_eq!(finished["counts"]["total"], 1);
    }

    #[test]
    fn a_bad_major_is_rejected_at_start() {
        let Some(launch) = fake_adapter("bad-major") else {
            eprintln!("skip: python/fake_adapter unavailable");
            return;
        };
        let error = match AdapterClient::start(&launch) {
            Err(error) => error,
            Ok(_) => panic!("bad major must be rejected"),
        };
        assert_eq!(error.code, "E_ENGINE_PROTOCOL");
        assert!(error.message.contains("主版本"), "{error:?}");
    }

    #[test]
    fn a_crash_fails_pending_requests() {
        let Some(client) = start("crash") else {
            eprintln!("skip: python/fake_adapter unavailable");
            return;
        };
        let error = client
            .call("analyze", analyze_params(false))
            .expect_err("crash is reported");
        assert_eq!(error.code, "E_ENGINE_CRASH");
        // The reader reports EOF as soon as the stdout pipe closes; the OS may
        // take a few more milliseconds to make the exit visible to `wait`.
        let deadline = Instant::now() + Duration::from_secs(2);
        while client.is_alive() && Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(20));
        }
        assert!(!client.is_alive(), "crashed process must be reported dead");
    }

    #[test]
    fn a_malformed_frame_is_a_protocol_error() {
        let Some(client) = start("non-json") else {
            eprintln!("skip: python/fake_adapter unavailable");
            return;
        };
        let error = client
            .call("analyze", analyze_params(false))
            .expect_err("broken frame is reported");
        assert_eq!(error.code, "E_ENGINE_PROTOCOL");
    }

    #[test]
    fn noise_on_stdout_does_not_break_the_stream() {
        let Some(client) = start("noise") else {
            eprintln!("skip: python/fake_adapter unavailable");
            return;
        };
        let result = client
            .call("analyze", analyze_params(false))
            .expect("noise is skipped");
        assert_eq!(result["units"].as_array().map(Vec::len), Some(3));
    }

    #[test]
    fn a_slow_adapter_times_out() {
        let Some(client) = start("slow") else {
            eprintln!("skip: python/fake_adapter unavailable");
            return;
        };
        let error = client
            .request("analyze", analyze_params(false), Duration::from_millis(300))
            .expect_err("slow adapter times out");
        assert_eq!(error.code, "E_ENGINE_TIMEOUT");
        client.close(Duration::from_millis(100));
        assert!(!client.is_alive(), "close must terminate the adapter");
    }

    #[test]
    fn launch_from_env_parses_a_command_line() {
        // The env is process-global; use a unique variable value and restore it.
        let previous = std::env::var("AUTOTEST_ADAPTER_CMD").ok();
        std::env::set_var("AUTOTEST_ADAPTER_CMD", "python \"my adapter.py\" --flag");
        let launch = AdapterLaunch::from_env().expect("env resolves");
        assert_eq!(launch.program, "python");
        assert_eq!(launch.args, vec!["my adapter.py", "--flag"]);
        match previous {
            Some(value) => std::env::set_var("AUTOTEST_ADAPTER_CMD", value),
            None => std::env::remove_var("AUTOTEST_ADAPTER_CMD"),
        }
    }

    #[test]
    fn close_is_idempotent() {
        let Some(client) = start("normal") else {
            eprintln!("skip: python/fake_adapter unavailable");
            return;
        };
        client.close(Duration::from_millis(200));
        client.close(Duration::from_millis(200));
        assert!(!client.is_alive());
    }
}
