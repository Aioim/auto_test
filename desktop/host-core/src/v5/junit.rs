//! JUnit fallback parser used by the V5 run result path.
//!
//! Extracted from the former run-import module; it intentionally has no
//! dependency on engine manifests, the old ledger, or the old result storage.

#![allow(dead_code)]

use std::collections::HashMap;
use std::path::{Path, PathBuf};

use serde_json::{json, Map, Value};

use crate::error::HostError;
pub const MAX_FILES: usize = 500;
pub const MAX_CASES: usize = 20_000;
pub const MAX_FILE_BYTES: u64 = 64 * 1024 * 1024;
const STATUSES: [&str; 6] = ["passed", "failed", "skipped", "broken", "error", "unknown"];

fn results_error(message: impl Into<String>) -> HostError {
    let message = message.into();
    let mut data = Map::new();
    data.insert("code".into(), json!("E_RESULTS"));
    data.insert("stage".into(), json!("import"));
    data.insert("message".into(), json!(message));
    let mut error = HostError::new("E_RESULTS", message);
    error.data = Some(Value::Object(data));
    error
}

fn unsupported(message: impl Into<String>) -> HostError {
    HostError::new("E_UNSUPPORTED", message)
}

// ---------------------------------------------------------------------------
// Minimal JUnit XML parser
// ---------------------------------------------------------------------------

#[derive(Default)]
struct CaseDraft {
    classname: String,
    name: String,
    time: Option<String>,
    file: Option<String>,
    status: String,
    message: Option<String>,
    details: Option<String>,
    stdout: Option<String>,
    done: bool,
}

#[derive(Default)]
struct Frame {
    name: String,
    attrs: HashMap<String, String>,
    text: String,
    case: Option<CaseDraft>,
}

/// Parse every `<testcase>` in `directory` (`*.xml`, recursively) or one file.
pub(crate) fn parse_junit(target: &Path) -> Result<Vec<Value>, HostError> {
    if target.is_dir() {
        let mut files: Vec<PathBuf> = Vec::new();
        collect_xml(target, &mut files);
        files.sort();
        let mut entries = Vec::new();
        for (index, file) in files.iter().enumerate() {
            if index >= MAX_FILES || entries.len() >= MAX_CASES {
                break;
            }
            let remaining = MAX_CASES - entries.len();
            entries.extend(parse_junit_file(file, remaining)?);
        }
        Ok(entries)
    } else if target.is_file() {
        parse_junit_file(target, MAX_CASES)
    } else {
        Err(results_error(format!(
            "结果路径不存在：{}",
            target.display()
        )))
    }
}

fn collect_xml(directory: &Path, files: &mut Vec<PathBuf>) {
    let Ok(reader) = std::fs::read_dir(directory) else {
        return;
    };
    for item in reader.filter_map(Result::ok) {
        let path = item.path();
        let Ok(file_type) = item.file_type() else {
            continue;
        };
        if file_type.is_dir() {
            if path
                .file_name()
                .map(|name| name != "__pycache__")
                .unwrap_or(false)
            {
                collect_xml(&path, files);
            }
        } else if path
            .extension()
            .map(|extension| extension.eq_ignore_ascii_case("xml"))
            .unwrap_or(false)
        {
            files.push(path);
        }
    }
}

pub(crate) fn parse_junit_file(path: &Path, remaining: usize) -> Result<Vec<Value>, HostError> {
    let metadata = std::fs::metadata(path)
        .map_err(|error| results_error(format!("无法读取结果文件：{error}")))?;
    if metadata.len() > MAX_FILE_BYTES {
        return Err(results_error("结果文件过大（>64MB）"));
    }
    let bytes = std::fs::read(path)
        .map_err(|error| results_error(format!("JUnit XML 无法读取：{error}")))?;
    let text = String::from_utf8_lossy(&bytes);
    let mut results = parse_document(&text)?;
    results.truncate(remaining);
    Ok(results)
}

