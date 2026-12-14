//! Tauri-side manager for the `autotest-core` Python sidecar.
//!
//! The Python process speaks JSON-RPC 2.0 over NDJSON stdio. This module owns
//! the child process, matches responses to requests by id, turns stdout
//! `event` notifications into Tauri events, and keeps stderr as logs.
//!
//! Lazy start: no Python process is spawned until the first `rpc` call. A
//! missing Python or missing sidecar therefore never blocks application
//! startup; the first call returns `E_NO_PROVIDER` with the attempted command.

use std::collections::HashMap;
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::time::{Duration, Instant};

use serde::Serialize;
use serde_json::{json, Value};
use tauri::{AppHandle, Emitter, Manager};

/// Windows: do not flash a console window for the sidecar.
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

const DEFAULT_TIMEOUT_MS: u64 = 30_000;
const SHUTDOWN_GRACE_MS: u64 = 1_500;
/// One protocol frame should be far smaller than this; a runaway response must
/// not be read into memory without a bound.
const MAX_STDOUT_LINE_BYTES: usize = 32 * 1024 * 1024;

/// Structured error returned to the WebView. `code` follows the sidecar's
/// frontend-facing error vocabulary (`E_NO_PROVIDER`, `E_TIMEOUT`, ...).
#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RpcError {
    pub code: String,
    pub message: String,
    pub data: Option<Value>,
}

impl RpcError {
    fn new(code: &str, message: impl Into<String>, data: Option<Value>) -> Self {
        Self {
            code: code.into(),
            message: message.into(),
            data,
        }
    }

    fn closed(detail: impl Into<String>) -> Self {
        Self::new(
            "E_NO_PROVIDER",
            "sidecar 未运行或已退出",
            Some(json!({ "detail": detail.into() })),
        )
    }

    /// Convert a host error into the WebView's failure shape; the host keeps the
    /// same `{code, message, data}` vocabulary as the sidecar.
    pub(crate) fn from_host(error: autotest_host_core::HostError) -> Self {
        Self {
            code: error.code,
            message: error.message,
            data: error.data,
        }
    }
}

/// Shared state managed by Tauri. Cloning is cheap (all fields are Arc).
#[derive(Clone, Default)]
pub struct SidecarState {
    inner: Arc<Mutex<Option<Client>>>,
    next_id: Arc<AtomicU64>,
}

impl SidecarState {
    /// Call one sidecar method. Starts the child lazily when needed.
    fn call(
        &self,
        app: &AppHandle,
        method: &str,
        params: Value,
        timeout: Duration,
    ) -> Result<Value, RpcError> {
        let mut guard = self
            .inner
            .lock()
            .map_err(|_| RpcError::new("E_UNKNOWN", "sidecar 状态锁已中毒", None))?;

        let alive = guard
            .as_ref()
            .map(|client| client.alive.load(Ordering::SeqCst))
            .unwrap_or(false);
        if !alive {
            // Drop the dead client before spawning a fresh one; Drop kills the
            // old child so repeated failures cannot accumulate processes.
            *guard = None;
            *guard = Some(spawn(app)?);
        }

        let client = guard
            .as_mut()
            .ok_or_else(|| RpcError::closed("spawn returned no client"))?;
        let id = self.next_id.fetch_add(1, Ordering::SeqCst);
        let (tx, rx) = mpsc::channel();
        client
            .pending
            .lock()
            .map_err(|_| RpcError::new("E_UNKNOWN", "pending 锁已中毒", None))?
            .insert(id, tx);

        let line = json!({
            "jsonrpc": "2.0",
            "id": id,
            "method": method,
            "params": params,
        })
        .to_string();
        let write_result = client
            .stdin
            .write_all(format!("{line}\n").as_bytes())
            .and_then(|()| client.stdin.flush());

        // Do not hold the state lock while waiting: status/shutdown calls must
        // remain responsive while a long snapshot scan is in flight.
        drop(guard);

        if let Err(error) = write_result {
            // The reader thread will fail pending requests when the pipe
            // closes; also remove this one immediately.
            if let Some(client) = self.inner.lock().ok().and_then(|mut guard| guard.take()) {
                drop(client);
            }
            return Err(RpcError::closed(format!(
                "写入 sidecar stdin 失败：{error}"
            )));
        }

        match rx.recv_timeout(timeout) {
            Ok(message) => {
                if let Some(error) = message.get("error") {
                    let code = error
                        .pointer("/data/code")
                        .and_then(Value::as_str)
                        .unwrap_or("E_UNKNOWN");
                    let human = error
                        .pointer("/data/message")
                        .and_then(Value::as_str)
                        .or_else(|| error.get("message").and_then(Value::as_str))
                        .unwrap_or("sidecar 返回错误");
                    return Err(RpcError::new(code, human, error.get("data").cloned()));
                }
                Ok(message.get("result").cloned().unwrap_or(Value::Null))
            }
            Err(mpsc::RecvTimeoutError::Timeout) => {
                self.forget_pending(id);
                Err(RpcError::new(
                    "E_TIMEOUT",
                    format!("sidecar 调用超时（> {}ms）", timeout.as_millis()),
                    Some(json!({ "method": method })),
                ))
            }
            Err(mpsc::RecvTimeoutError::Disconnected) => Err(RpcError::closed("stdout 已关闭")),
        }
    }

