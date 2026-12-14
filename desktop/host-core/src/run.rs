//! Result import (L1): JUnit XML → join with the catalog → ledger record.
//!
//! No process is started: `run.import` parses an existing results directory,
//! joins entries to cases (`key` → `resultKeys` → title heuristic), and writes
//! one normalized ledger record. Mirrors the sidecar's
//! `execution/pipeline.py::import_results`, `results/join.py` and
//! `results/parsers/junit.py`, including the counters rule: status counters
//! cover matched entries only, `unmatched` is its own bucket, and
//! `total == sum(status counts) + unmatched`.

use std::collections::{BTreeMap, HashMap};
use std::path::{Path, PathBuf};

use serde_json::{json, Map, Value};

use super::error::HostError;
use super::fs::atomic_write;
use super::ledger::Ledger;
use super::manifest::EngineManifest;
use super::paths::canonicalize_lenient;
use super::time::now_iso8601_ms;

pub const MAX_FILES: usize = 500;
pub const MAX_CASES: usize = 20_000;
pub const MAX_FILE_BYTES: u64 = 64 * 1024 * 1024;
const MAX_ATTACHMENT_BYTES: u64 = 64 * 1024 * 1024;
const MAX_ARTIFACT_FILES: usize = 500;

const STATUSES: [&str; 6] = ["passed", "failed", "skipped", "broken", "error", "unknown"];
const COUNTERS: [&str; 6] = ["passed", "failed", "skipped", "broken", "error", "unknown"];

