//! 只读快照的重新加载。
//!
//! 页面上的用例与测试数据都是「编译期快照」：`desktop/src/features/*/data/*.ts`
//! 由 `engine/scripts/export_*.py` 生成后打进 bundle。改完 `engine/` 下的用例或
//! YAML，只能重新生成再整页刷新，筛选与选中全部丢失。这个命令提供另一条路：
//! 扫描一次 `engine/`，把结果通过 IPC 直接交给页面，**不写源码树**——写 TS 会触发
//! Vite 整页重载，正好与「不丢状态地重新加载」相反。
//!
//! 为什么由 Python 扫描而不是 Rust：用例的 allure 标签、`skipif` 条件、
//! `parametrize` 实例、`yaml_data` 绑定与定义行号只能在 pytest 收集期拿到，
//! Rust 侧无法复现。这里只做进程编排、超时、校验与缓存。

use std::fs::File;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use serde::Serialize;
use serde_json::Value;
use tauri::{AppHandle, Manager};

/// 单次扫描上限。收集 539 条用例 + 43 个文件源码实测约 5s，留一倍余量。
const RELOAD_TIMEOUT: Duration = Duration::from_secs(8);

/// 超时检查的轮询间隔；只影响发现超时的粒度。
const POLL_INTERVAL: Duration = Duration::from_millis(50);

const SCRIPT_REL: &str = "scripts/export_snapshot.py";

/// 命令错误。字段与前端 `ReloadFailure` 一一对应。
#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ReloadError {
    pub code: String,
    pub stage: String,
    pub message: String,
    pub detail: Option<String>,
}

impl ReloadError {
    fn new(code: &str, stage: &str, message: impl Into<String>, detail: Option<String>) -> Self {
        Self {
            code: code.into(),
            stage: stage.into(),
            message: message.into(),
            detail,
        }
    }
}

/// 进程内缓存：`since` 命中时直接返回，不启 Python 进程，也不重传 ~800KB。
#[derive(Default)]
pub struct SnapshotState {
    cache: Mutex<Option<Cached>>,
}

struct Cached {
    version: String,
    payload: Value,
}

#[tauri::command]
pub async fn reload_snapshot(
    app: AppHandle,
    since: Option<String>,
    scope: Option<String>,
) -> Result<Value, ReloadError> {
    // 扫描是阻塞 IO（起子进程 + 等结果），不能占住 async 运行时线程。
    let handle = app.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let root = engine_root(&handle)?;
        let state = handle.state::<SnapshotState>();
        run_reload(&root, &state, since, scope)
    })
    .await
    .map_err(|error| {
        ReloadError::new("E_IO", "queue", "刷新线程异常退出", Some(error.to_string()))
    })?
}

/// 与 `AppHandle` 解耦：root 由调用方解析，这样缓存、参数校验、缺脚本这些
/// 分支都能在单测里直接跑，不必先造出一个 Tauri App。
fn run_reload(
    root: &Path,
    state: &SnapshotState,
    since: Option<String>,
    scope: Option<String>,
) -> Result<Value, ReloadError> {
    // 串行化：刷新中再次调用直接拒绝。排队会在 8s 后白跑一次全量扫描，没有意义。
    let mut guard = state.cache.try_lock().map_err(|_| {
        ReloadError::new("E_BUSY", "queue", "已有刷新在进行中", None)
    })?;

    // 目前只支持整包刷新：部分刷新会破坏用例与数据的绑定一致性，缓存也不区分
    // scope。这里显式拒绝，而不是静默忽略参数——将来真要支持，缓存键要一起改。
    if let Some(scope) = scope.as_deref() {
        if scope != "all" {
            return Err(ReloadError::new(
                "E_SCHEMA",
                "resolve",
                "暂不支持部分刷新",
                Some(format!("scope={scope}，只接受 all")),
            ));
        }
    }

    if let (Some(cached), Some(since)) = (guard.as_ref(), since.as_deref()) {
        if cached.version == since {
            let mut payload = cached.payload.clone();
            payload["unchanged"] = Value::Bool(true);
            return Ok(payload);
        }
    }

    let script = root.join(SCRIPT_REL);
    if !script.is_file() {
        return Err(ReloadError::new(
            "E_NO_PROVIDER",
            "resolve",
            "当前构建没有快照导出脚本，无法重新加载",
            Some(script.display().to_string()),
        ));
    }
    let python = python_bin(root);

    let out = temp_output(root)?;
    let _cleanup = TempFileGuard(out.clone());

    run_export(
        &python,
        &script,
        root,
        &out,
        scope.as_deref().unwrap_or("all"),
    )?;

    let raw = std::fs::read_to_string(&out).map_err(|error| {
        ReloadError::new("E_IO", "parse", "读取导出结果失败", Some(error.to_string()))
    })?;
    let mut payload: Value = serde_json::from_str(&raw).map_err(|error| {
        ReloadError::new(
            "E_PARSE",
            "parse",
            "导出结果不是合法 JSON",
            Some(error.to_string()),
        )
    })?;

    // Python 侧失败时把结构化错误写进同一个文件；优先透传，保留真实阶段。
    if let Some(error) = payload.get("error") {
        return Err(ReloadError::new(
            error.get("code").and_then(Value::as_str).unwrap_or("E_IO"),
            error.get("stage").and_then(Value::as_str).unwrap_or("collect"),
            error
                .get("message")
                .and_then(Value::as_str)
                .unwrap_or("导出失败"),
            error.get("detail").and_then(Value::as_str).map(str::to_owned),
        ));
    }

    validate(&payload)?;

    let version = payload
        .get("version")
        .and_then(Value::as_str)
        .ok_or_else(|| ReloadError::new("E_SCHEMA", "validate", "缺少 version", None))?
        .to_owned();
    let unchanged = since.as_deref() == Some(version.as_str());
    payload["unchanged"] = Value::Bool(unchanged);

    *guard = Some(Cached {
        version,
        payload: payload.clone(),
    });
    Ok(payload)
}

