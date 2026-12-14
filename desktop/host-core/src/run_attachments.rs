//! Run attachments: ledger copies, reference directories, mime and base64.

use std::path::Path;

use serde_json::{json, Value};

use super::engine_dir;
use super::MAX_ATTACHMENT_BYTES;
use crate::error::HostError;
use crate::fs::atomic_write;
use crate::ledger::Ledger;
use crate::paths::canonicalize_lenient;

// ---------------------------------------------------------------------------
// Attachments
// ---------------------------------------------------------------------------

fn attachment_error(code: &str, message: impl Into<String>) -> HostError {
    HostError::new(code, message)
}

fn safe_relative(name: &str) -> Result<String, HostError> {
    let relative = name.replace('\\', "/");
    let relative = relative.trim_start_matches('/');
    if relative.trim().is_empty() {
        return Err(attachment_error("E_INVALID_PATH", "附件名不能为空"));
    }
    Ok(relative.to_string())
}

fn read_within(base: &Path, name: &str) -> Result<Vec<u8>, HostError> {
    let relative = safe_relative(name)?;
    let base = canonicalize_lenient(base)
        .map_err(|error| attachment_error("E_IO", format!("附件目录无法解析：{error}")))?;
    let target = canonicalize_lenient(&base.join(&relative)).map_err(|_| {
        attachment_error("E_NOT_FOUND", format!("附件不存在：{name}"))
    })?;
    if !target.starts_with(&base) {
        return Err(attachment_error("E_OUTSIDE_ROOT", "附件路径越界"));
    }
    let metadata = std::fs::metadata(&target)
        .map_err(|_| attachment_error("E_NOT_FOUND", format!("附件不存在：{name}")))?;
    if metadata.len() > MAX_ATTACHMENT_BYTES {
        return Err(attachment_error("E_TOO_LARGE", "附件过大"));
    }
    std::fs::read(&target)
        .map_err(|error| attachment_error("E_IO", format!("附件读取失败：{error}")))
}

fn read_artifact_file(app_data: &Path, engine_id: &str, run_id: &str, name: &str) -> Result<Vec<u8>, HostError> {
    let base = engine_dir(app_data, engine_id)
        .join("artifacts")
        .join(run_id);
    read_within(&base, name)
}

fn read_reference(dir: Option<&str>, name: &str) -> Result<Vec<u8>, HostError> {
    let Some(dir) = dir.filter(|dir| !dir.is_empty()) else {
        return Err(attachment_error("E_NOT_FOUND", "运行没有记录参照目录"));
    };
    read_within(Path::new(dir), name)
}

fn guess_mime(name: &str) -> &'static str {
    let extension = Path::new(name)
        .extension()
        .and_then(|extension| extension.to_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    match extension.as_str() {
        "png" => "image/png",
        "jpg" | "jpeg" => "image/jpeg",
        "gif" => "image/gif",
        "webp" => "image/webp",
        "svg" => "image/svg+xml",
        "pdf" => "application/pdf",
        "html" | "htm" => "text/html",
        "json" => "application/json",
        "xml" => "text/xml",
        "txt" => "text/plain",
        "csv" => "application/vnd.ms-excel",
        "zip" => "application/x-zip-compressed",
        "mp4" => "video/mp4",
        "webm" => "video/webm",
        "js" => "application/javascript",
        "css" => "text/css",
        _ => "application/octet-stream",
    }
}

fn write_artifact(
    app_data: &Path,
    engine_id: &str,
    run_id: &str,
    name: &str,
    data: &[u8],
) -> Option<String> {
    let relative = name.replace('\\', "/");
    let relative = relative.trim_start_matches('/');
    if relative.is_empty()
        || relative.split('/').any(|part| part == ".." || part.is_empty())
    {
        return None;
    }
    let directory = engine_dir(app_data, engine_id)
        .join("artifacts")
        .join(run_id)
        .join("attachments");
    let target = directory.join(relative);
    if let Some(parent) = target.parent() {
        std::fs::create_dir_all(parent).ok()?;
    }
    atomic_write(&target, data).ok()?;
    Some(format!("attachments/{relative}"))
}

