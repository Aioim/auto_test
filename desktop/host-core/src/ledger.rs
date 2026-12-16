//! Run ledger: the read side of the run history the Python host writes.
//!
//! Layout, mirrored from `sidecar/autotest_core/ledger/store.py`::
//!
//! ```text
//! <appData>/runs/<engineId>/<runId>.json
//! <appData>/runs/<engineId>/artifacts/<runId>/...
//! ```
//!
//! One JSON file per run keeps the read path append-safe, and the run center
//! never reads an adapter's own result store. **This module never writes**: the
//! Python host is still the only writer (append, retention, artifact copies),
//! so nothing here creates the ledger directory, a run file or an artifact.
//!
//! [`Ledger::index`] mirrors `results/index.py::build_index`, the single
//! producer of the `workspace.runs` / `run.history` document, so the WebView
//! sees the same shape and the same (Chinese) empty-history note from either
//! host. Records are re-validated on every read: a corrupt or schema-invalid
//! file is skipped instead of hiding the rest of the history.

use std::collections::{BTreeMap, HashSet};
use std::path::{Path, PathBuf};

use serde_json::{json, Map, Value};

use super::error::HostError;
use super::time::now_iso8601_ms;

/// `limit` default of `workspace.runs` / `run.history` (RPC layer validates it).
pub const DEFAULT_LIMIT: usize = 50;
/// `limit` upper bound of `workspace.runs` / `run.history`.
pub const MAX_LIMIT: usize = 200;
/// `index.source.gapSeconds`: the ledger does not aggregate result files, but
/// the run-center document keeps the field (and its value) stable.
pub const GAP_SECONDS: u64 = 600;

/// The empty-history note; part of the run center's contract.
const EMPTY_NOTE: &str = "还没有运行记录；运行一次后这里会持续累积。";
/// Fallback label of a run without `label`.
const DEFAULT_LABEL: &str = "运行";
/// Suite name for cases without a `file` part in their key.
const UNGROUPED: &str = "未分组";
/// Directory name under the app-data directory.
const RUNS_DIR: &str = "runs";
/// `_RUN_ID_RE = ^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$`
const RUN_ID_MAX_LEN: usize = 128;
/// `_ENGINE_ID_RE = ^[a-z0-9][a-z0-9._-]{1,63}$`
const ENGINE_ID_MAX_LEN: usize = 64;
/// `_run_steps` gives up below this depth (libtest/Allure step trees are shallow).
const MAX_STEP_DEPTH: usize = 10;
/// Guards [`tree_size`] against a symlink cycle, which Python's `rglob` would
/// follow until the OS refuses.
const MAX_TREE_DEPTH: usize = 64;
const IMAGE_SUFFIXES: [&str; 7] = [".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"];
const SOURCES: [&str; 3] = ["live", "import", "manual"];
const STATES: [&str; 5] = ["running", "succeeded", "failed", "canceled", "crashed"];
const STATUSES: [&str; 6] = ["passed", "failed", "skipped", "broken", "error", "unknown"];
const COUNTERS: [&str; 8] = [
    "total",
    "passed",
    "failed",
    "skipped",
    "broken",
    "error",
    "unknown",
    "unmatched",
];

/// A read-only view of one engine's run ledger.
///
/// `engine_id` is the engine namespace for the run ledger (`None` when no engine
/// is attached, or when the caller passes an empty string): an unscoped ledger
/// reads every engine directory, exactly like `build_index(..., None)`, so
/// imported runs still show up. An id that does not match the engine pattern
/// also degrades to an unscoped read, because [`Ledger::new`] cannot fail; the
/// explicit [`Ledger::list`] still rejects it with `E_SCHEMA`.
#[derive(Debug, Clone)]
pub struct Ledger {
    root: PathBuf,
    engine_id: Option<String>,
}

impl Ledger {
    /// Open the ledger under `<app_data>/runs` (never creates it).
    pub fn new(app_data: impl Into<PathBuf>, engine_id: impl Into<String>) -> Self {
        let engine_id = engine_id.into();
        Self {
            root: app_data.into().join(RUNS_DIR),
            engine_id: (!engine_id.is_empty()).then_some(engine_id),
        }
    }

    /// `<appData>/runs` (`ledger.root` in Python).
    pub fn root(&self) -> &Path {
        &self.root
    }

    /// The engine this ledger is scoped to, if any.
    pub fn engine_id(&self) -> Option<&str> {
        self.engine_id.as_deref()
    }

    /// `<appData>/runs/<engineId>/<runId>.json`.
    pub fn run_path(&self, engine_id: &str, run_id: &str) -> Result<PathBuf, HostError> {
        check_run_id(run_id)?;
        Ok(self.engine_dir(engine_id)?.join(format!("{run_id}.json")))
    }