/// 临时文件清理：无论成功、失败还是提前返回，都不留垃圾在系统临时目录。
struct TempFileGuard(PathBuf);

impl Drop for TempFileGuard {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.0);
        let _ = std::fs::remove_file(self.0.with_extension("log"));
    }
}

/// 导出结果的落盘位置。
///
/// 优先 `engine/.tmp`：它已被 `.gitignore` 忽略，pytest 的 junit 也写在这里，
/// 且与仓库同卷、必然可写。系统临时目录在受限环境（只读 TEMP、容器内）里可能
/// 建不了文件，那时才退回去。
fn temp_output(root: &Path) -> Result<PathBuf, ReloadError> {
    let name = format!(
        "snapshot-{}-{}.json",
        std::process::id(),
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|duration| duration.as_millis())
            .unwrap_or(0)
    );

    let dir = root.join(".tmp");
    match std::fs::create_dir_all(&dir) {
        Ok(()) => Ok(dir.join(name)),
        Err(_) => Ok(std::env::temp_dir().join(name)),
    }
}

fn run_export(
    python: &Path,
    script: &Path,
    root: &Path,
    out: &Path,
    scope: &str,
) -> Result<(), ReloadError> {
    // stdout/stderr 落文件而不是管道：管道写满会让子进程阻塞，而我们只在结束后才读。
    let log_path = out.with_extension("log");
    let log = File::create(&log_path).map_err(|error| {
        ReloadError::new("E_IO", "spawn", "无法创建导出日志", Some(error.to_string()))
    })?;
    let log_err = log.try_clone().map_err(|error| {
        ReloadError::new("E_IO", "spawn", "无法复制导出日志句柄", Some(error.to_string()))
    })?;

    let mut command = Command::new(python);
    command
        .arg(script)
        .arg("--json-out")
        .arg(out)
        .arg("--scope")
        .arg(scope)
        .current_dir(root)
        .stdin(Stdio::null())
        .stdout(Stdio::from(log))
        .stderr(Stdio::from(log_err));

    // 打包态不能弹黑框。
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }

    let mut child = command.spawn().map_err(|error| {
        ReloadError::new(
            "E_IO",
            "spawn",
            "无法启动 Python（检查 engine/.venv 或 AUTOTEST_PYTHON）",
            Some(format!("{}: {error}", python.display())),
        )
    })?;

    let deadline = Instant::now() + RELOAD_TIMEOUT;
    let status = loop {
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) => {
                if Instant::now() >= deadline {
                    kill_tree(&mut child);
                    let tail = read_tail(&log_path, 2000);
                    return Err(ReloadError::new(
                        "E_TIMEOUT",
                        "collect",
                        "扫描超时（> 8s）",
                        Some(if tail.is_empty() {
                            "可缩小 engine/tests 收集范围，或检查是否有用例在收集期阻塞"
                                .to_owned()
                        } else {
                            tail
                        }),
                    ));
                }
                std::thread::sleep(POLL_INTERVAL);
            }
            Err(error) => {
                return Err(ReloadError::new(
                    "E_IO",
                    "collect",
                    "等待导出进程失败",
                    Some(error.to_string()),
                ));
            }
        }
    };

    if status.success() {
        return Ok(());
    }

    // 失败：优先用 Python 写的结构化错误（阶段更准），否则回退到日志尾部。
    if let Ok(raw) = std::fs::read_to_string(out) {
        if let Ok(payload) = serde_json::from_str::<Value>(&raw) {
            if let Some(error) = payload.get("error") {
                return Err(ReloadError::new(
                    error.get("code").and_then(Value::as_str).unwrap_or("E_IO"),
                    error.get("stage").and_then(Value::as_str).unwrap_or("collect"),
                    error
                        .get("message")
                        .and_then(Value::as_str)
                        .unwrap_or("导出失败"),
                    error.get("detail").and_then(Value::as_str).map(str::to_owned),
                ));
            }
        }
    }

    let stderr = read_tail(&log_path, 2000);
    Err(ReloadError::new(
        "E_IO",
        "collect",
        format!("导出失败（exit {}）", status.code().unwrap_or(-1)),
        Some(stderr),
    ))
}

