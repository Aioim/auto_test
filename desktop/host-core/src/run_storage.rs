//! Run records: ids, ledger writes, retention, artifacts and log reads.

use std::path::{Path, PathBuf};

use serde_json::{json, Value};

use super::{MAX_ARTIFACT_FILES, MAX_ATTACHMENT_BYTES};
use crate::error::HostError;
use crate::fs::atomic_write;
use crate::ledger::Ledger;

pub(super) fn relative_posix(path: &Path, root: &Path) -> String {
    match path.strip_prefix(root) {
        Ok(relative) => {
            let value = to_posix(relative);
            if value.is_empty() {
                ".".to_string()
            } else {
                value
            }
        }
        Err(_) => to_posix(path),
    }
}

pub(super) fn to_posix(path: &Path) -> String {
    path.components()
        .map(|component| component.as_os_str().to_string_lossy())
        .collect::<Vec<_>>()
        .join("/")
}

pub(super) fn new_run_id() -> String {
    let stamp = crate::time::now_stamp_micros();
    // run-YYYYmmdd-HHMMSS-<4 hex> (the exact id shape the ledger validates).
    let seconds = stamp.get(..15).unwrap_or(&stamp);
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|duration| duration.subsec_nanos())
        .unwrap_or(0);
    let suffix = (nanos ^ std::process::id()) & 0xffff;
    format!("run-{seconds}-{suffix:04x}")
}

pub(super) fn engine_dir(app_data: &Path, engine_id: &str) -> PathBuf {
    Ledger::new(app_data, engine_id).root().join(engine_id)
}

pub(super) fn write_run(
    app_data: &Path,
    engine_id: &str,
    run_id: &str,
    run: &Value,
) -> Result<(), HostError> {
    let directory = engine_dir(app_data, engine_id);
    std::fs::create_dir_all(&directory).map_err(|error| {
        HostError::io(format!(
            "无法创建账本目录：{}（{error}）",
            directory.display()
        ))
    })?;
    let text = serde_json::to_string_pretty(run)
        .map_err(|error| HostError::io(format!("运行记录无法序列化：{error}")))?;
    atomic_write(
        &directory.join(format!("{run_id}.json")),
        format!("{text}\n").as_bytes(),
    )
    .map_err(|error| HostError::io(format!("写入运行记录失败：{error}")))
}

pub(super) fn artifacts_info(
    app_data: &Path,
    engine_id: &str,
    run_id: &str,
    directory: &Path,
    spec: &crate::manifest::ResultsSpec,
) -> Option<Value> {
    if !directory.is_dir() {
        return None;
    }
    if spec.artifacts == "copy" {
        let target = engine_dir(app_data, engine_id)
            .join("artifacts")
            .join(run_id)
            .join("results");
        let mut files = 0usize;
        let mut total: u64 = 0;
        let mut entries: Vec<Value> = Vec::new();
        let mut paths: Vec<PathBuf> = Vec::new();
        collect_files(directory, &mut paths);
        paths.sort();
        for path in paths {
            let Ok(size) = std::fs::metadata(&path).map(|metadata| metadata.len()) else {
                continue;
            };
            if files >= MAX_ARTIFACT_FILES || total + size > MAX_ATTACHMENT_BYTES {
                break;
            }
            let Ok(relative) = path.strip_prefix(directory) else {
                continue;
            };
            let destination = target.join(relative);
            if let Some(parent) = destination.parent() {
                let _ = std::fs::create_dir_all(parent);
            }
            if std::fs::copy(&path, &destination).is_err() {
                continue;
            }
            files += 1;
            total += size;
            if entries.len() < 50 {
                entries.push(json!({ "name": to_posix(relative), "size": size }));
            }
        }
        Some(json!({
            "mode": "copy",
            "dir": "results",
            "files": files,
            "bytes": total,
            "entries": entries,
        }))
    } else if spec.artifacts == "reference" {
        let mut files = 0usize;
        let mut total: u64 = 0;
        let mut entries: Vec<Value> = Vec::new();
        let mut paths: Vec<PathBuf> = Vec::new();
        collect_files(directory, &mut paths);
        paths.sort();
        for path in paths {
            let Ok(size) = std::fs::metadata(&path).map(|metadata| metadata.len()) else {
                continue;
            };
            files += 1;
            total += size;
            if entries.len() < 50 {
                if let Ok(relative) = path.strip_prefix(directory) {
                    entries.push(json!({ "name": to_posix(relative), "size": size }));
                }
            }
            if files >= 5000 {
                break;
            }
        }
        Some(json!({
            "mode": "reference",
            "dir": directory.to_string_lossy(),
            "files": files,
            "bytes": total,
            "entries": entries,
        }))
    } else {
        None
    }
}

fn collect_files(directory: &Path, files: &mut Vec<PathBuf>) {
    let Ok(reader) = std::fs::read_dir(directory) else {
        return;
    };
    for item in reader.filter_map(Result::ok) {
        let path = item.path();
        let Ok(file_type) = item.file_type() else {
            continue;
        };
        if file_type.is_symlink() {
            continue;
        }
        if file_type.is_dir() {
            collect_files(&path, files);
        } else if file_type.is_file() {
            files.push(path);
        }
    }
}