    /// One validated run (`E_RUN_NOT_FOUND` when the file is missing).
    pub fn get(&self, engine_id: &str, run_id: &str) -> Result<Value, HostError> {
        let path = self.run_path(engine_id, run_id)?;
        let text = match std::fs::read_to_string(&path) {
            Ok(text) => text,
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
                return Err(ledger_error(
                    "E_RUN_NOT_FOUND",
                    format!("运行不存在：{run_id}"),
                ));
            }
            Err(error) => {
                return Err(ledger_error(
                    "E_SCHEMA",
                    format!("运行记录无法读取：{error}"),
                ));
            }
        };
        let data: Value = serde_json::from_str(&text)
            .map_err(|error| ledger_error("E_SCHEMA", format!("运行记录无法读取：{error}")))?;
        validate_run(data)
    }

    /// Runs of one engine, newest first, `offset`/`limit` applied after the sort.
    pub fn list(
        &self,
        engine_id: &str,
        limit: usize,
        offset: usize,
    ) -> Result<Vec<Value>, HostError> {
        let directory = self.engine_dir(engine_id)?;
        Ok(slice_runs(read_runs(&directory), limit, offset))
    }

    /// Newest run of one engine, or `None` when it has no readable run.
    pub fn latest(&self, engine_id: &str) -> Result<Option<Value>, HostError> {
        Ok(self.list(engine_id, 1, 0)?.into_iter().next())
    }

    /// One run without knowing its engine (used by `run.status` / `run.log`).
    ///
    /// Engine directories are visited in sorted order instead of the sidecar's
    /// arbitrary `iterdir()` order; the first matching file wins and an
    /// unreadable or invalid first match returns `None`, like Python.
    pub fn find(&self, run_id: &str) -> Option<Value> {
        check_run_id(run_id).ok()?;
        for directory in self.engine_directories() {
            let path = directory.join(format!("{run_id}.json"));
            if !path.is_file() {
                continue;
            }
            let text = std::fs::read_to_string(&path).ok()?;
            let data: Value = serde_json::from_str(&text).ok()?;
            return validate_run(data).ok();
        }
        None
    }

    /// Every engine's runs, newest first (`offset`/`limit` after the sort).
    pub fn history(&self, limit: usize, offset: usize) -> Vec<Value> {
        let mut runs = Vec::new();
        for directory in self.engine_directories() {
            runs.extend(read_runs(&directory));
        }
        sort_runs(&mut runs);
        slice_runs(runs, limit, offset)
    }

    /// Ledger disk usage for the run center / retention display.
    ///
    /// Scoped to this ledger's engine; an unscoped ledger reports the whole
    /// ledger (`engineId` is then `null`). Mirrors `RunLedger.stats(engine_id)`.
    pub fn stats(&self) -> Value {
        let directories = match self.engine_scope() {
            Some(engine_id) => {
                let directory = self.root.join(engine_id);
                if directory.is_dir() {
                    vec![directory]
                } else {
                    Vec::new()
                }
            }
            None => self.engine_directories(),
        };
        let mut runs: u64 = 0;
        let mut json_bytes: u64 = 0;
        let mut artifact_bytes: u64 = 0;
        for directory in directories {
            if let Ok(entries) = std::fs::read_dir(&directory) {
                for entry in entries.filter_map(Result::ok) {
                    let path = entry.path();
                    // Python counts every `*.json` entry, even an unreadable or
                    // invalid one: stats measures disk usage, not runs.
                    if !is_json_path(&path) {
                        continue;
                    }
                    if let Ok(metadata) = std::fs::metadata(&path) {
                        json_bytes += metadata.len();
                        runs += 1;
                    }
                }
            }
            artifact_bytes += tree_size(&directory.join("artifacts"));
        }
        json!({
            "engineId": self.engine_scope(),
            "runs": runs,
            "jsonBytes": json_bytes,
            "artifactBytes": artifact_bytes,
            "bytes": json_bytes + artifact_bytes,
        })
    }

    /// The `workspace.runs` / `run.history` document (see `build_index`).
    ///
    /// `since == version` returns the short "unchanged" document instead of the
    /// same payload again. This is a pure read: nothing is created or cached.
    pub fn index(&self, limit: usize, since: Option<&str>) -> Value {
        let runs = match self.engine_scope() {
            Some(engine_id) => self.list(engine_id, limit, 0).unwrap_or_default(),
            None => self.history(limit, 0),
        };
        build_index(&self.root, runs, limit, since)
    }

    fn engine_scope(&self) -> Option<&str> {
        self.engine_id
            .as_deref()
            .filter(|engine_id| is_engine_id(engine_id))
    }

    fn engine_dir(&self, engine_id: &str) -> Result<PathBuf, HostError> {
        check_engine_id(engine_id)?;
        Ok(self.root.join(engine_id))
    }

    /// Existing `<appData>/runs/<valid-engine-id>/` directories, sorted.
    fn engine_directories(&self) -> Vec<PathBuf> {
        let Ok(entries) = std::fs::read_dir(&self.root) else {
            return Vec::new();
        };
        let mut directories: Vec<PathBuf> = entries
            .filter_map(Result::ok)
            .map(|entry| entry.path())
            .filter(|path| {
                path.is_dir()
                    && path
                        .file_name()
                        .and_then(|name| name.to_str())
                        .is_some_and(is_engine_id)
            })
            .collect();
        directories.sort();
        directories
    }
}

// ---------------------------------------------------------------------------
// The run-center document (`results/index.py::build_index`)
// ---------------------------------------------------------------------------

fn build_index(root: &Path, runs: Vec<Value>, limit: usize, since: Option<&str>) -> Value {
    let version = match runs
        .first()
        .and_then(|run| run.get("id"))
        .and_then(Value::as_str)
    {
        Some(id) => format!("runs-{}-{id}", runs.len()),
        None => "runs-0-empty".to_string(),
    };
    // Two stamps, like Python's two `_now()` calls: the outer document and the
    // index describe the same read but are formatted independently.
    let generated_at = now_iso8601_ms();
    let index_generated_at = now_iso8601_ms();

    if since == Some(version.as_str()) {
        return json!({
            "version": version,
            "generatedAt": generated_at,
            "unchanged": true,
            "index": {
                "generatedAt": index_generated_at,
                "source": {"kind": "ledger", "dir": "", "runs": runs.len()},
                "runs": [],
                "notes": [],
            },
            "warnings": [],
            "full": false,
        });
    }

    let count = runs.len();
    let entries: Vec<Value> = runs
        .iter()
        .enumerate()
        .map(|(position, run)| run_entry(run, count - position))
        .collect();
    let notes = if runs.is_empty() {
        json!([EMPTY_NOTE])
    } else {
        json!([])
    };
    json!({
        "version": version,
        "generatedAt": generated_at,
        "index": {
            "generatedAt": index_generated_at,
            "source": {
                "kind": "ledger",
                "dir": display_path(root),
                "resultFiles": 0,
                "containerFiles": 0,
                "results": count,
                "runs": count,
                "gapSeconds": GAP_SECONDS,
                "maxRuns": limit,
            },
            "repo": {"branch": Value::Null, "commit": Value::Null, "generatedAt": Value::Null},
            "runs": entries,
            "notes": notes,
        },
        "warnings": [],
        "full": true,
    })
}

/// `_run_entry`: one ledger record as the run center reads it.
fn run_entry(run: &Value, index: usize) -> Value {
    let counts = run.get("counts").and_then(Value::as_object);
    let counter = |name: &str| {
        counts
            .and_then(|counts| counts.get(name))
            .map(int_value)
            .unwrap_or(0)
    };
    let total = counter("total");
    let passed = counter("passed");
    let started_at = truthy_or(run.get("startedAt"), json!(""));
    let cases: Vec<Value> = run
        .get("cases")
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter(|item| item.is_object())
                .map(run_case)
                .collect()
        })
        .unwrap_or_default();

    let artifacts = run.get("artifacts").and_then(Value::as_object);
    let files = artifacts
        .and_then(|artifacts| artifacts.get("files"))
        .map(int_value)
        .unwrap_or(0);
    let bytes = artifacts
        .and_then(|artifacts| artifacts.get("bytes"))
        .map(int_value)
        .unwrap_or(0);
    let artifact_dir = artifacts
        .and_then(|artifacts| artifacts.get("dir"))
        .filter(|value| py_truthy(value))
        .map(py_str)
        .unwrap_or_default();

    let command = run
        .get("command")
        .and_then(Value::as_array)
        .map(|items| items.iter().map(py_str).collect::<Vec<_>>().join(" "))
        .filter(|text| !text.is_empty())
        .map(Value::String)
        .unwrap_or(Value::Null);
    let import_format = run
        .get("importFormat")
        .filter(|value| py_truthy(value))
        .cloned()
        .or_else(|| {
            run.get("results")
                .and_then(Value::as_object)
                .and_then(|results| results.get("format"))
                .cloned()
        })
        .unwrap_or(Value::Null);

    json!({
        "id": run.get("id").cloned().unwrap_or(Value::Null),
        "index": index,
        "label": truthy_or(run.get("label"), json!(DEFAULT_LABEL)),
        "mode": run.get("mode").cloned().unwrap_or(Value::Null),
        "status": run_status(run.get("state")),
        "startedAt": started_at.clone(),
        "finishedAt": truthy_or(run.get("finishedAt"), json!("")),
        "durationMs": run.get("durationMs").map(int_value).unwrap_or(0),
        "env": run.get("env").cloned().unwrap_or(Value::Null),
        "command": command,
        "git": Value::Null,
        "passRate": if total != 0 {
            json!(passed as f64 / total as f64 * 100.0)
        } else {
            json!(0)
        },
        "counts": {
            "total": total,
            "passed": passed,
            "failed": counter("failed") + counter("error"),
            "skipped": counter("skipped") + counter("broken"),
            "unknown": counter("unknown") + counter("unmatched"),
        },
        "suites": run_suites(&cases, &py_str(&started_at)),
        "cases": cases,
        "artifacts": {
            "text": 0,
            "image": 0,
            "other": files,
            "bytes": bytes,
        },
        "artifactEntries": artifact_entries(run),
        "source": {
            "kind": "ledger",
            "dir": artifact_dir,
            "resultFiles": files,
        },
        "importedFrom": run.get("importedFrom").cloned().unwrap_or(Value::Null),
        "importFormat": import_format,
    })
}