    fn forget_pending(&self, id: u64) {
        if let Ok(guard) = self.inner.lock() {
            if let Some(client) = guard.as_ref() {
                if let Ok(mut pending) = client.pending.lock() {
                    pending.remove(&id);
                }
            }
        }
    }

    pub(crate) fn status(&self) -> Value {
        let guard = match self.inner.lock() {
            Ok(guard) => guard,
            Err(_) => return json!({ "status": "down", "reason": "lock poisoned" }),
        };
        match guard.as_ref() {
            Some(client) if client.alive.load(Ordering::SeqCst) => json!({
                "status": "ready",
                "pid": client.child.id(),
            }),
            Some(_) => json!({ "status": "down", "reason": "process exited" }),
            None => json!({ "status": "idle" }),
        }
    }

    /// Send `shutdown` (best effort), then kill the child. Called on app exit.
    pub fn shutdown(&self) {
        self.close_client();
    }

    /// Stop the current process (if any) and leave the state idle. The next
    /// `rpc` call starts a fresh child; `sidecar_restart` uses this so a stuck
    /// or stale engine can be recovered from Settings.
    pub fn restart(&self) -> Value {
        self.close_client();
        self.status()
    }

    fn close_client(&self) {
        let client = match self.inner.lock() {
            Ok(mut guard) => guard.take(),
            Err(_) => None,
        };
        if let Some(mut client) = client {
            // Notification, not a request: no id means it can never steal the
            // response of an in-flight call with id 0.
            let line = json!({
                "jsonrpc": "2.0",
                "method": "shutdown",
            })
            .to_string();
            let _ = client.stdin.write_all(format!("{line}\n").as_bytes());
            let _ = client.stdin.flush();
            // Give the sidecar a real chance to run its own cleanup (stop
            // jobs, cancel the semantic worker), then kill the whole tree.
            let deadline = Instant::now() + Duration::from_millis(SHUTDOWN_GRACE_MS);
            while Instant::now() < deadline {
                match client.child.try_wait() {
                    Ok(Some(_)) => return,
                    Ok(None) => std::thread::sleep(Duration::from_millis(50)),
                    Err(_) => break,
                }
            }
            terminate_tree(&mut client.child);
        }
    }
}

/// Kill a child and the processes it spawned.
///
/// `Child::kill` on Windows only terminates the direct process, leaving
/// pytest/playwright grandchildren alive; on Unix the sidecar starts a new
/// process group so the whole group can be signalled.
fn terminate_tree(child: &mut Child) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        let _ = Command::new("taskkill")
            .args(["/PID", &child.id().to_string(), "/T", "/F"])
            .creation_flags(CREATE_NO_WINDOW)
            .status();
    }
    #[cfg(unix)]
    {
        // The child was spawned with `process_group(0)`, so its pid is also
        // the process group id and `-pid` addresses the whole tree.
        let _ = Command::new("kill")
            .args(["-TERM", &format!("-{}", child.id())])
            .status();
    }
    let _ = child.kill();
    let _ = child.wait();
}

