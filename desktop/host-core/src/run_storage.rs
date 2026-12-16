//! Run records: ids, ledger writes, retention, artifacts and log reads.

use std::collections::VecDeque;
use std::fs::File;
use std::io::{BufRead, BufReader};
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

fn run_log_path(app_data: &Path, engine_id: &str, run_id: &str) -> PathBuf {
    engine_dir(app_data, engine_id)
        .join("artifacts")
        .join(run_id)
        .join("run.log")
}

fn read_run_log(app_data: &Path, engine_id: &str, run_id: &str) -> String {
    let path = run_log_path(app_data, engine_id, run_id);
    std::fs::read(&path)
        .map(|bytes| String::from_utf8_lossy(&bytes).into_owned())
        .unwrap_or_default()
}

/// Read a log file without loading it all into memory: return its final
/// `limit` lines plus the total line count. This mirrors `str::lines()`:
/// a trailing newline does not create an extra line, and a `\r` is removed
/// only when it belongs to a `\r\n` ending.
fn read_log_tail(path: &Path, limit: usize) -> (Vec<String>, usize) {
    let Ok(file) = File::open(path) else {
        return (Vec::new(), 0);
    };
    let mut reader = BufReader::new(file);
    let mut buffer = Vec::new();
    let mut tail = VecDeque::with_capacity(limit);
    let mut line_count = 0;
    loop {
        buffer.clear();
        match reader.read_until(b'\n', &mut buffer) {
            Ok(0) => break,
            Ok(_) => {}
            Err(_) => return (Vec::new(), 0),
        }
        if buffer.last() == Some(&b'\n') {
            buffer.pop();
            if buffer.last() == Some(&b'\r') {
                buffer.pop();
            }
        }
        line_count += 1;
        if limit == 0 {
            continue;
        }
        if tail.len() == limit {
            tail.pop_front();
        }
        tail.push_back(String::from_utf8_lossy(&buffer).into_owned());
    }
    (tail.into_iter().collect(), line_count)
}

/// `run.status` for a finished run.
///
/// Returns `None` when the run is not in the ledger yet (a live run is owned by
/// the sidecar), so the gateway can forward to Python.
///
/// Log tails are opt-in: normal status polling only needs state/counts and
/// should not scan or stream `run.log` on every tick. Callers that still need
/// the diagnostic tail pass `include_tail = true`; the full log is `run.log`.
pub fn run_status(
    app_data: &Path,
    engine_id: &str,
    run_id: &str,
    include_tail: bool,
) -> Option<Value> {
    let ledger = Ledger::new(app_data, engine_id);
    let record = ledger.find(run_id)?;
    let mut payload = record;
    let status = ui_status(&payload);
    payload["status"] = json!(status);
    if include_tail {
        let engine = payload
            .get("engine")
            .and_then(|engine| engine.get("id"))
            .and_then(Value::as_str)
            .unwrap_or("");
        let (tail, log_lines) = read_log_tail(&run_log_path(app_data, engine, run_id), 80);
        let tail: Vec<Value> = tail.into_iter().map(Value::String).collect();
        payload["logTail"] = Value::Array(tail);
        payload["logLines"] = json!(log_lines);
    }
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
    }))
}

#[cfg(test)]
mod tests {
    use super::read_log_tail;
    use std::path::PathBuf;

    fn temp_log(name: &str) -> PathBuf {
        std::env::temp_dir().join(format!(
            "autotest-log-tail-{}-{name}.log",
            std::process::id()
        ))
    }

    #[test]
    fn log_tail_keeps_only_the_last_lines_and_counts_all() {
        let path = temp_log("last-lines");
        let content: String = (0..100).map(|line| format!("line-{line}\n")).collect();
        std::fs::write(&path, content).expect("write log");

        let (tail, lines) = read_log_tail(&path, 3);
        assert_eq!(tail, vec!["line-97", "line-98", "line-99"]);
        assert_eq!(lines, 100);
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn log_tail_matches_str_lines_for_crlf_and_trailing_newlines() {
        let path = temp_log("line-semantics");
        std::fs::write(&path, "first\r\nsecond\r\nthird\n\nlast").expect("write log");

        let (tail, lines) = read_log_tail(&path, 80);
        assert_eq!(tail, vec!["first", "second", "third", "", "last"]);
        assert_eq!(lines, 5);
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn log_tail_handles_invalid_utf8_and_missing_files() {
        let path = temp_log("invalid-utf8");
        std::fs::write(&path, b"a\xff\nb\n").expect("write log");

        let (tail, lines) = read_log_tail(&path, 80);
        assert_eq!(tail, vec!["a\u{fffd}", "b"]);
        assert_eq!(lines, 2);
        let _ = std::fs::remove_file(&path);

        let empty = temp_log("empty");
        std::fs::write(&empty, "").expect("write empty log");
        assert_eq!(read_log_tail(&empty, 80), (Vec::new(), 0));
        let _ = std::fs::remove_file(&empty);

        let missing = temp_log("missing");
        assert_eq!(read_log_tail(&missing, 80), (Vec::new(), 0));
    }
}