/// `_artifact_entries`: `artifacts.entries` first, then `attachments`, deduped
/// by name (the first entry wins).
fn artifact_entries(run: &Value) -> Vec<Value> {
    let mut entries = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();
    let artifacts = run.get("artifacts").and_then(Value::as_object);
    if let Some(items) = artifacts
        .and_then(|artifacts| artifacts.get("entries"))
        .and_then(Value::as_array)
    {
        for item in items.iter().filter_map(Value::as_object) {
            let Some(value) = item.get("name").filter(|value| py_truthy(value)) else {
                continue;
            };
            let name = py_str(value);
            if !seen.insert(name.clone()) {
                continue;
            }
            entries.push(json!({
                "name": name,
                "size": item.get("size").map(int_value).unwrap_or(0),
            }));
        }
    }
    if let Some(items) = run.get("attachments").and_then(Value::as_array) {
        for item in items.iter().filter_map(Value::as_object) {
            let Some(value) = item
                .get("path")
                .filter(|value| py_truthy(value))
                .or_else(|| item.get("name").filter(|value| py_truthy(value)))
            else {
                continue;
            };
            let name = py_str(value);
            if !seen.insert(name.clone()) {
                continue;
            }
            entries.push(json!({
                "name": name,
                "size": item.get("size").map(int_value).unwrap_or(0),
            }));
        }
    }
    entries
}

/// `_run_case`: one ledger case as the run center reads it.
fn run_case(case: &Value) -> Value {
    let raw_key = case
        .get("key")
        .filter(|value| py_truthy(value))
        .map(py_str)
        .unwrap_or_default();
    let file = raw_key
        .split_once("::")
        .map(|(head, _)| head.to_string())
        .unwrap_or_default();
    let status = match case.get("status").and_then(Value::as_str) {
        Some("passed") => "passed",
        Some("failed") => "failed",
        Some("broken") => "broken",
        Some("skipped") => "skipped",
        _ => "unknown",
    };
    let title = truthy_or(case.get("title"), Value::String(raw_key.clone()));
    json!({
        "id": raw_key,
        "name": raw_key,
        "title": title,
        "fullName": raw_key,
        "file": file,
        "suite": file,
        "parentSuite": Value::Null,
        "subSuite": Value::Null,
        "status": status,
        "severity": Value::Null,
        "owner": Value::Null,
        "epic": Value::Null,
        "description": Value::Null,
        "durationMs": case.get("durationMs").map(int_value).unwrap_or(0),
        "startedAt": "",
        "message": case.get("message").cloned().unwrap_or(Value::Null),
        "messageTruncated": false,
        "trace": case.get("trace").cloned().unwrap_or(Value::Null),
        "traceTruncated": false,
        "stdout": case.get("stdout").cloned().unwrap_or(Value::Null),
        "stdoutTruncated": false,
        "attachments": run_attachments(case.get("attachments")),
        "steps": run_steps(case.get("steps"), 0),
        "fixtures": [],
        "params": [],
        "links": [],
        "tags": [],
        "feature": Value::Null,
        "story": Value::Null,
        "layer": Value::Null,
    })
}

/// `_run_suites`: group cases by file, sorted by suite name.
///
/// `durationMs` is the **sum of case durations** (the ledger has no per-case
/// start time), and every suite reuses the run's `startedAt`.
fn run_suites(cases: &[Value], started_at: &str) -> Vec<Value> {
    #[derive(Default)]
    struct Totals {
        total: i64,
        passed: i64,
        failed: i64,
        skipped: i64,
        duration_ms: i64,
    }

    let mut groups: BTreeMap<String, Totals> = BTreeMap::new();
    for case in cases {
        let name = match case.get("file") {
            Some(value) if py_truthy(value) => py_str(value),
            _ => UNGROUPED.to_string(),
        };
        let suite = groups.entry(name).or_default();
        suite.total += 1;
        match case.get("status").and_then(Value::as_str) {
            Some("passed") => suite.passed += 1,
            Some("failed" | "broken" | "unknown") => suite.failed += 1,
            Some("skipped") => suite.skipped += 1,
            _ => {}
        }
        suite.duration_ms += case.get("durationMs").map(int_value).unwrap_or(0);
    }
    groups
        .into_iter()
        .map(|(name, totals)| {
            json!({
                "name": name,
                "total": totals.total,
                "passed": totals.passed,
                "failed": totals.failed,
                "skipped": totals.skipped,
                "durationMs": totals.duration_ms,
                "startedAt": started_at,
            })
        })
        .collect()
}

/// `_run_steps`: normalize an engine step tree (depth-limited at 10).
fn run_steps(steps: Option<&Value>, depth: usize) -> Vec<Value> {
    if depth > MAX_STEP_DEPTH {
        return Vec::new();
    }
    let Some(items) = steps.and_then(Value::as_array) else {
        return Vec::new();
    };
    items
        .iter()
        .filter(|item| item.is_object())
        .map(|item| {
            let name = match item.get("name") {
                Some(value) if py_truthy(value) => py_str(value),
                _ => "step".to_string(),
            };
            let started_at = match item.get("startedAt") {
                Some(value) if py_truthy(value) => py_str(value),
                _ => String::new(),
            };
            let status = match item.get("status").and_then(Value::as_str) {
                Some(status @ ("passed" | "failed" | "skipped" | "broken" | "unknown")) => status,
                _ => "unknown",
            };
            json!({
                "name": name,
                "status": status,
                "startedAt": started_at,
                "durationMs": item.get("durationMs").map(int_value).unwrap_or(0),
                "message": item.get("message").cloned().unwrap_or(Value::Null),
                "parameters": run_parameters(item.get("parameters")),
                "attachments": run_attachments(item.get("attachments")),
                "steps": run_steps(item.get("steps"), depth + 1),
            })
        })
        .collect()
}

/// `_run_parameters`: executor steps carry `[{name, value}]` chips.
fn run_parameters(parameters: Option<&Value>) -> Vec<Value> {
    let Some(items) = parameters.and_then(Value::as_array) else {
        return Vec::new();
    };
    items
        .iter()
        .filter_map(|item| {
            let item = item.as_object()?;
            let name = match item.get("name") {
                Some(value) if py_truthy(value) => py_str(value),
                _ => String::new(),
            };
            let name = name.trim().to_string();
            if name.is_empty() {
                return None;
            }
            let value = match item.get("value") {
                None | Some(Value::Null) => String::new(),
                Some(value) => py_str(value),
            };
            Some(json!({"name": name, "value": value}))
        })
        .collect()
}