/// 终止整棵进程树。
///
/// `Child::kill` 只作用于直接子进程：Python 收集期再起的 pytest 插件 / git /
/// playwright 会变成孤儿，继续占着 `.tmp` 里的输出文件，下一次刷新可能读到半截
/// JSON。Windows 上用 `taskkill /T` 递归收尾，其它平台退回 `kill`。
fn kill_tree(child: &mut std::process::Child) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        let _ = Command::new("taskkill")
            .args(["/PID", &child.id().to_string(), "/T", "/F"])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(0x0800_0000) // CREATE_NO_WINDOW
            .status();
    }
    let _ = child.kill();
    let _ = child.wait();
}

/// 读日志末尾 `limit` 个字符：错误详情只留最后一屏，别把整份日志塞进 IPC。
fn read_tail(path: &Path, limit: usize) -> String {
    let raw = std::fs::read_to_string(path).unwrap_or_default();
    if raw.chars().count() <= limit {
        return raw;
    }
    let mut tail: Vec<char> = raw.chars().rev().take(limit).collect();
    tail.reverse();
    tail.into_iter().collect()
}

fn validate(payload: &Value) -> Result<(), ReloadError> {
    let check = |present: bool, field: &str| -> Result<(), ReloadError> {
        if present {
            Ok(())
        } else {
            Err(ReloadError::new(
                "E_SCHEMA",
                "validate",
                "索引结构不兼容",
                Some(format!("缺少或类型不符：{field}")),
            ))
        }
    };
    check(
        payload.get("version").map(Value::is_string).unwrap_or(false),
        "version",
    )?;
    check(
        payload
            .pointer("/cases/rows")
            .map(Value::is_array)
            .unwrap_or(false),
        "cases.rows",
    )?;
    check(
        payload
            .pointer("/cases/meta")
            .map(Value::is_object)
            .unwrap_or(false),
        "cases.meta",
    )?;
    check(
        payload
            .pointer("/data/groups")
            .map(Value::is_array)
            .unwrap_or(false),
        "data.groups",
    )?;
    check(
        payload
            .pointer("/git/files")
            .map(Value::is_object)
            .unwrap_or(false),
        "git.files",
    )?;
    Ok(())
}

/// engine 目录解析顺序：显式环境变量 → 开发态源码树 → 打包资源目录。
fn engine_root(app: &AppHandle) -> Result<PathBuf, ReloadError> {
    let usable = |path: &Path| path.join(SCRIPT_REL).is_file();

    if let Ok(raw) = std::env::var("AUTOTEST_ENGINE_ROOT") {
        let path = PathBuf::from(raw);
        if usable(&path) {
            return Ok(path);
        }
    }

    // 开发态：CARGO_MANIFEST_DIR = desktop/src-tauri，上两级是仓库根。
    #[cfg(debug_assertions)]
    {
        let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
        if let Some(repo) = manifest.parent().and_then(Path::parent) {
            let path = repo.join("engine");
            if usable(&path) {
                return Ok(path);
            }
        }
    }

    if let Ok(resources) = app.path().resource_dir() {
        let path = resources.join("engine");
        if usable(&path) {
            return Ok(path);
        }
    }

    Err(ReloadError::new(
        "E_NO_PROVIDER",
        "resolve",
        "找不到 engine 目录（可用 AUTOTEST_ENGINE_ROOT 指定）",
        Some(format!("cwd={:?}", std::env::current_dir().ok())),
    ))
}