fn status_rank(status: &str) -> u8 {
    match status {
        "passed" => 0,
        "skipped" => 1,
        "unknown" => 2,
        "broken" => 3,
        "failed" => 4,
        "error" => 5,
        _ => 2,
    }
}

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
pub fn parse_junit(target: &Path) -> Result<Vec<Value>, HostError> {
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
            if path.file_name().map(|name| name != "__pycache__").unwrap_or(false) {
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

fn parse_junit_file(path: &Path, remaining: usize) -> Result<Vec<Value>, HostError> {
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
    input[from..].find(needle).map(|index| from + index + needle.len())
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
        let Some(quote) = rest.chars().next().filter(|value| *value == '"' || *value == '\'') else {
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
                u32::from_str_radix(&other[2..], 16).ok().and_then(char::from_u32)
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

// ---------------------------------------------------------------------------
// Join
// ---------------------------------------------------------------------------

struct JoinResult {
    matched: Vec<Value>,
    unmatched: Vec<Value>,
}

fn normalize_title(title: &str) -> String {
    let mut text = title.trim().to_string();
    loop {
        let stripped = strip_param_suffix(&text);
        if stripped == text {
            break;
        }
        text = stripped;
    }
    text.split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .to_lowercase()
}

fn strip_param_suffix(text: &str) -> String {
    let trimmed = text.trim_end();
    if trimmed.ends_with(')') {
        if let Some(open) = trimmed.rfind('(') {
            return trimmed[..open].trim_end().to_string();
        }
    }
    if trimmed.ends_with(']') {
        if let Some(open) = trimmed.rfind('[') {
            return trimmed[..open].trim_end().to_string();
        }
    }
    trimmed.to_string()
}

fn join_results(cases: &[Value], entries: &[Value], order: &[String]) -> JoinResult {
    let allowed: std::collections::HashSet<&str> =
        order.iter().map(String::as_str).collect();
    let mut by_key: HashMap<String, &Value> = HashMap::new();
    let mut alias_index: HashMap<String, &Value> = HashMap::new();
    let mut title_index: HashMap<(String, String), Vec<&Value>> = HashMap::new();
    for case in cases {
        let Some(key) = case.get("key").and_then(Value::as_str) else {
            continue;
        };
        by_key.entry(key.to_string()).or_insert(case);
        if let Some(aliases) = case.get("resultKeys").and_then(Value::as_array) {
            for alias in aliases.iter().filter_map(Value::as_str) {
                alias_index.entry(alias.to_string()).or_insert(case);
            }
        }
        let uri = case
            .get("locator")
            .and_then(|locator| locator.get("uri"))
            .and_then(Value::as_str);
        let title = case.get("title").and_then(Value::as_str);
        if let (Some(uri), Some(title)) = (uri, title) {
            title_index
                .entry((uri.to_string(), normalize_title(title)))
                .or_default()
                .push(case);
        }
    }

    let mut matched = Vec::new();
    let mut unmatched = Vec::new();
    for entry in entries {
        let keys: Vec<&str> = entry
            .get("resultKeys")
            .and_then(Value::as_array)
            .map(|items| items.iter().filter_map(Value::as_str).collect())
            .unwrap_or_default();
        let mut case: Option<&Value> = None;
        let mut matched_by = "none";
        if allowed.contains("key") {
            for key in &keys {
                if let Some(found) = by_key.get(*key) {
                    case = Some(found);
                    matched_by = "key";
                    break;
                }
            }
        }
        if case.is_none() && allowed.contains("resultKeys") {
            for key in &keys {
                if let Some(found) = alias_index.get(*key) {
                    case = Some(found);
                    matched_by = "alias";
                    break;
                }
            }
        }
        if case.is_none() && allowed.contains("title") {
            let file = entry.get("file").and_then(Value::as_str);
            let title = entry.get("title").and_then(Value::as_str);
            if let (Some(file), Some(title)) = (file, title) {
                if let Some(candidates) =
                    title_index.get(&(file.to_string(), normalize_title(title)))
                {
                    if let Some(found) = candidates.first() {
                        case = Some(found);
                        matched_by = "heuristic";
                    }
                }
            }
        }
        match case {
            None => unmatched.push(unmatched_entry(entry)),
            Some(case) => {
                let case_key = case.get("key").and_then(Value::as_str).unwrap_or("");
                let status = entry.get("status").and_then(Value::as_str).unwrap_or("unknown");
                let status = if STATUSES.contains(&status) { status } else { "unknown" };
                matched.push(json!({
                    "key": case_key,
                    "title": entry
                        .get("title")
                        .and_then(Value::as_str)
                        .filter(|title| !title.is_empty())
                        .unwrap_or(case_key),
                    "status": status,
                    "durationMs": entry.get("durationMs").and_then(Value::as_i64).unwrap_or(0),
                    "matchedBy": matched_by,
                    "file": entry.get("file"),
                    "message": entry.get("message"),
                    "stdout": entry.get("stdout"),
                    "trace": entry.get("details"),
                    "resultKeys": keys,
                }));
            }
        }
    }
    JoinResult { matched, unmatched }
}

fn unmatched_entry(entry: &Value) -> Value {
    let mut value = Map::new();
    value.insert("resultKeys".into(), entry.get("resultKeys").cloned().unwrap_or(json!([])));
    value.insert(
        "title".into(),
        json!(entry
            .get("title")
            .and_then(Value::as_str)
            .unwrap_or("(unnamed)")),
    );
    if let Some(file) = entry.get("file").filter(|file| !file.is_null()) {
        value.insert("file".into(), file.clone());
    }
    value.insert(
        "status".into(),
        json!(entry.get("status").and_then(Value::as_str).unwrap_or("unknown")),
    );
    value.insert(
        "durationMs".into(),
        json!(entry.get("durationMs").and_then(Value::as_i64).unwrap_or(0)),
    );
    Value::Object(value)
}

// ---------------------------------------------------------------------------
// Import
// ---------------------------------------------------------------------------

/// Import a results directory or file as a new ledger run.
pub fn import_results(
    manifest: &EngineManifest,
    project_root: &Path,
    cases: &[Value],
    app_data: &Path,
    directory: &Path,
    label: &str,
) -> Result<Value, HostError> {
    let spec = manifest
        .execution
        .results
        .as_ref()
        .ok_or_else(|| unsupported("该引擎没有声明结果目录"))?;
    if spec.format != "junit" {
        return Err(unsupported(format!(
            "结果格式 {} 尚未实现（当前支持 junit）",
            spec.format
        )));
    }
    // An empty (or not yet created) directory is a successful empty import.
    let entries = if directory.exists() {
        parse_junit(directory)?
    } else {
        Vec::new()
    };
    let join = join_results(cases, &entries, &spec.join);
    let root = canonicalize_lenient(project_root).unwrap_or_else(|_| project_root.to_path_buf());
    let target = canonicalize_lenient(directory).unwrap_or_else(|_| directory.to_path_buf());
    let results_dir = relative_posix(&target, &root);
    let now = now_iso8601_ms();
    let run_id = new_run_id();

    let counts = results_counts(&entries, &join);
    let mut run = Map::new();
    run.insert("id".into(), json!(run_id));
    run.insert("source".into(), json!("import"));
    run.insert(
        "engine".into(),
        json!({ "id": manifest.id, "version": manifest.version }),
    );
    run.insert("label".into(), json!(label));
    run.insert("env".into(), Value::Null);
    run.insert("command".into(), json!([]));
    run.insert("cwd".into(), json!(manifest.execution.cwd));
    run.insert("startedAt".into(), json!(now));
    run.insert("finishedAt".into(), json!(now));
    run.insert("durationMs".into(), json!(0));
    run.insert("state".into(), json!("succeeded"));
    run.insert("exitCode".into(), Value::Null);
    run.insert("counts".into(), counts);
    run.insert("catalogCount".into(), json!(cases.len()));
    run.insert("cases".into(), aggregate_cases(cases, &join));
    run.insert("unmatched".into(), Value::Array(join.unmatched));
    run.insert(
        "results".into(),
        json!({ "format": spec.format, "dir": results_dir }),
    );
    run.insert("importedFrom".into(), json!(results_dir));
    run.insert("importFormat".into(), json!(spec.format));
    run.insert("mode".into(), json!("import"));

    // Artifacts: copy into the ledger, or record the directory in place.
    let artifacts = artifacts_info(app_data, &manifest.id, run_id.as_str(), &target, spec);
    if let Some(artifacts) = artifacts {
        run.insert("artifacts".into(), artifacts);
    }

    let mut run = Value::Object(run);
    run["status"] = json!("passed");
    write_run(app_data, &manifest.id, &run_id, &run)?;
    prune(app_data, &manifest.id, spec.max_runs, spec.max_bytes);
    Ok(run)
}

fn results_counts(entries: &[Value], join: &JoinResult) -> Value {
    let mut counts = Map::new();
    counts.insert("total".into(), json!(entries.len()));
    for name in COUNTERS {
        counts.insert(name.into(), json!(0));
    }
    counts.insert("unmatched".into(), json!(join.unmatched.len()));
    for entry in &join.matched {
        let status = entry.get("status").and_then(Value::as_str).unwrap_or("unknown");
        if COUNTERS.contains(&status) {
            let current = counts.get(status).and_then(Value::as_i64).unwrap_or(0);
            counts.insert(status.into(), json!(current + 1));
        } else {
            let current = counts.get("unknown").and_then(Value::as_i64).unwrap_or(0);
            counts.insert("unknown".into(), json!(current + 1));
        }
    }
    Value::Object(counts)
}

fn aggregate_cases(cases: &[Value], join: &JoinResult) -> Value {
    let mut aggregated: BTreeMap<String, Map<String, Value>> = BTreeMap::new();
    let mut order: Vec<String> = Vec::new();
    for entry in &join.matched {
        let key = entry
            .get("key")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_string();
        let status = entry
            .get("status")
            .and_then(Value::as_str)
            .unwrap_or("unknown")
            .to_string();
        match aggregated.get_mut(&key) {
            None => {
                order.push(key.clone());
                let mut item = Map::new();
                item.insert("key".into(), json!(key));
                item.insert(
                    "title".into(),
                    json!(entry
                        .get("title")
                        .and_then(Value::as_str)
                        .unwrap_or(&key)),
                );
                item.insert("status".into(), json!(status));
                item.insert(
                    "durationMs".into(),
                    json!(entry.get("durationMs").and_then(Value::as_i64).unwrap_or(0)),
                );
                item.insert(
                    "matchedBy".into(),
                    json!(entry
                        .get("matchedBy")
                        .and_then(Value::as_str)
                        .unwrap_or("none")),
                );
                for field in ["message", "stdout", "trace"] {
                    item.insert(field.into(), entry.get(field).cloned().unwrap_or(Value::Null));
                }
                item.insert("steps".into(), json!([]));
                item.insert("attachments".into(), json!([]));
                aggregated.insert(key, item);
            }
            Some(current) => {
                let duration = current
                    .get("durationMs")
                    .and_then(Value::as_i64)
                    .unwrap_or(0)
                    + entry.get("durationMs").and_then(Value::as_i64).unwrap_or(0);
                current.insert("durationMs".into(), json!(duration));
                for field in ["message", "stdout", "trace"] {
                    if current.get(field).map(Value::is_null).unwrap_or(true) {
                        if let Some(value) = entry.get(field) {
                            current.insert(field.into(), value.clone());
                        }
                    }
                }
                let current_status = current
                    .get("status")
                    .and_then(Value::as_str)
                    .unwrap_or("unknown");
                if status_rank(&status) > status_rank(current_status) {
                    current.insert("status".into(), json!(status));
                }
            }
        }
    }

    let mut ordered: Vec<Map<String, Value>> = Vec::new();
    for case in cases {
        if let Some(key) = case.get("key").and_then(Value::as_str) {
            if let Some(item) = aggregated.remove(key) {
                ordered.push(item);
            }
        }
    }
    for key in order {
        if let Some(item) = aggregated.remove(&key) {
            ordered.push(item);
        }
    }
    Value::Array(ordered.into_iter().map(Value::Object).collect())
}

fn relative_posix(path: &Path, root: &Path) -> String {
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

fn to_posix(path: &Path) -> String {
    path.components()
        .map(|component| component.as_os_str().to_string_lossy())
        .collect::<Vec<_>>()
        .join("/")
}

fn new_run_id() -> String {
    let stamp = super::time::now_stamp_micros();
    // run-YYYYmmdd-HHMMSS-<4 hex> (the exact id shape the ledger validates).
    let seconds = stamp.get(..15).unwrap_or(&stamp);
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|duration| duration.subsec_nanos())
        .unwrap_or(0);
    let suffix = (nanos ^ std::process::id()) & 0xffff;
    format!("run-{seconds}-{suffix:04x}")
}

fn engine_dir(app_data: &Path, engine_id: &str) -> PathBuf {
    Ledger::new(app_data, engine_id).root().join(engine_id)
}

fn write_run(app_data: &Path, engine_id: &str, run_id: &str, run: &Value) -> Result<(), HostError> {
    let directory = engine_dir(app_data, engine_id);
    std::fs::create_dir_all(&directory).map_err(|error| {
        HostError::io(format!("无法创建账本目录：{}（{error}）", directory.display()))
    })?;
    let text = serde_json::to_string_pretty(run)
        .map_err(|error| HostError::io(format!("运行记录无法序列化：{error}")))?;
    atomic_write(&directory.join(format!("{run_id}.json")), format!("{text}\n").as_bytes())
        .map_err(|error| HostError::io(format!("写入运行记录失败：{error}")))
}

fn artifacts_info(
    app_data: &Path,
    engine_id: &str,
    run_id: &str,
    directory: &Path,
    spec: &super::manifest::ResultsSpec,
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

fn prune(app_data: &Path, engine_id: &str, max_runs: u64, max_bytes: u64) {
    let directory = engine_dir(app_data, engine_id);
    let Ok(reader) = std::fs::read_dir(&directory) else {
        return;
    };
    let mut runs: Vec<(String, String, u64, u64, PathBuf)> = Vec::new();
    for item in reader.filter_map(Result::ok) {
        let path = item.path();
        if !path.extension().map(|extension| extension == "json").unwrap_or(false) {
            continue;
        }
        let Ok(text) = std::fs::read_to_string(&path) else {
            continue;
        };
        let Ok(value) = serde_json::from_str::<Value>(&text) else {
            continue;
        };
        let id = value.get("id").and_then(Value::as_str).unwrap_or("").to_string();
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
    let mut total: u64 = runs.iter().map(|(_, _, size, artifacts, _)| size + artifacts).sum();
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
    Ledger::new(app_data, engine_id).root().join(engine_id).join(format!("{run_id}.json"))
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

fn copy_attachments(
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

fn copy_case_attachments(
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

// ---------------------------------------------------------------------------
// Live command runs (`run.start`, command mode)
// ---------------------------------------------------------------------------

use std::io::{BufRead, BufReader};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

const LOG_TAIL_LINES: usize = 2000;
const LOG_TAIL_CHARS: usize = 64 * 1024;
const ENV_WHITELIST: [&str; 15] = [
    "PATH",
    "PATHEXT",
    "COMSPEC",
    "SYSTEMROOT",
    "WINDIR",
    "SYSTEMDRIVE",
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
    "TZ",
];
const ENV_PREFIXES: [&str; 17] = [
    "PYTHON",
    "JAVA_HOME",
    "GO",
    "GIT_",
    "NODE_",
    "NPM_",
    "RUSTUP",
    "CARGO_",
    "MAVEN_",
    "GRADLE_",
    "http_proxy",
    "https_proxy",
    "no_proxy",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "PYTEST_",
];

struct Plan {
    argv: Vec<String>,
    cwd: PathBuf,
    results_dir: Option<PathBuf>,
    env: Vec<(String, String)>,
    raw_arg: Option<String>,
}

fn run_error(code: &str, message: impl Into<String>) -> HostError {
    HostError::new(code, message)
}

fn render(token: &str, values: &[(&str, &str)], field: &str) -> Result<String, HostError> {
    let mut out = String::with_capacity(token.len());
    let mut rest = token;
    while let Some(open) = rest.find('{') {
        out.push_str(&rest[..open]);
        let after = &rest[open + 1..];
        let Some(close) = after.find('}') else {
            return Err(run_error(
                "E_ENGINE_SCHEMA",
                format!("{field} 含有未闭合的占位符"),
            ));
        };
        let key = &after[..close];
        let Some((_, value)) = values.iter().find(|(name, _)| *name == key) else {
            return Err(run_error(
                "E_ENGINE_SCHEMA",
                format!("{field} 残留未知占位符 {{{key}}}"),
            ));
        };
        out.push_str(value);
        rest = &after[close + 1..];
    }
    if rest.contains('}') {
        return Err(run_error(
            "E_ENGINE_SCHEMA",
            format!("{field} 含有未闭合的占位符"),
        ));
    }
    out.push_str(rest);
    Ok(out)
}

fn relative_native(path: &Path, base: &Path) -> String {
    match path.strip_prefix(base) {
        Ok(relative) => {
            let value = to_posix(relative).replace('/', std::path::MAIN_SEPARATOR_STR);
            if value.is_empty() {
                ".".to_string()
            } else {
                value
            }
        }
        Err(_) => path.to_string_lossy().into_owned(),
    }
}

fn merged_env(runtime_env: &std::collections::BTreeMap<String, String>) -> Vec<(String, String)> {
    let mut merged: Vec<(String, String)> = Vec::new();
    for (key, value) in std::env::vars() {
        if keep_env(&key) {
            merged.push((key, value));
        }
    }
    for (key, value) in runtime_env {
        if key.eq_ignore_ascii_case("PATH") {
            if let Some(existing) = merged
                .iter_mut()
                .find(|(name, _)| name.eq_ignore_ascii_case("PATH"))
            {
                if !existing.1.is_empty() && !value.is_empty() {
                    existing.1.push(if cfg!(windows) { ';' } else { ':' });
                    existing.1.push_str(value);
                } else if existing.1.is_empty() {
                    existing.1 = value.clone();
                }
            } else {
                merged.push((key.clone(), value.clone()));
            }
        } else {
            merged.retain(|(name, _)| !name.eq_ignore_ascii_case(key));
            merged.push((key.clone(), value.clone()));
        }
    }
    merged
}

fn keep_env(key: &str) -> bool {
    let upper = key.to_ascii_uppercase();
    ENV_WHITELIST.contains(&upper.as_str())
        || ENV_PREFIXES
            .iter()
            .any(|prefix| upper.starts_with(prefix.to_ascii_uppercase().as_str()))
}

fn clean_results(directory: &Path, root: &Path) {
    let Ok(resolved) = canonicalize_lenient(directory) else {
        return;
    };
    if !resolved.starts_with(root) {
        return;
    }
    let _ = std::fs::remove_dir_all(&resolved);
}

pub(crate) fn pathext() -> Vec<String> {
    let raw = std::env::var("PATHEXT").unwrap_or_else(|_| ".COM;.EXE;.BAT;.CMD".to_string());
    raw.split(';')
        .map(|item| item.trim().to_string())
        .filter(|item| !item.is_empty())
        .collect()
}

fn resolve_executable(name: &str, cwd: &Path) -> Option<PathBuf> {
    if name.trim().is_empty() {
        return None;
    }
    let direct = Path::new(name);
    if direct.is_absolute() || name.contains('/') || name.contains('\\') {
        let candidate = if direct.is_absolute() {
            direct.to_path_buf()
        } else {
            cwd.join(direct)
        };
        if candidate.is_file() {
            return Some(canonicalize_lenient(&candidate).unwrap_or(candidate));
        }
    }
    let local = cwd.join(name);
    if local.is_file() {
        return Some(canonicalize_lenient(&local).unwrap_or(local));
    }
    #[cfg(windows)]
    {
        for suffix in pathext() {
            let candidate = cwd.join(format!("{name}{suffix}"));
            if candidate.is_file() {
                return Some(canonicalize_lenient(&candidate).unwrap_or(candidate));
            }
        }
    }
    let path = std::env::var_os("PATH")?;
    for directory in std::env::split_paths(&path) {
        let candidate = directory.join(name);
        if candidate.is_file() {
            return Some(canonicalize_lenient(&candidate).unwrap_or(candidate));
        }
        #[cfg(windows)]
        {
            for suffix in pathext() {
                let candidate = directory.join(format!("{name}{suffix}"));
                if candidate.is_file() {
                    return Some(canonicalize_lenient(&candidate).unwrap_or(candidate));
                }
            }
        }
    }
    None
}

fn quote_windows_arg(arg: &str) -> String {
    if arg.is_empty() {
        return "\"\"".to_string();
    }
    if !arg
        .chars()
        .any(|character| character.is_whitespace() || "\"&|<>^".contains(character))
    {
        return arg.to_string();
    }
    format!("\"{}\"", arg.replace('"', "\\\""))
}

fn reject_cmd_metachars(values: &[String]) -> Result<(), HostError> {
    let bad: Vec<char> = values
        .iter()
        .flat_map(|value| value.chars())
        .filter(|character| "&|<>^%\r\n".contains(*character))
        .collect();
    if bad.is_empty() {
        Ok(())
    } else {
        Err(run_error(
            "E_ENGINE_SCHEMA",
            format!("参数包含 Windows 命令元字符（{bad:?}），已拒绝"),
        ))
    }
}

/// Resolve `argv[0]` and wrap `.cmd/.bat` files in `cmd /d /s /c`.
/// Returns the raw command-line suffix needed when a batch wrapper is used.
fn resolve_command(
    argv: &mut Vec<String>,
    cwd: &Path,
    dynamic: &[String],
) -> Result<Option<String>, HostError> {
    let Some(first) = argv.first().cloned() else {
        return Ok(None);
    };
    let Some(resolved) = resolve_executable(&first, cwd) else {
        return Ok(None);
    };
    argv[0] = resolved.to_string_lossy().into_owned();
    #[cfg(not(windows))]
    {
        let _ = dynamic;
        return Ok(None);
    }
    #[cfg(windows)]
    {
        let extension = resolved
            .extension()
            .and_then(|extension| extension.to_str())
            .unwrap_or("")
            .to_ascii_lowercase();
        if extension != "cmd" && extension != "bat" {
            let _ = dynamic;
            return Ok(None);
        }
        reject_cmd_metachars(dynamic)?;
        let inner = argv
            .iter()
            .map(|item| quote_windows_arg(item))
            .collect::<Vec<_>>()
            .join(" ");
        let comspec = std::env::var("COMSPEC").unwrap_or_else(|_| "cmd.exe".to_string());
        *argv = vec![
            comspec,
            "/d".to_string(),
            "/s".to_string(),
            "/c".to_string(),
            inner.clone(),
        ];
        Ok(Some(format!("\"{inner}\"")))
    }
}

fn build_plan(
    manifest: &EngineManifest,
    project_root: &Path,
    python: &str,
    targets: &[String],
    filters: &Value,
    env_label: Option<&str>,
) -> Result<Plan, HostError> {
    let execution = &manifest.execution;
    if execution.mode != "command" {
        return Err(run_error(
            "E_UNSUPPORTED",
            format!("引擎执行模式为 {}，不能直接运行命令", execution.mode),
        ));
    }
    let root = canonicalize_lenient(project_root)
        .map_err(|error| HostError::io(format!("项目根无法解析：{error}")))?;
    let cwd = canonicalize_lenient(&root.join(&execution.cwd))
        .map_err(|_| run_error("E_OUTSIDE_ROOT", "execution.cwd 超出项目根"))?;
    if !cwd.starts_with(&root) {
        return Err(run_error("E_OUTSIDE_ROOT", "execution.cwd 超出项目根"));
    }
    let results_dir = execution
        .results
        .as_ref()
        .map(|spec| root.join(&spec.dir));
    if results_dir.is_none()
        && execution
            .argv
            .iter()
            .any(|item| item.contains("{resultsDir}"))
    {
        return Err(run_error(
            "E_ENGINE_SCHEMA",
            "execution.argv 使用了 {resultsDir}，但清单没有声明 execution.results",
        ));
    }
    let results_token = results_dir
        .as_ref()
        .map(|path| relative_native(path, &cwd))
        .unwrap_or_default();
    let root_token = root.to_string_lossy().into_owned();
    let base_values = [
        ("resultsDir", results_token.as_str()),
        ("projectRoot", root_token.as_str()),
        ("python", python),
    ];
    let mut argv: Vec<String> = execution
        .argv
        .iter()
        .map(|item| render(item, &base_values, "execution.argv"))
        .collect::<Result<_, _>>()?;
    let mut dynamic: Vec<String> = Vec::new();

    let mut selected: Vec<String> = targets
        .iter()
        .filter(|target| !target.is_empty())
        .cloned()
        .collect();
    if let Some(spec) = execution.targets.as_ref() {
        if selected.is_empty() {
            selected = spec.default.clone();
        }
        if !selected.is_empty() {
            if spec.mode == "file" {
                let mut resolved = Vec::new();
                for (index, target) in selected.iter().enumerate() {
                    if target.contains('\\')
                        || target.starts_with('/')
                        || target
                            .chars()
                            .nth(1)
                            .map(|character| character == ':')
                            .unwrap_or(false)
                    {
                        return Err(run_error(
                            "E_ENGINE_SCHEMA",
                            format!("targets[{index}] 必须是项目相对 POSIX 路径"),
                        ));
                    }
                    if target.split('/').any(|part| part == "..") {
                        return Err(run_error(
                            "E_OUTSIDE_ROOT",
                            format!("targets[{index}] 不能包含 .."),
                        ));
                    }
                    let absolute = canonicalize_lenient(&root.join(target)).map_err(|_| {
                        run_error("E_OUTSIDE_ROOT", format!("targets[{index}] 超出项目根"))
                    })?;
                    if !absolute.starts_with(&root) {
                        return Err(run_error(
                            "E_OUTSIDE_ROOT",
                            format!("targets[{index}] 超出项目根"),
                        ));
                    }
                    resolved.push(relative_native(&absolute, &cwd));
                }
                selected = resolved;
            } else {
                for (index, target) in selected.iter().enumerate() {
                    if target.trim().is_empty() {
                        return Err(run_error(
                            "E_ENGINE_SCHEMA",
                            format!("targets[{index}] 不能为空"),
                        ));
                    }
                }
            }
            let uses_single = spec.argv.iter().any(|item| item.contains("{target}"));
            let uses_plural = spec.argv.iter().any(|item| item.contains("{targets}"));
            if uses_single && uses_plural {
                return Err(run_error(
                    "E_ENGINE_SCHEMA",
                    "execution.targets.argv 不能同时使用 {target} 和 {targets}",
                ));
            }
            if uses_single {
                for target in &selected {
                    for item in &spec.argv {
                        argv.push(render(
                            item,
                            &[("target", target.as_str())],
                            "execution.targets.argv",
                        )?);
                    }
                }
            } else {
                let joined = selected.join(&spec.join);
                for item in &spec.argv {
                    argv.push(render(
                        item,
                        &[("targets", joined.as_str())],
                        "execution.targets.argv",
                    )?);
                }
            }
            dynamic.extend(selected.iter().cloned());
        }
    } else if !selected.is_empty() {
        return Err(run_error(
            "E_UNSUPPORTED",
            "引擎未声明 execution.targets，不能按目标运行",
        ));
    }

    let mut filter_values: Vec<(String, Vec<String>)> = Vec::new();
    if let Some(object) = filters.as_object() {
        for (name, value) in object {
            let values = match value {
                Value::String(text) => vec![text.clone()],
                Value::Array(items) => items
                    .iter()
                    .filter_map(Value::as_str)
                    .filter(|text| !text.is_empty())
                    .map(str::to_string)
                    .collect(),
                _ => Vec::new(),
            };
            filter_values.push((name.clone(), values));
        }
    }
    for (name, _) in &filter_values {
        if !execution.filters.iter().any(|filter| filter.name == *name) {
            return Err(run_error(
                "E_UNSUPPORTED_FILTER",
                format!("引擎不支持过滤器 {name}"),
            ));
        }
    }
    for filter in &execution.filters {
        let Some((_, values)) = filter_values.iter().find(|(name, _)| *name == filter.name) else {
            continue;
        };
        for single in values {
            dynamic.push(single.clone());
            for item in &filter.argv {
                argv.push(render(
                    item,
                    &[("value", single.as_str())],
                    &format!("execution.filters.{}", filter.name),
                )?);
            }
        }
    }
    if let Some(env_label) = env_label.filter(|label| !label.is_empty()) {
        dynamic.push(env_label.to_string());
        for item in &execution.env_argv {
            argv.push(render(
                item,
                &[("value", env_label)],
                "execution.env.argv",
            )?);
        }
    }
    if argv.is_empty() {
        return Err(run_error(
            "E_ENGINE_SCHEMA",
            "命令为空：清单声明的 argv 与目标组合后没有任何参数",
        ));
    }
    let raw_arg = resolve_command(&mut argv, &cwd, &dynamic)?;
    Ok(Plan {
        argv,
        cwd,
        results_dir,
        env: merged_env(&manifest.runtime.env),
        raw_arg,
    })
}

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
    cancel: Arc<AtomicBool>,
    lines: Arc<Mutex<std::collections::VecDeque<String>>>,
    line_count: Arc<AtomicUsize>,
    state: Mutex<JobState>,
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
            return self.start_adapter(
                params,
                targets,
                filters,
                env_label,
                label,
                timeout_sec,
            );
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
        let pid = child.id();
        let cancel = Arc::new(AtomicBool::new(false));
        let lines = Arc::new(Mutex::new(std::collections::VecDeque::new()));
        let line_count = Arc::new(AtomicUsize::new(0));
        let job = Arc::new(Job {
            run_id: run_id.clone(),
            started_at: started_at.clone(),
            label: label.clone(),
            pid,
            cancel: cancel.clone(),
            lines: lines.clone(),
            line_count: line_count.clone(),
            state: Mutex::new(JobState::Running),
        });
        if let Err(error) = self.install_job(&job) {
            kill_tree(pid);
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
        std::thread::spawn(move || inner.run(child, stdout, stderr, timeout_sec));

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
            return self.status(run_id).or_else(|_| {
                Err(run_error("E_RUN_NOT_FOUND", "运行不存在"))
            });
        };
        let running = matches!(
            &*job
                .state
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner()),
            JobState::Running
        );
        if !running {
            return self.status(run_id);
        }
        job.cancel.store(true, Ordering::SeqCst);
        if job.pid != 0 {
            kill_tree(job.pid);
        }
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
            return Err(run_error(
                "E_ENGINE_UNAVAILABLE",
                "没有可用的适配器进程",
            ));
        };
        self.ensure_idle()?;
        let run_id = new_run_id();
        let started_at = now_iso8601_ms();
        let job = Arc::new(Job {
            run_id: run_id.clone(),
            started_at: started_at.clone(),
            label: label.clone(),
            pid: 0,
            cancel: Arc::new(AtomicBool::new(false)),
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

    pub fn status(&self, run_id: &str) -> Result<Value, HostError> {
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
            let tail = tail_of(&job.lines, 80);
            let lines = job.line_count.load(Ordering::SeqCst);
            return Ok(match state {
                JobState::Running => json!({
                    "runId": run_id,
                    "state": "running",
                    "status": "running",
                    "startedAt": job.started_at,
                    "logTail": tail,
                    "logLines": lines,
                }),
                JobState::Finished(record) => {
                    let mut record = record;
                    record["logTail"] = Value::Array(tail);
                    record
                }
                JobState::Failed(message) => json!({
                    "runId": run_id,
                    "state": "failed",
                    "status": "failed",
                    "startedAt": job.started_at,
                    "message": message,
                    "logTail": tail,
                }),
            });
        }
        run_status(&self.app_data, &self.manifest.id, run_id)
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
                    "chars": text.chars().count(),
                })
            })
            .unwrap_or_else(|| {
                run_log(&self.app_data, &self.manifest.id, run_id).unwrap_or(json!({
                    "runId": run_id,
                    "text": "",
                    "path": Value::Null,
                    "lines": 0,
                    "chars": 0,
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

        let finished = Arc::new(Mutex::new(false));
        let outcome = Arc::new(Mutex::new(None::<Value>));
        let sink_finished = finished.clone();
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
                *sink_finished
                    .lock()
                    .unwrap_or_else(|poisoned| poisoned.into_inner()) = true;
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
        loop {
            let done = *finished
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner());
            if done {
                break;
            }
            if self.job.cancel.load(Ordering::SeqCst) && !cancel_sent {
                cancel_sent = true;
                let _ = client.call("run.cancel", json!({ "runId": self.run_id }));
            }
            if Instant::now() >= deadline {
                break;
            }
            std::thread::sleep(Duration::from_millis(20));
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
        let state = match outcome.get("state").and_then(Value::as_str).unwrap_or("failed") {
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
            "passed", "failed", "skipped", "broken", "error", "unknown", "unmatched",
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
            .map(|items| items.iter().filter(|item| item.is_object()).cloned().collect())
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
            json!(outcome.get("durationMs").and_then(Value::as_u64).unwrap_or(0)),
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
            prune(&self.app_data, &self.manifest.id, 50, 2 * 1024 * 1024 * 1024);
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
    ) {
        let readers = read_lines(stdout, self.job.lines.clone(), self.job.line_count.clone())
            .into_iter()
            .chain(read_lines(
                stderr,
                self.job.lines.clone(),
                self.job.line_count.clone(),
            ))
            .collect::<Vec<_>>();

        let started = Instant::now();
        let deadline = Duration::from_secs(timeout_sec);
        let mut canceled = false;
        let mut timed_out = false;
        let exit_code = loop {
            if self.job.cancel.load(Ordering::SeqCst) {
                canceled = true;
                kill_tree(self.job.pid);
            }
            match child.try_wait() {
                Ok(Some(status)) => break status.code(),
                Ok(None) => {}
                Err(_) => break None,
            }
            if !canceled && started.elapsed() >= deadline {
                timed_out = true;
                kill_tree(self.job.pid);
            }
            std::thread::sleep(Duration::from_millis(20));
        };
        let _ = child.wait();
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
                .unwrap_or_else(|| {
                    vec!["key".into(), "resultKeys".into(), "title".into()]
                });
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
                if let Some(log) = write_run_log(&self.app_data, &self.manifest.id, &self.run_id, &tail_text)
                {
                    record["log"] = json!(log);
                }
            }
            let spec = self.manifest.execution.results.as_ref();
            if let Some(spec) = spec {
                if let Some(dir) = self.results_dir.as_ref() {
                    if let Some(info) = artifacts_info(
                        &self.app_data,
                        &self.manifest.id,
                        &self.run_id,
                        &dir,
                        spec,
                    ) {
                        record["artifacts"] = info;
                    }
                }
            }
            let status = ui_status(&record);
            record["status"] = json!(status);
            write_run(
                &self.app_data,
                &self.manifest.id,
                &self.run_id,
                &record,
            )?;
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
            let mut lines = lines.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
            if lines.len() == LOG_TAIL_LINES {
                lines.pop_front();
            }
            lines.push_back(line);
        }
    }))
}

fn tail_of(lines: &Arc<Mutex<std::collections::VecDeque<String>>>, limit: usize) -> Vec<Value> {
    let lines = lines.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    lines
        .iter()
        .rev()
        .take(limit)
        .rev()
        .map(|line| json!(line))
        .collect()
}

fn tail_text(lines: &Arc<Mutex<std::collections::VecDeque<String>>>) -> String {
    let lines = lines.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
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

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    fn temp_dir(label: &str) -> PathBuf {
        static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let path = std::env::temp_dir().join(format!(
            "autotest-host-run-{label}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, std::sync::atomic::Ordering::SeqCst)
        ));
        std::fs::create_dir_all(&path).expect("temp dir");
        path
    }

    fn manifest() -> EngineManifest {
        crate::manifest::parse_manifest_text(
            r#"schemaVersion: 2
id: "run-demo"
kind: "installed"
protocol: "2.1"
language: { id: "python", extensions: [".py"] }
runtime: { kind: "python" }
execution:
  mode: "command"
  argv: ["{python}", "-m", "pytest"]
  results:
    format: "junit"
    dir: ".autotest/results"
authoring:
  roots:
    - rootKind: "testCase"
"#,
            Path::new("autotest.engine.yaml"),
        )
        .expect("manifest")
    }

    const JUNIT: &str = r#"<?xml version="1.0" encoding="UTF-8"?>
<testsuites>
  <testsuite name="suite">
    <testcase classname="pkg.user" name="TestCreateUser" time="0.01">
      <system-out>hello</system-out>
    </testcase>
    <testcase classname="pkg.user" name="TestListUsers" time="0.02">
      <failure message="boom">trace</failure>
    </testcase>
    <testcase classname="pkg.order" name="TestCreateOrder" time="0.03">
      <skipped message="later"/>
    </testcase>
  </testsuite>
</testsuites>
"#;

    #[test]
    fn parses_statuses_durations_and_output() {
        let directory = temp_dir("parse");
        std::fs::write(directory.join("junit.xml"), JUNIT).expect("junit");
        let entries = parse_junit(&directory).expect("parse");
        assert_eq!(entries.len(), 3);
        assert_eq!(entries[0]["status"], "passed");
        assert_eq!(entries[0]["durationMs"], 10);
        assert_eq!(entries[0]["stdout"], "hello");
        assert_eq!(entries[1]["status"], "failed");
        assert_eq!(entries[1]["message"], "boom");
        assert_eq!(entries[1]["details"], "trace");
        assert_eq!(entries[2]["status"], "skipped");
        assert_eq!(entries[2]["resultKeys"][0], "junit:pkg.order#TestCreateOrder");
        let _ = std::fs::remove_dir_all(&directory);
    }

    #[test]
    fn rejects_mismatched_xml_tags() {
        let directory = temp_dir("bad-xml");
        std::fs::write(
            directory.join("junit.xml"),
            "<testsuite><testcase name=\"x\"></testsuite>",
        )
        .expect("junit");
        let error = parse_junit(&directory).expect_err("mismatched tags");
        assert_eq!(error.code, "E_RESULTS");
        let _ = std::fs::remove_dir_all(&directory);
    }

    #[test]
    fn joins_by_key_alias_and_title() {
        let cases = vec![
            json!({
                "key": "pkg.user.TestCreateUser",
                "title": "test create user",
                "locator": { "uri": "pkg/user_test.py" },
                "resultKeys": ["junit:pkg.user#TestCreateUser"],
            }),
            json!({
                "key": "pkg.user.TestListUsers",
                "title": "TestListUsers",
                "locator": { "uri": "pkg/user_test.py" },
                "resultKeys": [],
            }),
        ];
        let entries = vec![
            json!({
                "resultKeys": ["junit:pkg.user#TestCreateUser"],
                "title": "TestCreateUser",
                "file": "pkg/user_test.py",
                "status": "passed",
                "durationMs": 10,
            }),
            json!({
                "resultKeys": [],
                "title": "TestListUsers[1]",
                "file": "pkg/user_test.py",
                "status": "failed",
                "durationMs": 20,
            }),
            json!({
                "resultKeys": ["junit:other#Nope"],
                "title": "Nope",
                "status": "passed",
                "durationMs": 1,
            }),
        ];
        let join = join_results(&cases, &entries, &["key".into(), "resultKeys".into(), "title".into()]);
        assert_eq!(join.matched.len(), 2);
        assert_eq!(join.unmatched.len(), 1);
        assert_eq!(join.matched[0]["matchedBy"], "alias");
        assert_eq!(join.matched[1]["matchedBy"], "heuristic");
        let counts = results_counts(&entries, &join);
        assert_eq!(counts["total"], 3);
        assert_eq!(counts["passed"], 1);
        assert_eq!(counts["failed"], 1);
        assert_eq!(counts["unmatched"], 1);
    }

    #[test]
    fn imports_a_results_directory_into_the_ledger() {
        let base = temp_dir("import");
        let project = base.join("project");
        let app_data = base.join("appdata");
        let results = project.join(".autotest").join("results");
        std::fs::create_dir_all(&results).expect("results dir");
        std::fs::write(results.join("junit.xml"), JUNIT).expect("junit");

        let manifest = manifest();
        let run = import_results(
            &manifest,
            &project,
            &[],
            &app_data,
            &results,
            "nightly",
        )
        .expect("import");
        assert_eq!(run["source"], "import");
        assert_eq!(run["mode"], "import");
        assert_eq!(run["status"], "passed");
        assert_eq!(run["importedFrom"], ".autotest/results");
        assert_eq!(run["results"]["format"], "junit");
        assert_eq!(run["counts"]["total"], 3);
        assert_eq!(run["counts"]["unmatched"], 3);
        assert_eq!(run["artifacts"]["mode"], "copy");
        assert_eq!(run["artifacts"]["files"], 1);

        let run_id = run["id"].as_str().expect("run id");
        assert!(run_record_path(&app_data, "run-demo", run_id).is_file());
        let index = Ledger::new(&app_data, "run-demo").index(50, None);
        assert_eq!(index["index"]["runs"].as_array().map(Vec::len), Some(1));
        assert_eq!(index["index"]["runs"][0]["label"], "nightly");
        let status = run_status(&app_data, "run-demo", run_id).expect("status");
        assert_eq!(status["status"], "passed");
        assert_eq!(status["logTail"], json!([]));
        let log = run_log(&app_data, "run-demo", run_id).expect("log");
        assert_eq!(log["text"], "");
        assert_eq!(log["lines"], 0);
        let attachment =
            run_attachment(&app_data, "run-demo", run_id, "results/junit.xml").expect("attachment");
        assert_eq!(attachment["mime"], "text/xml");
        let encoded = attachment["base64"].as_str().expect("base64");
        assert!(encoded.starts_with("PD94bWw"));
        let traversal = run_attachment(&app_data, "run-demo", run_id, "../x");
        assert_eq!(traversal.expect_err("traversal").code, "E_OUTSIDE_ROOT");
        let missing = run_attachment(&app_data, "run-demo", run_id, "results/nope.png");
        assert_eq!(missing.expect_err("missing").code, "E_NOT_FOUND");
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn an_empty_results_directory_is_a_successful_import() {
        let base = temp_dir("empty");
        let project = base.join("project");
        let results = project.join(".autotest").join("results");
        std::fs::create_dir_all(&results).expect("results dir");
        let run = import_results(
            &manifest(),
            &project,
            &[],
            &base.join("appdata"),
            &results,
            "",
        )
        .expect("import");
        assert_eq!(run["counts"]["total"], 0);
        assert_eq!(run["cases"], json!([]));
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn a_missing_results_directory_is_a_successful_empty_import() {
        let base = temp_dir("missing");
        let project = base.join("project");
        std::fs::create_dir_all(&project).expect("project");
        let run = import_results(
            &manifest(),
            &project,
            &[],
            &base.join("appdata"),
            &project.join(".autotest").join("does-not-exist"),
            "",
        )
        .expect("missing import");
        assert_eq!(run["counts"]["total"], 0);
        assert!(run.get("artifacts").is_none());
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn import_rejects_a_non_junit_format() {
        let mut manifest = manifest();
        manifest
            .execution
            .results
            .as_mut()
            .expect("results")
            .format = "allure".to_string();
        let base = temp_dir("format");
        let error = import_results(
            &manifest,
            &base,
            &[],
            &base.join("appdata"),
            &base,
            "",
        )
        .expect_err("non-junit");
        assert_eq!(error.code, "E_UNSUPPORTED");
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn env_whitelist_matches_prefixes_case_insensitively() {
        assert!(keep_env("HTTP_PROXY"));
        assert!(keep_env("http_proxy"));
        assert!(keep_env("PATH"));
        assert!(keep_env("pythonpath"));
        assert!(!keep_env("SECRET_TOKEN"));
    }

    #[test]
    fn set_cases_replaces_the_catalog_snapshot() {
        let base = temp_dir("cases");
        let service = RunService::new(
            base.join("project"),
            base.join("appdata"),
            manifest(),
            "python".into(),
            Vec::new(),
            None,
            None,
        );
        assert!(service.cases_snapshot().is_empty());
        service.set_cases(vec![json!({ "key": "pkg#new" })]);
        assert_eq!(service.cases_snapshot()[0]["key"], "pkg#new");
        let _ = std::fs::remove_dir_all(&base);
    }

    #[cfg(windows)]
    #[test]
    fn runs_a_windows_batch_file_through_cmd() {
        let base = temp_dir("cmd");
        let project = base.join("project");
        std::fs::create_dir_all(&project).expect("project");
        std::fs::write(
            project.join("script.py"),
            r#"import pathlib
d = pathlib.Path(".autotest/results")
d.mkdir(parents=True, exist_ok=True)
(d / "junit.xml").write_text('<testsuite tests="1"><testcase classname="pkg" name="cmd" time="0.01"/></testsuite>')
print("from batch")
"#,
        )
        .expect("script");
        std::fs::write(project.join("run.cmd"), "@echo off\r\npython script.py\r\n")
            .expect("batch");
        let text = r#"schemaVersion: 2
id: "cmd-demo"
kind: "installed"
protocol: "2.1"
language: { id: "python", extensions: [".py"] }
runtime: { kind: "python" }
execution:
  mode: "command"
  argv: ["run.cmd"]
  results:
    format: "junit"
    dir: ".autotest/results"
authoring:
  roots:
    - rootKind: "testCase"
"#;
        let manifest =
            crate::manifest::parse_manifest_text(text, Path::new("autotest.engine.yaml"))
                .expect("manifest");
        let service = RunService::new(
            project,
            base.join("appdata"),
            manifest,
            "python".into(),
            Vec::new(),
            None,
            None,
        );
        let started = service
            .start(&json!({ "label": "cmd", "timeoutSec": 10 }))
            .expect("start");
        let run_id = started["runId"].as_str().expect("run id");
        let status = wait_for(&service, run_id);
        assert_eq!(status["state"], "succeeded", "{status}");
        assert_eq!(status["counts"]["total"], 1);
        let command = status["command"].as_array().expect("command");
        assert_eq!(command[1], "/d");
        assert_eq!(command[2], "/s");
        assert_eq!(command[3], "/c");
        let _ = std::fs::remove_dir_all(&base);
    }

    fn live_manifest(script: &str) -> EngineManifest {
        let text = format!(
            r#"schemaVersion: 2
id: "run-demo"
kind: "installed"
protocol: "2.1"
language: {{ id: "python", extensions: [".py"] }}
runtime: {{ kind: "python" }}
execution:
  mode: "command"
  argv:
    - "{{python}}"
    - "-c"
    - |
{script}
  results:
    format: "junit"
    dir: ".autotest/results"
authoring:
  roots:
    - rootKind: "testCase"
"#
        );
        crate::manifest::parse_manifest_text(&text, Path::new("autotest.engine.yaml"))
            .expect("live manifest")
    }

    fn wait_for(service: &RunService, run_id: &str) -> Value {
        for _ in 0..200 {
            let status = service.status(run_id).expect("status");
            if status["state"] != json!("running") {
                return status;
            }
            std::thread::sleep(Duration::from_millis(50));
        }
        panic!("run did not finish");
    }

    #[test]
    fn starts_a_command_and_writes_a_live_run() {
        let base = temp_dir("live");
        let project = base.join("project");
        std::fs::create_dir_all(&project).expect("project");
        let script = r#"      import pathlib
      d = pathlib.Path(".autotest/results")
      d.mkdir(parents=True, exist_ok=True)
      (d / "junit.xml").write_text('<testsuite tests="1"><testcase classname="pkg.user" name="TestLive" time="0.02"/></testsuite>')
      print("hello from run")"#;
        let events: Arc<Mutex<Vec<Value>>> = Arc::new(Mutex::new(Vec::new()));
        let sink_events = events.clone();
        let sink: EventSink = Some(Arc::new(move |event: &str, payload: Value| {
            sink_events
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner())
                .push(json!({ "event": event, "payload": payload }));
        }));
        let service = RunService::new(
            project,
            base.join("appdata"),
            live_manifest(script),
            "python".into(),
            vec![json!({
                "key": "pkg.user#TestLive",
                "title": "TestLive",
                "locator": { "uri": "pkg/user_test.py" },
                "resultKeys": ["junit:pkg.user#TestLive"],
            })],
            sink,
            None,
        );
        let started = service
            .start(&json!({ "label": "live", "env": "dev" }))
            .expect("start");
        let run_id = started["runId"].as_str().expect("run id");
        assert_eq!(started["state"], "running");
        let status = wait_for(&service, run_id);
        assert_eq!(status["state"], "succeeded", "{status}");
        assert_eq!(status["status"], "passed");
        assert_eq!(status["counts"]["total"], 1);
        assert_eq!(status["env"], "dev");
        assert_eq!(status["cases"][0]["key"], "pkg.user#TestLive");
        let tail = status["logTail"].as_array().expect("log tail");
        assert!(tail.iter().any(|line| line == "hello from run"));
        let log = service.log(run_id);
        assert!(log["text"].as_str().unwrap().contains("hello from run"));
        assert_eq!(log["lines"], 1);
        let index = Ledger::new(&base.join("appdata"), "run-demo").index(50, None);
        assert_eq!(index["index"]["runs"].as_array().map(Vec::len), Some(1));
        let events = events.lock().unwrap();
        assert!(events.iter().any(|event| event["event"] == "run.finished"));
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn a_second_start_is_busy_and_cancel_stops_the_run() {
        let base = temp_dir("cancel");
        let project = base.join("project");
        std::fs::create_dir_all(&project).expect("project");
        let script = "      import time\n      time.sleep(30)";
        let service = RunService::new(
            project,
            base.join("appdata"),
            live_manifest(script),
            "python".into(),
            Vec::new(),
            None,
            None,
        );
        let started = service.start(&json!({})).expect("start");
        let run_id = started["runId"].as_str().expect("run id");
        let busy = service.start(&json!({})).expect_err("busy");
        assert_eq!(busy.code, "E_RUN_BUSY");
        std::thread::sleep(Duration::from_millis(300));
        let canceled = service.cancel(run_id).expect("cancel");
        assert_eq!(canceled["state"], "canceling");
        let status = wait_for(&service, run_id);
        assert_eq!(status["state"], "canceled", "{status}");
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn adapter_mode_runs_through_the_analyzer_process() {
        let fake = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("..")
            .join("sidecar")
            .join("conformance")
            .join("fake_adapter.py");
        if !fake.is_file() {
            eprintln!("skip: fake_adapter.py unavailable");
            return;
        }
        let fake = fake.to_string_lossy().replace('\\', "/");
        let text = format!(
            r#"schemaVersion: 2
id: "adapter-demo"
kind: "installed"
protocol: "2.1"
language: {{ id: "python", extensions: [".py"] }}
runtime: {{ kind: "python" }}
analysis:
  adapter:
    command: ["{{python}}", "{fake}"]
  provides: ["cases", "data"]
  schema: 1
execution:
  mode: "adapter"
  cwd: "."
authoring:
  roots:
    - rootKind: "testCase"
"#
        );
        let manifest = crate::manifest::parse_manifest_text(
            &text,
            Path::new("autotest.engine.yaml"),
        )
        .expect("adapter manifest");
        let base = temp_dir("adapter");
        let project = base.join("project");
        std::fs::create_dir_all(&project).expect("project");
        std::fs::write(project.join("note.txt"), "adapter note").expect("note");
        let supervisor = crate::supervisor::AdapterSupervisor::default();
        let service = RunService::new(
            project,
            base.join("appdata"),
            manifest,
            "python".into(),
            Vec::new(),
            None,
            Some(supervisor.clone()),
        );
        let started = service
            .start(&json!({ "targets": [], "label": "adapter", "timeoutSec": 2 }))
            .expect("adapter start");
        let run_id = started["runId"].as_str().expect("run id");
        let status = wait_for(&service, run_id);
        assert_eq!(status["state"], "succeeded", "{status}");
        assert_eq!(status["mode"], "adapter");
        assert_eq!(status["counts"]["total"], 1);
        assert_eq!(status["cases"][0]["key"], "pkg/user.TestCreateUser");
        assert_eq!(status["attachments"][0]["path"], "attachments/note.txt");
        assert_eq!(
            status["cases"][0]["attachments"][0]["path"],
            "attachments/case.txt"
        );
        assert_eq!(
            status["cases"][0]["steps"][0]["attachments"][0]["path"],
            "attachments/body.json"
        );
        let attachment = crate::run::run_attachment(
            &base.join("appdata"),
            "adapter-demo",
            run_id,
            "attachments/note.txt",
        )
        .expect("adapter attachment");
        assert_eq!(attachment["mime"], "text/plain");
        let tail = status["logTail"].as_array().expect("log tail");
        assert!(tail.iter().any(|line| line == "adapter log"));
        let index = Ledger::new(&base.join("appdata"), "adapter-demo").index(50, None);
        assert_eq!(index["index"]["runs"].as_array().map(Vec::len), Some(1));
        supervisor.shutdown();
        let _ = std::fs::remove_dir_all(&base);
    }
}