/// `_run_attachments`: normalize engine attachments to the UI shape.
fn run_attachments(attachments: Option<&Value>) -> Vec<Value> {
    let Some(items) = attachments.and_then(Value::as_array) else {
        return Vec::new();
    };
    items
        .iter()
        .filter_map(|item| {
            let item = item.as_object()?;
            let raw_name = match item.get("name") {
                Some(value) if py_truthy(value) => py_str(value),
                _ => String::new(),
            };
            let name = raw_name.trim().to_string();
            if name.is_empty() {
                return None;
            }
            let source = item
                .get("path")
                .filter(|value| py_truthy(value))
                .or_else(|| item.get("source").filter(|value| py_truthy(value)))
                .map(py_str)
                .unwrap_or_else(|| name.clone());
            let mime = item
                .get("type")
                .filter(|value| py_truthy(value))
                .or_else(|| item.get("mime").filter(|value| py_truthy(value)))
                .map(py_str)
                .unwrap_or_default();
            let text = item.get("text").cloned().unwrap_or(Value::Null);
            let has_text = text.is_string();
            let kind = attachment_kind(&mime, &name, has_text);
            let attachment_type = if mime.is_empty() {
                "application/octet-stream".to_string()
            } else {
                mime
            };
            Some(json!({
                "name": name,
                "type": attachment_type,
                "size": item.get("size").map(int_value).unwrap_or(0),
                "source": source,
                "kind": kind,
                "text": if has_text { text } else { Value::Null },
                "truncated": item.get("truncated").map(py_truthy).unwrap_or(false),
                "omitted": item.get("omitted").map(py_truthy).unwrap_or(false),
            }))
        })
        .collect()
}

/// `_attachment_kind`: image → json → text → binary.
fn attachment_kind(mime: &str, name: &str, has_text: bool) -> &'static str {
    let mime = mime.to_lowercase();
    let name = name.to_lowercase();
    if mime.starts_with("image/") || IMAGE_SUFFIXES.iter().any(|suffix| name.ends_with(suffix)) {
        return "image";
    }
    if mime == "application/json" || mime.ends_with("+json") || name.ends_with(".json") {
        return "json";
    }
    if mime.starts_with("text/") || has_text {
        return "text";
    }
    "binary"
}

/// `_run_status`: ledger `state` → run-center `status`.
fn run_status(state: Option<&Value>) -> &'static str {
    match state.and_then(Value::as_str) {
        Some("running") => "running",
        Some("succeeded") => "passed",
        Some("failed") => "failed",
        Some("canceled") => "canceled",
        Some("crashed") => "failed",
        _ => "unknown",
    }
}

// ---------------------------------------------------------------------------
// Reading and validating run records (`ledger/store.py`)
// ---------------------------------------------------------------------------

/// `_read_runs`: every valid `*.json` record of one engine directory, newest
/// first. An unreadable, unparsable or schema-invalid file is skipped.
fn read_runs(directory: &Path) -> Vec<Value> {
    let Ok(entries) = std::fs::read_dir(directory) else {
        return Vec::new();
    };
    let mut runs = Vec::new();
    for entry in entries.filter_map(Result::ok) {
        let path = entry.path();
        if !is_json_path(&path) || !path.is_file() {
            continue;
        }
        let Ok(text) = std::fs::read_to_string(&path) else {
            continue;
        };
        let Ok(data) = serde_json::from_str::<Value>(&text) else {
            continue;
        };
        if let Ok(run) = validate_run(data) {
            runs.push(run);
        }
    }
    sort_runs(&mut runs);
    runs
}

/// Newest first by `(startedAt, id)`, like Python's `reverse=True` tuple sort.
fn sort_runs(runs: &mut [Value]) {
    runs.sort_by(|left, right| run_key(right).cmp(&run_key(left)));
}

fn run_key(run: &Value) -> (String, String) {
    (
        run.get("startedAt").map(py_str).unwrap_or_default(),
        run.get("id").map(py_str).unwrap_or_default(),
    )
}

fn slice_runs(runs: Vec<Value>, limit: usize, offset: usize) -> Vec<Value> {
    runs.into_iter().skip(offset).take(limit).collect()
}

/// `validate_run`: check and normalize the fields the run center and the join
/// depend on. Returns the record with `engine`/`counts`/`cases`/`unmatched`
/// normalized (missing counters become `0`, a missing `unmatched` becomes `[]`).
fn validate_run(data: Value) -> Result<Value, HostError> {
    let Value::Object(mut run) = data else {
        return Err(schema_error("运行记录必须是对象"));
    };

    let run_id = run.get("id").and_then(Value::as_str).unwrap_or("");
    if !is_run_id(run_id) {
        return Err(schema_error("运行记录缺少合法 id"));
    }

    let source = run.get("source").and_then(Value::as_str).unwrap_or("");
    if !SOURCES.contains(&source) {
        return Err(schema_error(format!(
            "运行 source 非法：{}",
            py_repr(run.get("source"))
        )));
    }
    let state = run.get("state").and_then(Value::as_str).unwrap_or("");
    if !STATES.contains(&state) {
        return Err(schema_error(format!(
            "运行 state 非法：{}",
            py_repr(run.get("state"))
        )));
    }

    let engine_id = run
        .get("engine")
        .and_then(Value::as_object)
        .and_then(|engine| engine.get("id"))
        .and_then(Value::as_str)
        .ok_or_else(|| schema_error("运行记录缺少 engine.id"))?
        .to_string();
    check_engine_id(&engine_id)?;
    let engine_version = run
        .get("engine")
        .and_then(Value::as_object)
        .and_then(|engine| engine.get("version"))
        .filter(|value| py_truthy(value))
        .cloned();

    match run.get("command") {
        Some(Value::Array(items)) if items.iter().all(Value::is_string) => {}
        _ => return Err(schema_error("运行记录 command 必须是字符串数组")),
    }
    match run.get("startedAt") {
        Some(Value::String(text)) if !text.is_empty() => {}
        _ => return Err(schema_error("运行记录缺少 startedAt")),
    }

    let Some(Value::Object(counts)) = run.get_mut("counts") else {
        return Err(schema_error("运行记录缺少 counts"));
    };
    for name in COUNTERS {
        let value = match counts.get(name) {
            None => 0,
            Some(Value::Number(number)) => number
                .as_u64()
                .ok_or_else(|| schema_error(format!("counts.{name} 必须是非负整数")))?,
            Some(_) => return Err(schema_error(format!("counts.{name} 必须是非负整数"))),
        };
        counts.insert(name.to_string(), json!(value));
    }

    let Some(Value::Array(cases)) = run.get("cases") else {
        return Err(schema_error("运行记录 cases 必须是数组"));
    };
    for case in cases {
        let Some(case) = case.as_object() else {
            return Err(schema_error("运行 cases 条目缺少 key"));
        };
        if case.get("key").and_then(Value::as_str).is_none() {
            return Err(schema_error("运行 cases 条目缺少 key"));
        }
        let status = match case.get("status") {
            None => "unknown",
            Some(value) => value.as_str().unwrap_or(""),
        };
        if !STATUSES.contains(&status) {
            return Err(schema_error(format!(
                "运行用例状态非法：{}",
                py_repr(case.get("status"))
            )));
        }
    }

    let unmatched_missing = run.get("unmatched").is_none();
    if unmatched_missing {
        run.insert("unmatched".into(), Value::Array(Vec::new()));
    } else if !run.get("unmatched").is_some_and(Value::is_array) {
        return Err(schema_error("运行 unmatched 必须是数组"));
    }

    let mut engine = Map::new();
    engine.insert("id".into(), Value::String(engine_id));
    if let Some(version) = engine_version {
        engine.insert("version".into(), version);
    }
    run.insert("engine".into(), Value::Object(engine));
    Ok(Value::Object(run))
}