/// Read one newline-delimited frame without allocating an unbounded line.
///
/// Returns an empty vector for an over-limit frame (the rest of that line is
/// drained), `None` at EOF, and the raw line bytes otherwise.
fn read_stdout_line<R: BufRead>(reader: &mut R, limit: usize) -> std::io::Result<Option<Vec<u8>>> {
    let mut buffer = Vec::new();
    let mut too_large = false;
    loop {
        let (take, done) = {
            let available = reader.fill_buf()?;
            if available.is_empty() {
                if buffer.is_empty() && !too_large {
                    return Ok(None);
                }
                return Ok(Some(if too_large { Vec::new() } else { buffer }));
            }
            let newline = available.iter().position(|byte| *byte == b'\n');
            let take = newline.map_or(available.len(), |index| index + 1);
            if !too_large {
                if buffer.len() + take > limit {
                    // Stop retaining bytes, but keep consuming to the newline.
                    too_large = true;
                    buffer.clear();
                } else {
                    buffer.extend_from_slice(&available[..take]);
                }
            }
            (take, newline.is_some())
        };
        reader.consume(take);
        if done {
            return Ok(Some(if too_large { Vec::new() } else { buffer }));
        }
    }
}

struct Client {
    child: Child,
    stdin: ChildStdin,
    pending: Arc<Mutex<HashMap<u64, mpsc::Sender<Value>>>>,
    alive: Arc<AtomicBool>,
}

impl Drop for Client {
    fn drop(&mut self) {
        self.alive.store(false, Ordering::SeqCst);
        terminate_tree(&mut self.child);
    }
}

#[tauri::command]
pub async fn rpc(
    app: AppHandle,
    method: String,
    params: Option<Value>,
    timeout_ms: Option<u64>,
) -> Result<Value, RpcError> {
    let params = params.unwrap_or_else(|| json!({}));
    let host = app.state::<crate::host::HostState>().inner().clone();

    // Desktop-generic methods can be served by the host before the Python
    // sidecar is even spawned. The switch is off by default (`AUTOTEST_HOST_FS`),
    // so the sidecar keeps answering until the host path is proven in the app.
    if let Some(result) = host.try_handle(&method, &params) {
        if let Err(error) = &result {
            crate::logging::log(
                "ERROR",
                "rpc",
                &format!("{method} 失败（host）：{}（{}）", error.message, error.code),
            );
        }
        return result.map_err(RpcError::from_host);
    }

    let state = app.state::<SidecarState>().inner().clone();
    let timeout = Duration::from_millis(timeout_ms.unwrap_or(DEFAULT_TIMEOUT_MS));
    let host_for_observe = host.clone();
    let params_for_host = params.clone();
    let builtin_candidates = crate::host::builtin_candidates(&app);
    tauri::async_runtime::spawn_blocking(move || {
        let result = state.call(&app, &method, params, timeout);
        match &result {
            Ok(_) => {
                // The host mirrors the sidecar's project lifecycle so the
                // `fs.*` switch always targets the same project.
                host_for_observe.observe(&method, &params_for_host, &builtin_candidates);
            }
            Err(error) => {
                // 打包后没有控制台：失败必须落盘，否则支持人员只能看到前端那一句话。
                crate::logging::log(
                    "ERROR",
                    "rpc",
                    &format!("{method} 失败：{}（{}）", error.message, error.code),
                );
            }
        }
        result
    })
    .await
    .map_err(|error| {
        RpcError::new(
            "E_UNKNOWN",
            "rpc 线程异常退出",
            Some(json!({ "detail": error.to_string() })),
        )
    })?
}