fn parse_document(input: &str) -> Result<Vec<Value>, HostError> {
    let mut frames: Vec<Frame> = Vec::new();
    let mut results: Vec<Value> = Vec::new();
    let mut pos = 0usize;

    while let Some(offset) = input[pos..].find('<') {
        let lt = pos + offset;
        if lt > pos {
            if let Some(frame) = frames.last_mut() {
                frame.text.push_str(&input[pos..lt]);
            }
        }
        let rest = &input[lt..];
        if rest.starts_with("<!--") {
            pos = find_after(input, lt, "-->").ok_or_else(|| results_error("注释未闭合"))?;
            continue;
        }
        if rest.starts_with("<![CDATA[") {
            let start = lt + "<![CDATA[".len();
            let end = input[start..]
                .find("]]>")
                .map(|index| start + index)
                .ok_or_else(|| results_error("CDATA 未闭合"))?;
            if let Some(frame) = frames.last_mut() {
                frame.text.push_str(&input[start..end]);
            }
            pos = end + 3;
            continue;
        }
        if rest.starts_with("<?") {
            pos = find_after(input, lt, "?>").ok_or_else(|| results_error("处理指令未闭合"))?;
            continue;
        }
        if rest.starts_with("<!") {
            pos = input[lt..]
                .find('>')
                .map(|index| lt + index + 1)
                .ok_or_else(|| results_error("声明未闭合"))?;
            continue;
        }
        let Some(gt) = input[lt..].find('>').map(|index| lt + index) else {
            return Err(results_error("标签未闭合"));
        };
        let inner = input[lt + 1..gt].trim();
        if let Some(name) = inner.strip_prefix('/') {
            let name = local_name(name.trim());
            let Some(frame) = frames.pop() else {
                return Err(results_error("标签栈为空"));
            };
            if frame.name != name {
                return Err(results_error(format!(
                    "JUnit XML 标签不匹配：期望 </{}>，实际 </{name}>",
                    frame.name
                )));
            }
            close_frame(frame, &mut frames, &mut results);
        } else {
            let self_closing = inner.ends_with('/');
            let inner = if self_closing {
                inner[..inner.len() - 1].trim()
            } else {
                inner
            };
            let mut parts = inner.splitn(2, char::is_whitespace);
            let name = local_name(parts.next().unwrap_or(""));
            let attrs = parse_attrs(parts.next().unwrap_or(""));
            let mut frame = Frame {
                name: name.clone(),
                attrs,
                text: String::new(),
                case: None,
            };
            if name == "testcase" {
                frame.case = Some(CaseDraft {
                    classname: attr(&frame.attrs, "classname").unwrap_or_default(),
                    name: attr(&frame.attrs, "name").unwrap_or_default(),
                    time: attr(&frame.attrs, "time"),
                    file: attr(&frame.attrs, "file"),
                    status: "passed".to_string(),
                    ..CaseDraft::default()
                });
            }
            if self_closing {
                close_frame(frame, &mut frames, &mut results);
            } else {
                frames.push(frame);
            }
        }
        pos = gt + 1;
    }

    if !frames.is_empty() {
        return Err(results_error("JUnit XML 标签未闭合"));
    }
    Ok(results)
}

fn find_after(input: &str, from: usize, needle: &str) -> Option<usize> {
    input[from..]
        .find(needle)
        .map(|index| from + index + needle.len())
}

fn close_frame(frame: Frame, frames: &mut [Frame], results: &mut Vec<Value>) {
    let name = frame.name.as_str();
    if let Some(parent) = frames.last_mut() {
        if let Some(case) = parent.case.as_mut() {
            match name {
                "error" if !case.done => {
                    case.status = "error".to_string();
                    case.message = attr(&frame.attrs, "message").or_else(|| text_of(&frame.text));
                    case.details = text_of(&frame.text);
                    case.done = true;
                }
                "failure" if !case.done => {
                    case.status = "failed".to_string();
                    case.message = attr(&frame.attrs, "message").or_else(|| text_of(&frame.text));
                    case.details = text_of(&frame.text);
                }
                "skipped" if !case.done => {
                    if case.status == "passed" {
                        case.status = "skipped".to_string();
                    }
                    if case.message.is_none() {
                        case.message = attr(&frame.attrs, "message");
                    }
                }
                "system-out" if case.stdout.is_none() => {
                    case.stdout = text_of(&frame.text);
                }
                _ => {}
            }
        }
    }
    if name == "testcase" {
        if let Some(case) = frame.case {
            results.push(build_entry(case));
        }
    }
}

