//! 诊断包：把「一次失败现场」压成一份可复制的 JSON。
//!
//! 打包后的客户端没有控制台，用户在界面上只看到一句话（例如「写入失败：…」）。
//! 支持人员或 AI 拿到这句话只能猜；这份诊断包补齐三样东西：环境（版本/平台/
//! 路径）、宿主适配器状态与启动命令、最近的日志与其中的错误行。
//!
//! 导出时整份文本再做一次 `logging::redact`：诊断包默认就是「可以发给别人」的，
//! 用户名、AppData、临时目录都在 `<home>` / `<appdata>` / `<temp>` 里。

use serde_json::{json, Value};
use tauri::Manager;

use crate::{host, logging};

/// 纯数据快照：`build` 不碰 Tauri，测试可以直接构造。
pub struct Snapshot {
    pub app_version: String,
    pub identifier: String,
    pub os: String,
    pub arch: String,
    pub log_path: Option<String>,
    pub app_data: Option<String>,
    pub launch: Option<Value>,
    pub host: Value,
    pub log_tail: Vec<String>,
}

/// 日志尾部里值得单独拎出来的行：适配器的 JSON 日志里带 `"level": "ERROR"`，
/// 宿主自己的行是 `… ERROR target …`。
fn problem_lines(lines: &[String]) -> Vec<String> {
    lines
        .iter()
        .filter(|line| {
            line.contains("\"level\": \"ERROR\"")
                || line.contains("\"level\":\"ERROR\"")
                || line.contains(" ERROR ")
                || line.contains(" WARN ")
        })
        .cloned()
        .collect()
}

pub fn build(snapshot: &Snapshot) -> Value {
    json!({
        "schemaVersion": 1,
        "generatedAt": logging::timestamp(),
        "app": {
            "version": snapshot.app_version,
            "identifier": snapshot.identifier,
        },
        "os": {
            "name": snapshot.os,
            "arch": snapshot.arch,
        },
        "paths": {
            "log": snapshot.log_path,
            "appData": snapshot.app_data,
        },
        "host": {
            "status": snapshot.host,
            "launch": snapshot.launch,
        },
        "recentProblems": problem_lines(&snapshot.log_tail),
        "logTail": snapshot.log_tail,
    })
}

fn snapshot_from(app: &tauri::AppHandle) -> Snapshot {
    let log_path = logging::path().map(|path| path.display().to_string());
    Snapshot {
        app_version: app.package_info().version.to_string(),
        identifier: app.config().identifier.clone(),
        os: std::env::consts::OS.to_string(),
        arch: std::env::consts::ARCH.to_string(),
        log_path,
        app_data: app
            .path()
            .app_data_dir()
            .ok()
            .map(|path| path.display().to_string()),
        launch: Some(json!({ "kind": "host-adapter" })),
        host: serde_json::to_value(app.state::<host::HostState>().adapter().status())
            .unwrap_or_else(|_| json!({ "status": "unknown" })),
        log_tail: logging::path()
            .map(|path| logging::tail_lines(&path, 200))
            .unwrap_or_default(),
    }
}

/// 导出诊断包：写到 `app_log_dir()/diagnostics-<时间>.json`，同时把文本回给前端，
/// 让用户直接复制粘贴给支持人员（离线可用，不依赖任何模型）。
#[tauri::command]
pub fn export_diagnostics(app: tauri::AppHandle) -> Result<Value, String> {
    let directory = app
        .path()
        .app_log_dir()
        .map_err(|error| format!("取日志目录失败：{error}"))?;
    logging::init(&directory).map_err(|error| format!("日志目录不可写：{error}"))?;

    let snapshot = snapshot_from(&app);
    let (file, text) = write_bundle(&directory, &snapshot)?;

    Ok(json!({
        "path": file.display().to_string(),
        "bytes": text.len(),
        "text": text,
        "host": snapshot.host,
        "recentProblems": problem_lines(&snapshot.log_tail),
    }))
}

/// 落盘诊断包并返回（路径, 文本）。与 Tauri 无关，测试可以直接调用。
fn write_bundle(
    directory: &std::path::Path,
    snapshot: &Snapshot,
) -> Result<(std::path::PathBuf, String), String> {
    let bundle = build(snapshot);
    let text = serde_json::to_string_pretty(&bundle)
        .map_err(|error| format!("诊断包序列化失败：{error}"))?;
    // 脱敏在写盘前完成：这份文件默认就是给支持人员/模型看的。
    let text = logging::redact(&text);
    let stamp = logging::timestamp().replace([':', '.'], "-");
    let file = directory.join(format!("diagnostics-{stamp}.json"));
    std::fs::write(&file, text.as_bytes()).map_err(|error| format!("写入诊断包失败：{error}"))?;
    Ok((file, text))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn snapshot() -> Snapshot {
        Snapshot {
            app_version: "0.1.0".into(),
            identifier: "com.autotest.desktop".into(),
            os: "windows x86_64".into(),
            arch: "x86_64".into(),
            log_path: Some(r"C:\logs\desktop.log".into()),
            app_data: Some(r"C:\data".into()),
            launch: Some(json!({ "program": "python", "args": ["-m", "autotest_core"] })),
            host: json!({ "status": "ready", "pid": 42 }),
            log_tail: vec![
                "2026-12-13T00:00:00.000Z INFO  sidecar {\"level\":\"INFO\"}".into(),
                "2026-12-13T00:00:01.000Z ERROR sidecar {\"level\": \"ERROR\", \"msg\": \"boom\"}"
                    .into(),
            ],
        }
    }

    #[test]
    fn bundle_carries_environment_and_status() {
        let bundle = build(&snapshot());
        assert_eq!(bundle["app"]["identifier"], "com.autotest.desktop");
        assert_eq!(bundle["host"]["status"]["status"], "ready");
        assert_eq!(bundle["paths"]["log"], r"C:\logs\desktop.log");
    }

    #[test]
    fn bundle_lifts_error_lines_out_of_the_tail() {
        let bundle = build(&snapshot());
        let problems = bundle["recentProblems"].as_array().expect("array");
        assert_eq!(problems.len(), 1);
        assert!(problems[0].as_str().unwrap().contains("boom"));
    }

    #[test]
    fn empty_tail_is_still_a_valid_bundle() {
        let mut snap = snapshot();
        snap.log_tail.clear();
        let bundle = build(&snap);
        assert_eq!(bundle["logTail"].as_array().unwrap().len(), 0);
        assert_eq!(bundle["recentProblems"].as_array().unwrap().len(), 0);
    }

    #[test]
    fn writes_a_redacted_bundle_file() {
        let directory = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join("diagnostics-tests")
            .join(std::process::id().to_string());
        let _ = std::fs::remove_dir_all(&directory);
        std::fs::create_dir_all(&directory).expect("create dir");

        let mut snap = snapshot();
        let profile = std::env::var("USERPROFILE").unwrap_or_default();
        if !profile.is_empty() {
            snap.log_tail
                .push(format!("读取失败：{profile}\\Documents\\case.yaml"));
        }

        let (file, text) = write_bundle(&directory, &snap).expect("write bundle");
        assert!(file.exists(), "诊断包必须落盘");
        assert!(file
            .file_name()
            .unwrap()
            .to_string_lossy()
            .starts_with("diagnostics-"));
        assert!(
            serde_json::from_str::<Value>(&text).is_ok(),
            "诊断包必须是 JSON"
        );
        if !profile.is_empty() {
            assert!(!text.contains(&profile), "用户主目录必须脱敏");
        }
    }
}