#[tauri::command]
pub async fn sidecar_status(app: AppHandle) -> Result<Value, RpcError> {
    let state = app.state::<SidecarState>().inner().clone();
    Ok(state.status())
}

#[tauri::command]
pub async fn sidecar_restart(app: AppHandle) -> Result<Value, RpcError> {
    let state = app.state::<SidecarState>().inner().clone();
    tauri::async_runtime::spawn_blocking(move || Ok(state.restart()))
        .await
        .map_err(|error| {
            RpcError::new(
                "E_UNKNOWN",
                "重启线程异常退出",
                Some(json!({ "detail": error.to_string() })),
            )
        })?
}

struct Launch {
    program: String,
    args: Vec<String>,
    cwd: PathBuf,
    envs: Vec<(String, String)>,
}

fn spawn(app: &AppHandle) -> Result<Client, RpcError> {
    let launch = resolve_launch(app)?;
    crate::logging::log(
        "INFO",
        "sidecar",
        &format!(
            "spawn {} {} (cwd={})",
            launch.program,
            launch.args.join(" "),
            launch.cwd.display()
        ),
    );
    let mut command = Command::new(&launch.program);
    command
        .args(&launch.args)
        .current_dir(&launch.cwd)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    for (key, value) in &launch.envs {
        command.env(key, value);
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(CREATE_NO_WINDOW);
    }
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        // Own process group so shutdown can signal pytest grandchildren too.
        command.process_group(0);
    }

    let mut child = command.spawn().map_err(|error| {
        crate::logging::log(
            "ERROR",
            "sidecar",
            &format!(
                "spawn 失败：{} (cwd={})：{error}",
                launch.program,
                launch.cwd.display()
            ),
        );
        RpcError::new(
            "E_NO_PROVIDER",
            "无法启动 autotest-core sidecar",
            Some(json!({
                "program": launch.program,
                "cwd": launch.cwd.display().to_string(),
                "detail": error.to_string(),
            })),
        )
    })?;

    let stdin = child
        .stdin
        .take()
        .ok_or_else(|| RpcError::new("E_NO_PROVIDER", "sidecar stdin 不可用", None))?;
    let stdout = child
        .stdout
        .take()
        .ok_or_else(|| RpcError::new("E_NO_PROVIDER", "sidecar stdout 不可用", None))?;
    let stderr = child.stderr.take();

    let pending: Arc<Mutex<HashMap<u64, mpsc::Sender<Value>>>> =
        Arc::new(Mutex::new(HashMap::new()));
    let alive = Arc::new(AtomicBool::new(true));
    let reader_pending = Arc::clone(&pending);
    let reader_alive = Arc::clone(&alive);
    let reader_app = app.clone();

    std::thread::Builder::new()
        .name("sidecar-stdout".into())
        .spawn(move || {
            let mut reader = BufReader::new(stdout);
            loop {
                let raw = match read_stdout_line(&mut reader, MAX_STDOUT_LINE_BYTES) {
                    Ok(Some(raw)) => raw,
                    Ok(None) => break,
                    Err(error) => {
                        crate::logging::log(
                            "ERROR",
                            "sidecar",
                            &format!("读取 stdout 失败：{error}"),
                        );
                        eprintln!("sidecar: 读取 stdout 失败：{error}");
                        break;
                    }
                };
                if raw.is_empty() {
                    crate::logging::log(
                        "WARN",
                        "sidecar",
                        &format!("stdout 行超过 {MAX_STDOUT_LINE_BYTES} 字节，已丢弃"),
                    );
                    eprintln!(
                        "sidecar: stdout 行超过 {} 字节，已丢弃",
                        MAX_STDOUT_LINE_BYTES
                    );
                    continue;
                }
                let text = String::from_utf8_lossy(&raw);
                let line = text.trim_end_matches(|ch| ch == '\r' || ch == '\n');
                if line.trim().is_empty() {
                    continue;
                }
                match serde_json::from_str::<Value>(line) {
                    Ok(message) => {
                        if let Some(id) = message.get("id").and_then(Value::as_u64) {
                            if let Ok(mut pending) = reader_pending.lock() {
                                if let Some(tx) = pending.remove(&id) {
                                    let _ = tx.send(message);
                                }
                            }
                        } else if message.get("method").and_then(Value::as_str) == Some("event") {
                            let params = message.get("params").cloned().unwrap_or(Value::Null);
                            let _ = reader_app.emit("rpc:event", params);
                        }
                    }
                    Err(error) => {
                        crate::logging::log(
                            "WARN",
                            "sidecar",
                            &format!("非协议 stdout 行：{error}: {line}"),
                        );
                        eprintln!("sidecar: 非协议 stdout 行：{error}: {line}");
                    }
                }
            }

            reader_alive.store(false, Ordering::SeqCst);
            if let Ok(mut pending) = reader_pending.lock() {
                for (_, tx) in pending.drain() {
                    let _ = tx.send(json!({
                        "jsonrpc": "2.0",
                        "id": null,
                        "error": {"code": -32000, "message": "SIDECAR_EXITED"}
                    }));
                }
            }
            let _ = reader_app.emit("sidecar:status", json!({"status": "down"}));
        })
        .map_err(|error| {
            RpcError::new(
                "E_NO_PROVIDER",
                "无法启动 stdout 读取线程",
                Some(json!({"detail": error.to_string()})),
            )
        })?;

    if let Some(stderr) = stderr {
        std::thread::Builder::new()
            .name("sidecar-stderr".into())
            .spawn(move || {
                // Read bytes and decode lossily: `BufRead::lines` ends the whole
                // loop on the first invalid UTF-8 byte, which would stop draining
                // stderr and eventually block the sidecar on a full pipe.
                let mut reader = BufReader::new(stderr);
                loop {
                    let mut raw = Vec::new();
                    match reader.read_until(b'\n', &mut raw) {
                        Ok(0) | Err(_) => break,
                        Ok(_) => {}
                    }
                    let line = String::from_utf8_lossy(&raw);
                    let line = line.trim_end_matches(['\r', '\n']);
                    if !line.is_empty() {
                        crate::logging::log(level_of_sidecar_line(line), "sidecar", line);
                        eprintln!("sidecar: {line}");
                    }
                }
            })
            .ok();
    }

    let _ = app.emit(
        "sidecar:status",
        json!({"status": "ready", "pid": child.id()}),
    );
    Ok(Client {
        child,
        stdin,
        pending,
        alive,
    })
}

