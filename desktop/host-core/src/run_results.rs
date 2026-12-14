//! JUnit parsing, catalog join and `run.import`.

use std::collections::{BTreeMap, HashMap};
use std::path::{Path, PathBuf};

use serde_json::{json, Map, Value};

use super::run_storage::{artifacts_info, new_run_id, prune, relative_posix, write_run};
use crate::error::HostError;
use crate::manifest::EngineManifest;
use crate::paths::canonicalize_lenient;
use crate::time::now_iso8601_ms;

pub const MAX_FILES: usize = 500;
pub const MAX_CASES: usize = 20_000;
pub const MAX_FILE_BYTES: u64 = 64 * 1024 * 1024;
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

// ---------------------------------------------------------------------------
// Join
// ---------------------------------------------------------------------------

pub(crate) struct JoinResult {
    pub(crate) matched: Vec<Value>,
    pub(crate) unmatched: Vec<Value>,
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

pub(crate) fn join_results(cases: &[Value], entries: &[Value], order: &[String]) -> JoinResult {
    let allowed: std::collections::HashSet<&str> = order.iter().map(String::as_str).collect();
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
                    // A title heuristic is a guess. Only use it when it points
                    // at exactly one case; duplicate titles become unmatched
                    // instead of being attributed to whichever came first.
                    if candidates.len() == 1 {
                        case = candidates.first().copied();
                        matched_by = "heuristic";
                    }
                }
            }
        }
        match case {
            None => unmatched.push(unmatched_entry(entry)),
            Some(case) => {
                let case_key = case.get("key").and_then(Value::as_str).unwrap_or("");
                let status = entry
                    .get("status")
                    .and_then(Value::as_str)
                    .unwrap_or("unknown");
                let status = if STATUSES.contains(&status) {
                    status
                } else {
                    "unknown"
                };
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
    value.insert(
        "resultKeys".into(),
        entry.get("resultKeys").cloned().unwrap_or(json!([])),
    );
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
        json!(entry
            .get("status")
            .and_then(Value::as_str)
            .unwrap_or("unknown")),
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

pub(crate) fn results_counts(entries: &[Value], join: &JoinResult) -> Value {
    let mut counts = Map::new();
    counts.insert("total".into(), json!(entries.len()));
    for name in COUNTERS {
        counts.insert(name.into(), json!(0));
    }
    counts.insert("unmatched".into(), json!(join.unmatched.len()));
    for entry in &join.matched {
        let status = entry
            .get("status")
            .and_then(Value::as_str)
            .unwrap_or("unknown");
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

pub(crate) fn aggregate_cases(cases: &[Value], join: &JoinResult) -> Value {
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
                    json!(entry.get("title").and_then(Value::as_str).unwrap_or(&key)),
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
                    item.insert(
                        field.into(),
                        entry.get(field).cloned().unwrap_or(Value::Null),
                    );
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