pub(crate) fn copy_attachments(
    app_data: &Path,
    engine_id: &str,
    run_id: &str,
    project_root: &Path,
    items: &[Value],
) -> Vec<Value> {
    let Ok(root) = canonicalize_lenient(project_root) else {
        return Vec::new();
    };
    let mut copied = Vec::new();
    for item in items {
        let Some(name) = item.get("name").and_then(Value::as_str) else {
            continue;
        };
        let name = name.trim();
        if name.is_empty() {
            continue;
        }
        let Some(relative) = item.get("path").and_then(Value::as_str) else {
            continue;
        };
        let relative = relative.replace('\\', "/");
        let relative = relative.trim_start_matches('/');
        if relative.is_empty() {
            continue;
        }
        let Ok(target) = canonicalize_lenient(&root.join(relative)) else {
            continue;
        };
        if !target.starts_with(&root) || !target.is_file() {
            continue;
        }
        let Ok(data) = std::fs::read(&target) else {
            continue;
        };
        let Some(stored) = write_artifact(app_data, engine_id, run_id, name, &data) else {
            continue;
        };
        let mime = item
            .get("mime")
            .and_then(Value::as_str)
            .filter(|mime| !mime.is_empty())
            .map(str::to_string)
            .unwrap_or_else(|| guess_mime(name).to_string());
        copied.push(json!({
            "name": name,
            "path": stored,
            "size": data.len(),
            "mime": mime,
        }));
    }
    copied
}

fn copy_step_attachments(
    app_data: &Path,
    engine_id: &str,
    run_id: &str,
    project_root: &Path,
    steps: &mut [Value],
    depth: usize,
) {
    if depth > 10 {
        return;
    }
    for step in steps {
        if let Some(items) = step.get("attachments").and_then(Value::as_array).cloned() {
            step["attachments"] = Value::Array(copy_attachments(
                app_data,
                engine_id,
                run_id,
                project_root,
                &items,
            ));
        }
        if let Some(nested) = step.get_mut("steps").and_then(Value::as_array_mut) {
            copy_step_attachments(
                app_data,
                engine_id,
                run_id,
                project_root,
                nested,
                depth + 1,
            );
        }
    }
}

pub(crate) fn copy_case_attachments(
    app_data: &Path,
    engine_id: &str,
    run_id: &str,
    project_root: &Path,
    cases: &mut [Value],
) {
    for case in cases {
        if let Some(items) = case.get("attachments").and_then(Value::as_array).cloned() {
            case["attachments"] = Value::Array(copy_attachments(
                app_data,
                engine_id,
                run_id,
                project_root,
                &items,
            ));
        }
        if let Some(steps) = case.get_mut("steps").and_then(Value::as_array_mut) {
            copy_step_attachments(
                app_data,
                engine_id,
                run_id,
                project_root,
                steps,
                0,
            );
        }
    }
}

fn base64_encode(data: &[u8]) -> String {
    const TABLE: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(data.len().div_ceil(3) * 4);
    for chunk in data.chunks(3) {
        let b0 = chunk[0] as u32;
        let b1 = chunk.get(1).copied().unwrap_or(0) as u32;
        let b2 = chunk.get(2).copied().unwrap_or(0) as u32;
        let triple = (b0 << 16) | (b1 << 8) | b2;
        out.push(TABLE[((triple >> 18) & 0x3f) as usize] as char);
        out.push(TABLE[((triple >> 12) & 0x3f) as usize] as char);
        out.push(if chunk.len() > 1 {
            TABLE[((triple >> 6) & 0x3f) as usize] as char
        } else {
            '='
        });
        out.push(if chunk.len() > 2 {
            TABLE[(triple & 0x3f) as usize] as char
        } else {
            '='
        });
    }
    out
}

/// `run.attachment`: ledger copy or the reference directory, base64 encoded.
pub fn run_attachment(
    app_data: &Path,
    engine_id: &str,
    run_id: &str,
    name: &str,
) -> Result<Value, HostError> {
    let ledger = Ledger::new(app_data, engine_id);
    let record = ledger
        .find(run_id)
        .ok_or_else(|| attachment_error("E_RUN_NOT_FOUND", "运行不存在"))?;
    let artifacts = record.get("artifacts").cloned().unwrap_or(Value::Null);
    let data = if artifacts.get("mode").and_then(Value::as_str) == Some("reference") {
        read_reference(artifacts.get("dir").and_then(Value::as_str), name)?
    } else {
        read_artifact_file(app_data, engine_id, run_id, name)?
    };
    Ok(json!({
        "mime": guess_mime(name),
        "base64": base64_encode(&data),
    }))
}