/// `^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$`
fn is_run_id(text: &str) -> bool {
    let mut chars = text.chars();
    let Some(first) = chars.next() else {
        return false;
    };
    if !first.is_ascii_alphanumeric() {
        return false;
    }
    let rest: String = chars.collect();
    rest.len() < RUN_ID_MAX_LEN
        && rest.chars().all(|character| {
            character.is_ascii_alphanumeric() || matches!(character, '.' | '_' | '-')
        })
}

/// `^[a-z0-9][a-z0-9._-]{1,63}$`
fn is_engine_id(text: &str) -> bool {
    let mut chars = text.chars();
    let Some(first) = chars.next() else {
        return false;
    };
    if !(first.is_ascii_lowercase() || first.is_ascii_digit()) {
        return false;
    }
    let rest: String = chars.collect();
    if rest.is_empty() || rest.len() >= ENGINE_ID_MAX_LEN {
        return false;
    }
    rest.chars().all(|character| {
        character.is_ascii_lowercase()
            || character.is_ascii_digit()
            || matches!(character, '.' | '_' | '-')
    })
}

fn check_engine_id(engine_id: &str) -> Result<&str, HostError> {
    if is_engine_id(engine_id) {
        Ok(engine_id)
    } else {
        Err(schema_error(format!("引擎 id 非法：'{engine_id}'")))
    }
}

fn check_run_id(run_id: &str) -> Result<&str, HostError> {
    if is_run_id(run_id) {
        Ok(run_id)
    } else {
        Err(schema_error(format!("运行 id 非法：'{run_id}'")))
    }
}

// ---------------------------------------------------------------------------
// Small value/path helpers
// ---------------------------------------------------------------------------

fn schema_error(message: impl Into<String>) -> HostError {
    ledger_error("E_SCHEMA", message)
}

/// A ledger failure in the sidecar's `LedgerError.as_data()` shape.
fn ledger_error(code: &str, message: impl Into<String>) -> HostError {
    let message = message.into();
    let mut data = Map::new();
    data.insert("code".into(), json!(code));
    data.insert("stage".into(), json!("ledger"));
    data.insert("message".into(), json!(message));
    let mut error = HostError::new(code, message);
    error.data = Some(Value::Object(data));
    error
}

/// Python truthiness of a JSON value (`None`/`False`/`0`/`""`/`[]`/`{}` false).
fn py_truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(flag) => *flag,
        Value::Number(number) => number.as_f64().map(|number| number != 0.0).unwrap_or(false),
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(map) => !map.is_empty(),
    }
}

/// Python `str(value)` for the scalar JSON types these records carry.
fn py_str(value: &Value) -> String {
    match value {
        Value::Null => "None".to_string(),
        Value::Bool(true) => "True".to_string(),
        Value::Bool(false) => "False".to_string(),
        Value::String(text) => text.clone(),
        other => other.to_string(),
    }
}

/// Python `int(value or 0)` for the scalar JSON types these records carry.
fn int_value(value: &Value) -> i64 {
    match value {
        Value::Null => 0,
        Value::Bool(flag) => i64::from(*flag),
        Value::Number(number) => number
            .as_i64()
            .or_else(|| {
                number
                    .as_u64()
                    .map(|value| value.min(i64::MAX as u64) as i64)
            })
            .or_else(|| number.as_f64().map(|value| value as i64))
            .unwrap_or(0),
        Value::String(text) => text.trim().parse::<i64>().unwrap_or(0),
        _ => 0,
    }
}

/// Python `repr(value)` for error messages (`'text'`, `None`, `True`, `5`).
fn py_repr(value: Option<&Value>) -> String {
    match value {
        None | Some(Value::Null) => "None".to_string(),
        Some(Value::Bool(true)) => "True".to_string(),
        Some(Value::Bool(false)) => "False".to_string(),
        Some(Value::String(text)) => format!("'{text}'"),
        Some(other) => other.to_string(),
    }
}

fn truthy_or(value: Option<&Value>, fallback: Value) -> Value {
    match value {
        Some(value) if py_truthy(value) => value.clone(),
        _ => fallback,
    }
}

/// `str(path)`: Python's `Path` renders Windows paths with backslashes.
#[cfg(windows)]
fn display_path(path: &Path) -> String {
    path.to_string_lossy().replace('/', "\\")
}

#[cfg(not(windows))]
fn display_path(path: &Path) -> String {
    path.to_string_lossy().to_string()
}

/// Python's `Path.glob("*.json")` filter: case-insensitive on Windows, matching
/// `fnmatch`/`pathlib` there.
#[cfg(windows)]
fn is_json_name(name: &str) -> bool {
    name.to_lowercase().ends_with(".json")
}

#[cfg(not(windows))]
fn is_json_name(name: &str) -> bool {
    name.ends_with(".json")
}

fn is_json_path(path: &Path) -> bool {
    path.file_name()
        .and_then(|name| name.to_str())
        .is_some_and(is_json_name)
}

/// `_tree_size`: bytes of the files under `path` (symlink files not counted;
/// symlinked directories are followed like Python's `rglob`).
fn tree_size(path: &Path) -> u64 {
    tree_size_at(path, 0)
}

fn tree_size_at(path: &Path, depth: usize) -> u64 {
    if depth > MAX_TREE_DEPTH {
        return 0;
    }
    let Ok(entries) = std::fs::read_dir(path) else {
        return 0;
    };
    let mut total = 0;
    for entry in entries.filter_map(Result::ok) {
        let child = entry.path();
        let Ok(metadata) = std::fs::symlink_metadata(&child) else {
            continue;
        };
        if metadata.file_type().is_symlink() {
            if child.is_dir() {
                total += tree_size_at(&child, depth + 1);
            }
            continue;
        }
        if metadata.is_file() {
            total += metadata.len();
        } else if metadata.is_dir() {
            total += tree_size_at(&child, depth + 1);
        }
    }
    total
}

#[cfg(test)]
mod tests {
    use super::*;

    const ENGINE: &str = "engine-a";

    fn temp_dir(label: &str) -> PathBuf {
        static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let path = std::env::temp_dir().join(format!(
            "autotest-host-ledger-{label}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, std::sync::atomic::Ordering::SeqCst)
        ));
        std::fs::create_dir_all(&path).expect("create temp dir");
        path
    }

    fn zero_counts() -> Value {
        json!({
            "total": 0,
            "passed": 0,
            "failed": 0,
            "skipped": 0,
            "broken": 0,
            "error": 0,
            "unknown": 0,
            "unmatched": 0,
        })
    }

    /// Same fixture as `test_run_index.py::make_run`.
    fn make_run(run_id: &str) -> Value {
        json!({
            "id": run_id,
            "source": "live",
            "engine": {"id": ENGINE, "version": "1.0.0"},
            "label": "全量",
            "startedAt": "2026-01-01T00:00:00.000Z",
            "finishedAt": "2026-01-01T00:00:00.000Z",
            "durationMs": 1234,
            "state": "succeeded",
            "command": ["pytest", "-q"],
            "counts": zero_counts(),
            "cases": [],
            "unmatched": [],
        })
    }