fn build_entry(case: CaseDraft) -> Value {
    let name = case.name;
    let classname = case.classname;
    let result_key = if classname.is_empty() {
        format!("junit:#{name}")
    } else {
        format!("junit:{classname}#{name}")
    };
    let status = if STATUSES.contains(&case.status.as_str()) {
        case.status
    } else {
        "unknown".to_string()
    };
    json!({
        "resultKeys": [result_key],
        "title": if name.is_empty() { "(unnamed)".to_string() } else { name },
        "classname": classname,
        "file": case.file.as_deref().map(normalize_file).unwrap_or(Value::Null),
        "status": status,
        "durationMs": duration_ms(case.time.as_deref()),
        "message": case.message,
        "details": case.details,
        "stdout": case.stdout,
        "attachments": [],
    })
}

fn normalize_file(value: &str) -> Value {
    let text = value.trim().replace('\\', "/");
    let text = text.trim_start_matches("./");
    if text.is_empty() {
        Value::Null
    } else {
        json!(text)
    }
}

fn text_of(raw: &str) -> Option<String> {
    let decoded = decode_entities(raw);
    let trimmed = decoded.trim();
    if trimmed.is_empty() {
        None
    } else {
        Some(trimmed.chars().take(8000).collect())
    }
}

fn duration_ms(raw: Option<&str>) -> i64 {
    let Some(raw) = raw else {
        return 0;
    };
    let Ok(value) = raw.trim().parse::<f64>() else {
        return 0;
    };
    let millis = value * 1000.0;
    if !millis.is_finite() || millis < 0.0 {
        0
    } else {
        millis as i64
    }
}

fn attr(attrs: &HashMap<String, String>, name: &str) -> Option<String> {
    attrs.get(name).map(|value| decode_entities(value))
}

fn parse_attrs(raw: &str) -> HashMap<String, String> {
    let mut attrs = HashMap::new();
    let mut rest = raw.trim();
    while !rest.is_empty() {
        let Some(eq) = rest.find('=') else {
            break;
        };
        let key = rest[..eq].trim().to_string();
        rest = rest[eq + 1..].trim_start();
        let Some(quote) = rest
            .chars()
            .next()
            .filter(|value| *value == '"' || *value == '\'')
        else {
            break;
        };
        let after = &rest[quote.len_utf8()..];
        let Some(end) = after.find(quote) else {
            break;
        };
        attrs.insert(key, after[..end].to_string());
        rest = after[end + quote.len_utf8()..].trim_start();
    }
    attrs
}

fn local_name(name: &str) -> String {
    let name = name.rsplit('}').next().unwrap_or(name);
    name.rsplit(':').next().unwrap_or(name).to_string()
}

fn decode_entities(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len());
    let mut rest = raw;
    while let Some(index) = rest.find('&') {
        out.push_str(&rest[..index]);
        rest = &rest[index..];
        let Some(semi) = rest.find(';') else {
            out.push_str(rest);
            return out;
        };
        let entity = &rest[1..semi];
        let decoded = match entity {
            "amp" => Some('&'),
            "lt" => Some('<'),
            "gt" => Some('>'),
            "quot" => Some('"'),
            "apos" => Some('\''),
            other if other.starts_with("#x") || other.starts_with("#X") => {
                u32::from_str_radix(&other[2..], 16)
                    .ok()
                    .and_then(char::from_u32)
            }
            other if other.starts_with('#') => {
                other[1..].parse::<u32>().ok().and_then(char::from_u32)
            }
            _ => None,
        };
        match decoded {
            Some(character) => out.push(character),
            None => out.push_str(&rest[..semi + 1]),
        }
        rest = &rest[semi + 1..];
    }
    out.push_str(rest);
    out
}