/// 解释器解析顺序：显式环境变量 → 仓库 venv → PATH 上的 python。
fn python_bin(root: &Path) -> PathBuf {
    if let Ok(raw) = std::env::var("AUTOTEST_PYTHON") {
        let path = PathBuf::from(raw);
        if path.is_file() {
            return path;
        }
    }
    let venv = if cfg!(windows) {
        root.join(".venv/Scripts/python.exe")
    } else {
        root.join(".venv/bin/python")
    };
    if venv.is_file() {
        return venv;
    }
    PathBuf::from(if cfg!(windows) { "python" } else { "python3" })
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 测试里的 engine 根：与 `engine_root` 的开发态分支同源，但不依赖 AppHandle。
    fn repo_engine() -> PathBuf {
        PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .and_then(Path::parent)
            .expect("src-tauri 上两级是仓库根")
            .join("engine")
    }

    #[test]
    fn validate_accepts_minimal_payload() {
        let payload = serde_json::json!({
            "version": "abc",
            "cases": { "meta": {}, "rows": [] },
            "data": { "groups": [] },
            "git": { "files": {} },
        });
        assert!(validate(&payload).is_ok());
    }

    #[test]
    fn validate_rejects_missing_rows() {
        let payload = serde_json::json!({
            "version": "abc",
            "cases": { "meta": {} },
            "data": { "groups": [] },
            "git": { "files": {} },
        });
        let error = validate(&payload).expect_err("缺 cases.rows 必须失败");
        assert_eq!(error.code, "E_SCHEMA");
    }

    #[test]
    fn export_writes_versioned_payload() {
        let root = repo_engine();
        let script = root.join(SCRIPT_REL);
        if !script.is_file() {
            eprintln!("跳过：找不到 {}", script.display());
            return;
        }
        let out = temp_output(&root).expect("可写临时目录");
        let _guard = TempFileGuard(out.clone());

        run_export(&python_bin(&root), &script, &root, &out, "all").expect("导出应成功");

        let raw = std::fs::read_to_string(&out).expect("应读到导出结果");
        let payload: Value = serde_json::from_str(&raw).expect("应是合法 JSON");
        validate(&payload).expect("结构应通过校验");
        assert_eq!(
            payload.get("version").and_then(Value::as_str).map(str::len),
            Some(16)
        );
        assert!(
            payload
                .pointer("/cases/rows")
                .and_then(Value::as_array)
                .map(|rows| !rows.is_empty())
                .unwrap_or(false),
            "用例行不应为空"
        );
    }

    /// 缺导出脚本时必须报 E_NO_PROVIDER，而不是让前端看到一个空白页面。
    #[test]
    fn missing_script_reports_no_provider() {
        let root = std::env::temp_dir().join("autotest-snapshot-no-script");
        let state = SnapshotState::default();
        let error = run_reload(&root, &state, None, None).expect_err("缺脚本应失败");
        assert_eq!(error.code, "E_NO_PROVIDER");
        assert_eq!(error.stage, "resolve");
    }

    /// scope 只接受 all：部分刷新会破坏用例与数据的绑定一致性。
    #[test]
    fn partial_scope_is_rejected() {
        let root = repo_engine();
        let state = SnapshotState::default();
        let error = run_reload(&root, &state, None, Some("cases".into()))
            .expect_err("部分刷新应被拒绝");
        assert_eq!(error.code, "E_SCHEMA");
        assert_eq!(error.stage, "resolve");
    }

    /// 刷新进行中再次调用必须立刻 E_BUSY，不排队、不重复扫盘。
    #[test]
    fn concurrent_reload_reports_busy() {
        let root = repo_engine();
        let state = SnapshotState::default();
        let _held = state.cache.lock().expect("拿到锁");
        let error = run_reload(&root, &state, None, None).expect_err("并发应失败");
        assert_eq!(error.code, "E_BUSY");
    }

    /// 命中缓存时直接回 unchanged，且不重新起 Python 进程。
    /// 用一个不可能跑通的 root 反证「没有扫盘」：真扫了会得到 E_NO_PROVIDER。
    #[test]
    fn since_hit_short_circuits_without_scan() {
        let state = SnapshotState::default();
        *state.cache.lock().expect("拿到锁") = Some(Cached {
            version: "d58dbbcd6db7e97d".into(),
            payload: serde_json::json!({
                "version": "d58dbbcd6db7e97d",
                "cases": { "meta": {}, "rows": [] },
                "data": { "groups": [] },
                "git": { "files": {} },
            }),
        });

        let root = std::env::temp_dir().join("autotest-snapshot-never-scan");
        let payload = run_reload(&root, &state, Some("d58dbbcd6db7e97d".into()), None)
            .expect("命中缓存应成功");
        assert_eq!(payload.get("unchanged"), Some(&Value::Bool(true)));

        // version 不一致则必须真的重扫（此处因缺脚本失败，正好证明走了扫描分支）。
        let error = run_reload(&root, &state, Some("outdated".into()), None)
            .expect_err("version 不匹配应重扫");
        assert_eq!(error.code, "E_NO_PROVIDER");
    }
}