/// sidecar 的 stderr 是「一行一个 JSON 对象」（见 `autotest_core/log.py`）。
/// 宿主日志里单独留一列级别，`grep " ERROR "` 就能捞出失败，不用解析 JSON。
fn level_of_sidecar_line(line: &str) -> &'static str {
    if line.contains("\"level\": \"ERROR\"") || line.contains("\"level\":\"ERROR\"") {
        "ERROR"
    } else if line.contains("\"level\": \"WARNING\"") || line.contains("\"level\":\"WARNING\"") {
        "WARN"
    } else if line.contains("\"level\": \"DEBUG\"") || line.contains("\"level\":\"DEBUG\"") {
        "DEBUG"
    } else {
        "INFO"
    }
}

/// 诊断包要显示的启动命令。取不到时返回 `None`（例如打包态路径已失效）。
pub(crate) fn launch_description(app: &AppHandle) -> Option<Value> {
    let launch = resolve_launch(app).ok()?;
    Some(json!({
        "program": launch.program,
        "args": launch.args,
        "cwd": launch.cwd.display().to_string(),
    }))
}

/// Resolve the command used to launch the sidecar.
///
/// Priority:
/// 1. `AUTOTEST_CORE_CMD` — full command line, for custom dev setups;
/// 2. `AUTOTEST_CORE_BIN` — packaged binary path;
/// 3. packaged binary next to the app executable;
/// 4. development: `python -m autotest_core` from `desktop/sidecar`.
fn resolve_launch(app: &AppHandle) -> Result<Launch, RpcError> {
    let sidecar_dir = sidecar_dir(app);
    let cwd = sidecar_dir
        .clone()
        .filter(|path| path.is_dir())
        .unwrap_or_else(|| std::env::current_dir().unwrap_or_else(|_| PathBuf::from(".")));
    let mut envs = vec![
        ("PYTHONUTF8".to_string(), "1".to_string()),
        ("PYTHONIOENCODING".to_string(), "utf-8".to_string()),
    ];
    // Packaged builds ship the builtin engine as a resource; point the sidecar
    // at it so it can register and trust it on start. Development keeps the
    // repository layout (the sidecar finds `engine/` by walking up).
    if std::env::var_os("AUTOTEST_BUILTIN_ENGINE").is_none() {
        if let Ok(resources) = app.path().resource_dir() {
            let packaged = resources.join("engines").join("builtin-pytest");
            if packaged.join("autotest.engine.yaml").is_file() {
                envs.push((
                    "AUTOTEST_BUILTIN_ENGINE".to_string(),
                    packaged.display().to_string(),
                ));
            }
        }
    }

    if let Ok(raw) = std::env::var("AUTOTEST_CORE_CMD") {
        let mut parts = split_command_line(&raw);
        if parts.is_empty() {
            return Err(RpcError::new(
                "E_NO_PROVIDER",
                "AUTOTEST_CORE_CMD 为空",
                None,
            ));
        }
        let program = parts.remove(0);
        return Ok(Launch {
            program,
            args: parts,
            cwd,
            envs,
        });
    }

    if let Ok(raw) = std::env::var("AUTOTEST_CORE_BIN") {
        return Ok(Launch {
            program: raw,
            args: Vec::new(),
            cwd,
            envs,
        });
    }

    if let Some(binary) = packaged_binary(app) {
        return Ok(Launch {
            program: binary.display().to_string(),
            args: Vec::new(),
            cwd,
            envs,
        });
    }

    let Some(sidecar_dir) = sidecar_dir else {
        return Err(RpcError::new(
            "E_NO_PROVIDER",
            "找不到 desktop/sidecar 目录，也没有打包好的 sidecar",
            Some(
                json!({"hint": "开发态从仓库运行 Tauri；打包态把 autotest-core-<triple> 放进 src-tauri/binaries"}),
            ),
        ));
    };
    let python = python_bin(&sidecar_dir);
    let mut python_path = sidecar_dir.display().to_string();
    if let Ok(existing) = std::env::var("PYTHONPATH") {
        if !existing.is_empty() {
            python_path = format!("{python_path}{}{existing}", path_separator());
        }
    }
    envs.push(("PYTHONPATH".to_string(), python_path));

    Ok(Launch {
        program: python,
        args: vec!["-m".into(), "autotest_core".into()],
        cwd: sidecar_dir,
        envs,
    })
}