    fn run_at(run_id: &str, started_at: &str) -> Value {
        let mut run = make_run(run_id);
        run["startedAt"] = json!(started_at);
        run["finishedAt"] = json!(started_at);
        run
    }

    /// Shallowly override top-level fields (the Python tests' `**extra`).
    fn with(mut run: Value, patch: Value) -> Value {
        if let (Some(target), Value::Object(patch)) = (run.as_object_mut(), patch) {
            for (key, value) in patch {
                target.insert(key, value);
            }
        }
        run
    }

    fn write_run(app_data: &Path, engine_id: &str, run: &Value) {
        let directory = app_data.join(RUNS_DIR).join(engine_id);
        std::fs::create_dir_all(&directory).expect("engine dir");
        let run_id = run["id"].as_str().expect("run id");
        let text = serde_json::to_string_pretty(run).expect("serialize run");
        std::fs::write(directory.join(format!("{run_id}.json")), text).expect("write run");
    }

    fn write_text(app_data: &Path, engine_id: &str, name: &str, text: &str) {
        let directory = app_data.join(RUNS_DIR).join(engine_id);
        std::fs::create_dir_all(&directory).expect("engine dir");
        std::fs::write(directory.join(name), text).expect("write file");
    }

    fn entry_ids(document: &Value) -> Vec<String> {
        document["index"]["runs"]
            .as_array()
            .map(|items| {
                items
                    .iter()
                    .filter_map(|item| item["id"].as_str().map(str::to_string))
                    .collect()
            })
            .unwrap_or_default()
    }

    #[test]
    fn empty_ledger_has_note_and_version() {
        let app_data = temp_dir("empty");
        let ledger = Ledger::new(&app_data, ENGINE);

        let document = ledger.index(DEFAULT_LIMIT, None);
        assert_eq!(document["version"], "runs-0-empty");
        assert_eq!(document["full"], true);
        assert_eq!(document["warnings"], json!([]));
        assert!(document.get("unchanged").is_none());

        let index = &document["index"];
        assert_eq!(index["runs"], json!([]));
        assert_eq!(index["notes"], json!([EMPTY_NOTE]));
        assert_eq!(index["source"]["kind"], "ledger");
        assert_eq!(index["source"]["runs"].as_u64(), Some(0));
        assert_eq!(index["source"]["results"].as_u64(), Some(0));
        assert_eq!(index["source"]["resultFiles"].as_u64(), Some(0));
        assert_eq!(index["source"]["containerFiles"].as_u64(), Some(0));
        assert_eq!(
            index["source"]["maxRuns"].as_u64(),
            Some(DEFAULT_LIMIT as u64)
        );
        assert_eq!(index["source"]["gapSeconds"].as_u64(), Some(GAP_SECONDS));
        assert!(index["source"]["dir"]
            .as_str()
            .expect("source dir")
            .ends_with("runs"));
        assert_eq!(
            index["repo"],
            json!({"branch": null, "commit": null, "generatedAt": null})
        );
        assert!(document["generatedAt"]
            .as_str()
            .expect("generatedAt")
            .ends_with('Z'));

        // Read-only: reading must not create the ledger directory.
        assert!(!ledger.root().exists(), "the read side must not write");
        let _ = std::fs::remove_dir_all(&app_data);
    }

    #[test]
    fn counts_are_merged_and_pass_rate_computed() {
        let app_data = temp_dir("counts");
        write_run(
            &app_data,
            ENGINE,
            &with(
                make_run("run-1"),
                json!({
                    "counts": {
                        "total": 4, "passed": 2, "failed": 1, "error": 1,
                        "skipped": 1, "broken": 1, "unknown": 2, "unmatched": 3,
                    }
                }),
            ),
        );
        let ledger = Ledger::new(&app_data, ENGINE);

        let document = ledger.index(DEFAULT_LIMIT, None);
        let entry = &document["index"]["runs"][0];
        assert_eq!(
            entry["counts"],
            json!({"total": 4, "passed": 2, "failed": 2, "skipped": 2, "unknown": 5})
        );
        assert_eq!(entry["passRate"].as_f64(), Some(50.0));
        assert_eq!(entry["status"], "passed");
        assert_eq!(entry["label"], "全量");
        assert_eq!(entry["command"], "pytest -q");
        assert_eq!(entry["index"].as_u64(), Some(1));
        assert!(entry["mode"].is_null());
        assert!(entry["git"].is_null());
        assert_eq!(
            entry["source"],
            json!({"kind": "ledger", "dir": "", "resultFiles": 0})
        );
        let _ = std::fs::remove_dir_all(&app_data);
    }

    #[test]
    fn pass_rate_is_zero_without_total() {
        let app_data = temp_dir("pass-rate");
        write_run(
            &app_data,
            ENGINE,
            &with(make_run("run-1"), json!({"counts": {}})),
        );
        let ledger = Ledger::new(&app_data, ENGINE);

        let document = ledger.index(DEFAULT_LIMIT, None);
        let entry = &document["index"]["runs"][0];
        assert_eq!(entry["passRate"].as_i64(), Some(0));
        assert_eq!(entry["counts"]["total"].as_u64(), Some(0));
        let _ = std::fs::remove_dir_all(&app_data);
    }

    #[test]
    fn suites_aggregate_by_file() {
        let app_data = temp_dir("suites");
        write_run(
            &app_data,
            ENGINE,
            &with(
                make_run("run-1"),
                json!({
                    "startedAt": "2026-01-01T00:00:00.000Z",
                    "cases": [
                        {"key": "tests/b.py::test_one", "status": "passed", "durationMs": 10},
                        {"key": "tests/a.py::test_two", "status": "failed", "durationMs": 20},
                        {"key": "tests/a.py::test_three", "status": "skipped", "durationMs": 5},
                        {"key": "tests/a.py::test_four", "status": "broken", "durationMs": 1},
                        {"key": "tests/a.py::test_five", "status": "error", "durationMs": 2},
                        {"key": "loose", "status": "passed", "durationMs": 3},
                    ],
                }),
            ),
        );
        let ledger = Ledger::new(&app_data, ENGINE);

        let document = ledger.index(DEFAULT_LIMIT, None);
        let entry = &document["index"]["runs"][0];
        assert_eq!(
            entry["suites"],
            json!([
                {
                    "name": "tests/a.py",
                    "total": 4,
                    "passed": 0,
                    "failed": 3,
                    "skipped": 1,
                    "durationMs": 28,
                    "startedAt": "2026-01-01T00:00:00.000Z",
                },
                {
                    "name": "tests/b.py",
                    "total": 1,
                    "passed": 1,
                    "failed": 0,
                    "skipped": 0,
                    "durationMs": 10,
                    "startedAt": "2026-01-01T00:00:00.000Z",
                },
                {
                    "name": "未分组",
                    "total": 1,
                    "passed": 1,
                    "failed": 0,
                    "skipped": 0,
                    "durationMs": 3,
                    "startedAt": "2026-01-01T00:00:00.000Z",
                },
            ])
        );
        let _ = std::fs::remove_dir_all(&app_data);
    }