pub(super) fn prune(app_data: &Path, engine_id: &str, max_runs: u64, max_bytes: u64) {
    let directory = engine_dir(app_data, engine_id);
    let Ok(reader) = std::fs::read_dir(&directory) else {
        return;
    };
    let mut runs: Vec<(String, String, u64, u64, PathBuf)> = Vec::new();
    for item in reader.filter_map(Result::ok) {
        let path = item.path();
        if !path
            .extension()
            .map(|extension| extension == "json")
            .unwrap_or(false)
        {
            continue;
        }
        let Ok(text) = std::fs::read_to_string(&path) else {
            continue;
        };
        let Ok(value) = serde_json::from_str::<Value>(&text) else {
            continue;
        };
        let id = value
            .get("id")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string();
        let started = value
            .get("startedAt")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string();
        let size = text.len() as u64;
        let artifact_bytes = tree_size(&directory.join("artifacts").join(&id));
        runs.push((started, id, size, artifact_bytes, path));
    }
    // Oldest first: every removal below drops the front item.
    runs.sort_by(|left, right| {
        (left.0.as_str(), left.1.as_str()).cmp(&(right.0.as_str(), right.1.as_str()))
    });
    let mut total: u64 = runs
        .iter()
        .map(|(_, _, size, artifacts, _)| size + artifacts)
        .sum();
    while (runs.len() as u64 > max_runs.max(1) || total > max_bytes) && runs.len() > 1 {
        let (_, id, size, artifacts, path) = runs.remove(0);
        let _ = std::fs::remove_file(path);
        let _ = std::fs::remove_dir_all(directory.join("artifacts").join(id));
        total = total.saturating_sub(size + artifacts);
    }
}

fn tree_size(directory: &Path) -> u64 {
    let Ok(reader) = std::fs::read_dir(directory) else {
        return 0;
    };
    let mut total = 0;
    for item in reader.filter_map(Result::ok) {
        let path = item.path();
        let Ok(file_type) = item.file_type() else {
            continue;
        };
        if file_type.is_symlink() {
            continue;
        }
        if file_type.is_dir() {
            total += tree_size(&path);
        } else if let Ok(metadata) = std::fs::metadata(&path) {
            total += metadata.len();
        }
    }
    total
}

/// Public helper for tests: the ledger file of a run.
pub fn run_record_path(app_data: &Path, engine_id: &str, run_id: &str) -> PathBuf {
    Ledger::new(app_data, engine_id)
        .root()
        .join(engine_id)
        .join(format!("{run_id}.json"))
}

pub(crate) fn ui_status(run: &Value) -> &'static str {
    match run.get("state").and_then(Value::as_str).unwrap_or("failed") {
        "running" => "running",
        "succeeded" => "passed",
        "canceled" => "canceled",
        "crashed" => "failed",
        _ => "failed",
    }
}

fn read_run_log(app_data: &Path, engine_id: &str, run_id: &str) -> String {
    let path = engine_dir(app_data, engine_id)
        .join("artifacts")
        .join(run_id)
        .join("run.log");
    std::fs::read(&path)
        .map(|bytes| String::from_utf8_lossy(&bytes).into_owned())
        .unwrap_or_default()
}

/// `run.status` for a finished run: the ledger record plus the persisted log tail.
///
/// Returns `None` when the run is not in the ledger yet (a live run is owned by
/// the sidecar), so the gateway can forward to Python.
pub fn run_status(app_data: &Path, engine_id: &str, run_id: &str) -> Option<Value> {
    let ledger = Ledger::new(app_data, engine_id);
    let record = ledger.find(run_id)?;
    let engine = record
        .get("engine")
        .and_then(|engine| engine.get("id"))
        .and_then(Value::as_str)
        .unwrap_or("");
    let text = read_run_log(app_data, engine, run_id);
    let lines: Vec<&str> = text.lines().collect();
    let tail: Vec<Value> = lines
        .iter()
        .rev()
        .take(80)
        .rev()
        .map(|line| json!(line))
        .collect();
    let mut payload = record;
    let status = ui_status(&payload);
    payload["status"] = json!(status);
    payload["logTail"] = Value::Array(tail);
    payload["logLines"] = json!(lines.len());
    Some(payload)
}

/// `run.log` for a finished run; `None` when the ledger has no such run.
pub fn run_log(app_data: &Path, engine_id: &str, run_id: &str) -> Option<Value> {
    let ledger = Ledger::new(app_data, engine_id);
    let record = ledger.find(run_id)?;
    let engine = record
        .get("engine")
        .and_then(|engine| engine.get("id"))
        .and_then(Value::as_str)
        .unwrap_or("");
    let text = read_run_log(app_data, engine, run_id);
    Some(json!({
        "runId": run_id,
        "text": text,
        "path": record.get("log").cloned().unwrap_or(Value::Null),
        "lines": text.lines().count(),
        "chars": text.chars().count(),
    }))
}