fn sidecar_dir(app: &AppHandle) -> Option<PathBuf> {
    if let Ok(raw) = std::env::var("AUTOTEST_SIDECAR_DIR") {
        let path = PathBuf::from(raw);
        if path.is_dir() {
            return Some(path);
        }
    }

    #[cfg(debug_assertions)]
    {
        let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
        if let Some(desktop) = manifest.parent() {
            let path = desktop.join("sidecar");
            if path.is_dir() {
                return Some(path);
            }
        }
    }

    app.path()
        .resource_dir()
        .ok()
        .map(|resources| resources.join("sidecar"))
        .filter(|path| path.is_dir())
}

fn packaged_binary(app: &AppHandle) -> Option<PathBuf> {
    let name = if cfg!(windows) {
        "autotest-core.exe"
    } else {
        "autotest-core"
    };
    let mut candidates = Vec::new();
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            candidates.push(dir.join(name));
            candidates.push(dir.join("binaries").join(name));
        }
    }
    if let Ok(resources) = app.path().resource_dir() {
        candidates.push(resources.join(name));
        candidates.push(resources.join("binaries").join(name));
    }
    candidates.into_iter().find(|path| path.is_file())
}

fn python_bin(sidecar_dir: &Path) -> String {
    if let Ok(raw) = std::env::var("AUTOTEST_PYTHON") {
        if !raw.is_empty() {
            return raw;
        }
    }
    if let Some(repo) = sidecar_dir.parent().and_then(Path::parent) {
        let venv = if cfg!(windows) {
            repo.join("engine/.venv/Scripts/python.exe")
        } else {
            repo.join("engine/.venv/bin/python")
        };
        if venv.is_file() {
            return venv.display().to_string();
        }
    }
    if cfg!(windows) {
        "python".to_string()
    } else {
        "python3".to_string()
    }
}