    #[test]
    fn artifact_entries_dedupe_and_merge_attachments() {
        let app_data = temp_dir("artifacts");
        write_run(
            &app_data,
            ENGINE,
            &with(
                make_run("run-1"),
                json!({
                    "artifacts": {
                        "mode": "copy",
                        "dir": "results",
                        "files": 2,
                        "bytes": 42,
                        "entries": [
                            {"name": "junit.xml", "size": 10},
                            {"name": "junit.xml", "size": 99},
                            {"name": "screen.png", "size": 20},
                        ],
                    },
                    "attachments": [
                        {"name": "note.txt", "path": "attachments/note.txt", "size": 5},
                        {"name": "junit.xml", "path": "junit.xml", "size": 10},
                    ],
                }),
            ),
        );
        let ledger = Ledger::new(&app_data, ENGINE);

        let document = ledger.index(DEFAULT_LIMIT, None);
        let entry = &document["index"]["runs"][0];
        assert_eq!(
            entry["artifactEntries"],
            json!([
                {"name": "junit.xml", "size": 10},
                {"name": "screen.png", "size": 20},
                {"name": "attachments/note.txt", "size": 5},
            ])
        );
        assert_eq!(
            entry["artifacts"],
            json!({"text": 0, "image": 0, "other": 2, "bytes": 42})
        );
        assert_eq!(
            entry["source"],
            json!({"kind": "ledger", "dir": "results", "resultFiles": 2})
        );
        let _ = std::fs::remove_dir_all(&app_data);
    }

    #[test]
    fn step_and_attachment_mapping() {
        let app_data = temp_dir("steps");
        write_run(
            &app_data,
            ENGINE,
            &with(
                make_run("run-1"),
                json!({
                    "cases": [{
                        "key": "pkg/user_test.go::TestCreate",
                        "status": "passed",
                        "durationMs": 7,
                        "steps": [{
                            "name": "call",
                            "status": "passed",
                            "startedAt": "2026-01-01T00:00:00Z",
                            "parameters": [
                                {"name": "url", "value": "/users"},
                                {"name": "", "value": "dropped"},
                                {"name": "flag", "value": null},
                            ],
                            "attachments": [{
                                "name": "body.json",
                                "path": "attachments/body.json",
                                "type": "application/json",
                                "size": 3,
                            }],
                            "steps": [{"name": "inner"}],
                        }],
                    }],
                }),
            ),
        );
        let ledger = Ledger::new(&app_data, ENGINE);

        let document = ledger.index(DEFAULT_LIMIT, None);
        let case = &document["index"]["runs"][0]["cases"][0];
        assert_eq!(case["file"], "pkg/user_test.go");
        assert_eq!(case["status"], "passed");
        let step = &case["steps"][0];
        assert_eq!(
            step["parameters"],
            json!([
                {"name": "url", "value": "/users"},
                {"name": "flag", "value": ""},
            ])
        );
        let attachment = &step["attachments"][0];
        assert_eq!(attachment["kind"], "json");
        assert_eq!(attachment["type"], "application/json");
        assert_eq!(attachment["source"], "attachments/body.json");
        assert_eq!(step["steps"][0]["status"], "unknown");
        let _ = std::fs::remove_dir_all(&app_data);
    }

    #[test]
    fn status_maps_from_ledger_state() {
        let app_data = temp_dir("status");
        let expected = [
            ("succeeded", "passed"),
            ("failed", "failed"),
            ("crashed", "failed"),
            ("canceled", "canceled"),
            ("running", "running"),
        ];
        for (position, (state, _)) in expected.iter().enumerate() {
            write_run(
                &app_data,
                ENGINE,
                &with(
                    run_at(
                        &format!("run-{state}"),
                        &format!("2026-01-0{}T00:00:00.000Z", position + 1),
                    ),
                    json!({"state": state}),
                ),
            );
        }
        let ledger = Ledger::new(&app_data, ENGINE);

        let document = ledger.index(DEFAULT_LIMIT, None);
        let statuses: HashSet<String> = document["index"]["runs"]
            .as_array()
            .expect("runs")
            .iter()
            .filter_map(|entry| entry["status"].as_str().map(str::to_string))
            .collect();
        let wanted: HashSet<String> = expected
            .iter()
            .map(|(_, status)| status.to_string())
            .collect();
        assert_eq!(statuses, wanted);
        let _ = std::fs::remove_dir_all(&app_data);
    }

    #[test]
    fn version_and_limit_track_the_ledger_read() {
        let app_data = temp_dir("version");
        write_run(
            &app_data,
            ENGINE,
            &run_at("run-old", "2026-01-01T00:00:00.000Z"),
        );
        write_run(
            &app_data,
            ENGINE,
            &run_at("run-new", "2026-01-02T00:00:00.000Z"),
        );
        let ledger = Ledger::new(&app_data, ENGINE);

        let document = ledger.index(DEFAULT_LIMIT, None);
        assert_eq!(document["version"], "runs-2-run-new");
        assert_eq!(entry_ids(&document), vec!["run-new", "run-old"]);
        // `index` is chronological: the oldest run is "第 1 次".
        assert_eq!(document["index"]["runs"][0]["index"].as_u64(), Some(2));
        assert_eq!(document["index"]["runs"][1]["index"].as_u64(), Some(1));

        let limited = ledger.index(1, None);
        assert_eq!(limited["version"], "runs-1-run-new");
        assert_eq!(limited["index"]["source"]["maxRuns"].as_u64(), Some(1));
        assert_eq!(limited["index"]["runs"].as_array().map(Vec::len), Some(1));

        let none = ledger.index(0, None);
        assert_eq!(none["version"], "runs-0-empty");
        assert_eq!(none["index"]["runs"], json!([]));
        assert_eq!(none["index"]["notes"], json!([EMPTY_NOTE]));
        let _ = std::fs::remove_dir_all(&app_data);
    }

    #[test]
    fn since_hit_returns_unchanged() {
        let app_data = temp_dir("since");
        write_run(&app_data, ENGINE, &make_run("run-1"));
        let ledger = Ledger::new(&app_data, ENGINE);

        let first = ledger.index(DEFAULT_LIMIT, None);
        let version = first["version"].as_str().expect("version");

        let second = ledger.index(DEFAULT_LIMIT, Some(version));
        assert_eq!(second["version"], first["version"]);
        assert_eq!(second["unchanged"], true);
        assert_eq!(second["full"], false);
        assert_eq!(second["warnings"], json!([]));
        assert_eq!(second["index"]["runs"], json!([]));
        assert_eq!(second["index"]["notes"], json!([]));
        assert_eq!(
            second["index"]["source"],
            json!({"kind": "ledger", "dir": "", "runs": 1})
        );
        assert!(second["generatedAt"]
            .as_str()
            .expect("stamp")
            .ends_with('Z'));

        let stale = ledger.index(DEFAULT_LIMIT, Some("runs-0-empty"));
        assert!(stale.get("unchanged").is_none());
        assert_eq!(stale["full"], true);
        assert_eq!(stale["index"]["runs"].as_array().map(Vec::len), Some(1));
        let _ = std::fs::remove_dir_all(&app_data);
    }