fn path_separator() -> &'static str {
    if cfg!(windows) {
        ";"
    } else {
        ":"
    }
}

/// Minimal shell-like splitter: whitespace separates, single/double quotes
/// group, backslash escapes inside double quotes. Used only for
/// `AUTOTEST_CORE_CMD`; no shell is involved.
pub(crate) fn split_command_line(raw: &str) -> Vec<String> {
    let mut args = Vec::new();
    let mut current = String::new();
    let mut quote: Option<char> = None;
    let mut escaped = false;

    for ch in raw.chars() {
        if escaped {
            if ch == '"' || ch == '\\' {
                current.push(ch);
            } else {
                // Windows paths use backslashes that are not escapes.
                current.push('\\');
                current.push(ch);
            }
            escaped = false;
            continue;
        }
        match ch {
            '\\' if quote == Some('"') => escaped = true,
            '"' | '\'' => {
                if quote == Some(ch) {
                    quote = None;
                } else if quote.is_none() {
                    quote = Some(ch);
                } else {
                    current.push(ch);
                }
            }
            c if c.is_whitespace() && quote.is_none() => {
                if !current.is_empty() {
                    args.push(std::mem::take(&mut current));
                }
            }
            c => current.push(c),
        }
    }
    if !current.is_empty() {
        args.push(current);
    }
    args
}

#[cfg(test)]
mod tests {
    use std::io::Cursor;

    use super::*;

    #[test]
    fn stdout_reader_rejects_and_drains_an_overlong_line() {
        let mut input = Cursor::new(b"01234567890\nrest".to_vec());
        assert_eq!(
            read_stdout_line(&mut input, 5).expect("read"),
            Some(Vec::new())
        );
        assert_eq!(
            read_stdout_line(&mut input, 100).expect("read"),
            Some(b"rest".to_vec())
        );
    }

    #[test]
    fn stdout_reader_keeps_lines_within_the_limit() {
        let mut input = Cursor::new(b"abc\n".to_vec());
        assert_eq!(
            read_stdout_line(&mut input, 10).expect("read"),
            Some(b"abc\n".to_vec())
        );
        assert_eq!(read_stdout_line(&mut input, 10).expect("eof"), None);
    }

    #[test]
    fn split_command_line_handles_quotes() {
        assert_eq!(
            split_command_line(r#"python -m autotest_core --state-file "C:\a b\state.json""#),
            vec![
                "python",
                "-m",
                "autotest_core",
                "--state-file",
                r"C:\a b\state.json"
            ]
        );
    }

    #[test]
    fn split_command_line_handles_single_quotes() {
        assert_eq!(
            split_command_line("python -c 'print(1)'"),
            vec!["python", "-c", "print(1)"]
        );
    }

    #[test]
    fn split_command_line_empty() {
        assert!(split_command_line("   ").is_empty());
    }

    #[test]
    fn rpc_error_serializes_camel_case() {
        let error = RpcError::new("E_TIMEOUT", "timed out", Some(json!({"method": "ping"})));
        let value = serde_json::to_value(error).expect("serialize");
        assert_eq!(value["code"], "E_TIMEOUT");
        assert_eq!(value["message"], "timed out");
        assert_eq!(value["data"]["method"], "ping");
    }

    #[test]
    fn restart_without_a_process_is_idle() {
        let state = SidecarState::default();
        let status = state.restart();
        assert_eq!(status["status"], "idle");
    }
}