    #[test]
    fn engine_scoped_read_ignores_other_engines() {
        let app_data = temp_dir("scope");
        write_run(&app_data, ENGINE, &make_run("run-a"));
        write_run(
            &app_data,
            "engine-b",
            &with(
                run_at("run-b", "2026-01-02T00:00:00.000Z"),
                json!({
                    "engine": {"id": "engine-b", "version": "2.0.0"},
                }),
            ),
        );

        let scoped = Ledger::new(&app_data, ENGINE);
        assert_eq!(entry_ids(&scoped.index(DEFAULT_LIMIT, None)), vec!["run-a"]);

        let every = Ledger::new(&app_data, "");
        assert_eq!(
            entry_ids(&every.index(DEFAULT_LIMIT, None)),
            vec!["run-b", "run-a"]
        );
        assert_eq!(every.history(DEFAULT_LIMIT, 0).len(), 2);
        let _ = std::fs::remove_dir_all(&app_data);
    }

    #[test]
    fn records_are_ordered_and_paged() {
        let app_data = temp_dir("order");
        write_run(
            &app_data,
            ENGINE,
            &run_at("run-a", "2026-01-01T00:00:00.000Z"),
        );
        write_run(
            &app_data,
            ENGINE,
            &run_at("run-b", "2026-01-02T00:00:00.000Z"),
        );
        write_run(
            &app_data,
            ENGINE,
            &run_at("run-c", "2026-01-03T00:00:00.000Z"),
        );
        let ledger = Ledger::new(&app_data, ENGINE);

        let ids = |runs: Vec<Value>| -> Vec<String> {
            runs.iter()
                .filter_map(|run| run["id"].as_str().map(str::to_string))
                .collect()
        };
        assert_eq!(
            ids(ledger.list(ENGINE, DEFAULT_LIMIT, 0).expect("list")),
            vec!["run-c", "run-b", "run-a"]
        );
        assert_eq!(
            ids(ledger.list(ENGINE, 2, 1).expect("list page")),
            vec!["run-b", "run-a"]
        );
        assert_eq!(
            ledger
                .latest(ENGINE)
                .expect("latest")
                .and_then(|run| run["id"].as_str().map(str::to_string)),
            Some("run-c".to_string())
        );
        assert_eq!(ledger.get(ENGINE, "run-b").expect("get")["id"], "run-b");
        assert_eq!(
            ledger
                .find("run-a")
                .and_then(|run| run["id"].as_str().map(str::to_string)),
            Some("run-a".to_string())
        );
        assert!(ledger.find("run-missing").is_none());
        let _ = std::fs::remove_dir_all(&app_data);
    }

    #[test]
    fn corrupt_and_invalid_records_are_skipped() {
        let app_data = temp_dir("corrupt");
        write_run(&app_data, ENGINE, &make_run("run-good"));
        write_text(
            &app_data,
            ENGINE,
            "run-20261211-180000-ffff.json",
            "{not json",
        );
        write_run(
            &app_data,
            ENGINE,
            &with(make_run("run-bad"), json!({"engine": {}})),
        );
        let ledger = Ledger::new(&app_data, ENGINE);

        let runs = ledger.list(ENGINE, DEFAULT_LIMIT, 0).expect("list");
        assert_eq!(runs.len(), 1);
        assert_eq!(runs[0]["id"], "run-good");

        let document = ledger.index(DEFAULT_LIMIT, None);
        assert_eq!(document["version"], "runs-1-run-good");
        assert_eq!(entry_ids(&document), vec!["run-good"]);

        // stats measures disk usage: every `*.json` entry counts.
        let stats = ledger.stats();
        assert_eq!(stats["runs"].as_u64(), Some(3));

        let error = ledger.get(ENGINE, "run-bad").expect_err("invalid run");
        assert_eq!(error.code, "E_SCHEMA");
        assert_eq!(
            error.data.as_ref().map(|data| data["stage"].clone()),
            Some(json!("ledger"))
        );
        let _ = std::fs::remove_dir_all(&app_data);
    }

    #[test]
    fn stats_include_artifacts() {
        let app_data = temp_dir("stats");
        let run = make_run("run-1");
        write_run(&app_data, ENGINE, &run);
        let artifacts = app_data
            .join(RUNS_DIR)
            .join(ENGINE)
            .join("artifacts")
            .join("run-1");
        std::fs::create_dir_all(&artifacts).expect("artifact dir");
        std::fs::write(artifacts.join("big.bin"), vec![b'x'; 1024]).expect("artifact");
        let ledger = Ledger::new(&app_data, ENGINE);

        let stats = ledger.stats();
        assert_eq!(stats["engineId"], ENGINE);
        assert_eq!(stats["runs"].as_u64(), Some(1));
        assert!(stats["jsonBytes"].as_u64().expect("json bytes") > 0);
        assert!(
            stats["artifactBytes"].as_u64().expect("artifact bytes") >= 1024,
            "artifact bytes: {stats}"
        );
        assert_eq!(
            stats["bytes"].as_u64(),
            Some(
                stats["jsonBytes"].as_u64().expect("json")
                    + stats["artifactBytes"].as_u64().expect("artifacts")
            )
        );

        let every = Ledger::new(&app_data, "");
        let all = every.stats();
        assert!(all["engineId"].is_null());
        assert_eq!(all["runs"].as_u64(), Some(1));
        let _ = std::fs::remove_dir_all(&app_data);
    }

    #[test]
    fn missing_run_reports_not_found() {
        let app_data = temp_dir("missing");
        let ledger = Ledger::new(&app_data, ENGINE);

        let error = ledger
            .get(ENGINE, "run-20261211-193000-ffff")
            .expect_err("missing run");
        assert_eq!(error.code, "E_RUN_NOT_FOUND");
        assert_eq!(error.message, "运行不存在：run-20261211-193000-ffff");
        assert_eq!(
            error.data.as_ref().map(|data| data["code"].clone()),
            Some(json!("E_RUN_NOT_FOUND"))
        );
        let _ = std::fs::remove_dir_all(&app_data);
    }

    #[test]
    fn invalid_ids_are_rejected() {
        let app_data = temp_dir("ids");
        let ledger = Ledger::new(&app_data, ENGINE);

        let error = ledger
            .list("../escape", DEFAULT_LIMIT, 0)
            .expect_err("engine id");
        assert_eq!(error.code, "E_SCHEMA");
        assert_eq!(error.message, "引擎 id 非法：'../escape'");

        let error = ledger.get(ENGINE, "../escape").expect_err("run id");
        assert_eq!(error.code, "E_SCHEMA");
        assert_eq!(error.message, "运行 id 非法：'../escape'");
        let _ = std::fs::remove_dir_all(&app_data);
    }

    #[test]
    fn a_missing_app_data_directory_reads_empty() {
        let base = temp_dir("absent");
        let app_data = base.join("not-created");
        let ledger = Ledger::new(&app_data, ENGINE);

        assert_eq!(ledger.index(DEFAULT_LIMIT, None)["version"], "runs-0-empty");
        assert!(ledger
            .list(ENGINE, DEFAULT_LIMIT, 0)
            .expect("list")
            .is_empty());
        assert!(ledger.history(DEFAULT_LIMIT, 0).is_empty());
        assert!(ledger.find("run-1").is_none());
        assert_eq!(ledger.stats()["runs"].as_u64(), Some(0));
        assert_eq!(ledger.stats()["bytes"].as_u64(), Some(0));
        assert!(!app_data.exists(), "the read side must not write");
        let _ = std::fs::remove_dir_all(&base);
    }
}
