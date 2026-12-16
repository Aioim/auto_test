//! Workspace v2: slim projections over analyzer units.
//!
//! The host's view of what an analyzer reported. Units are keyed by
//! `(kind, uri)`; a revision counter per kind is what `workspace.get(since)`
//! compares. Replacing a whole kind is atomic: units are validated before they
//! reach the index, so a malformed analysis never partially overwrites the old
//! projection.
//!
//! `workspace.get` stays small: case projections drop `resultKeys`/`runTarget`
//! details (they come from `workspace.unit`); data projections never carry rows,
//! UI-unused group metadata or default-valued fields. The full unit stays
//! available through `workspace.unit`. A case unit (one file) carries its key
//! prefix once instead of repeating it on every case. Full projections are
//! cached per revision so repeated reads only bump a reference count.
//!
//! Mirrors the sidecar's `workspace/index.py` + `workspace/service.py`; the
//! analyzer is started lazily on the first `get` for an available kind.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};

use super::adapter::AdapterError;
use super::error::HostError;
use super::ledger::Ledger;
use super::plan;
use super::python;
use super::state::HostProject;
use super::supervisor::AdapterSupervisor;
use super::time::{now_iso8601, now_iso8601_ms};
use super::watch::{
    ChangeKind, FileChange, PollingWatcher, WatchSpec, DEFAULT_DEBOUNCE_MS, DEFAULT_EXCLUDE_DIRS,
    DEFAULT_INTERVAL_MS,
};

/// Projection kinds, in payload order.
pub const KINDS: [&str; 2] = ["cases", "data"];

/// One analyzer unit as the index stores it.
#[derive(Debug, Clone)]
pub struct UnitRecord {
    /// `cases` or `data`.
    pub kind: &'static str,
    pub uri: String,
    pub version: String,
    pub inputs: Vec<String>,
    pub payload: Value,
}

#[derive(Default)]
struct IndexState {
    units: BTreeMap<&'static str, BTreeMap<String, UnitRecord>>,
    revisions: BTreeMap<&'static str, u64>,
    projections: BTreeMap<&'static str, CachedProjection>,
}

struct CachedProjection {
    revision: u64,
    data_root: Option<String>,
    payload: Arc<Value>,
}

impl IndexState {
    fn new() -> Self {
        let mut state = IndexState::default();
        for kind in KINDS {
            state.units.insert(kind, BTreeMap::new());
            state.revisions.insert(kind, 0);
        }
        state
    }

    fn version(&self, kind: &str) -> String {
        format!("v{}", self.revisions.get(kind).copied().unwrap_or(0))
    }
}

/// In-memory unit index and slim projections.
pub struct WorkspaceIndex {
    state: Mutex<IndexState>,
}

impl Default for WorkspaceIndex {
    fn default() -> Self {
        Self {
            state: Mutex::new(IndexState::new()),
        }
    }
}

impl WorkspaceIndex {
    fn lock(&self) -> std::sync::MutexGuard<'_, IndexState> {
        self.state
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    pub fn version(&self, kind: &str) -> String {
        self.lock().version(kind)
    }

    pub fn versions(&self) -> Value {
        let state = self.lock();
        json!({
            "cases": state.version("cases"),
            "data": state.version("data"),
        })
    }

    pub fn counts(&self) -> Value {
        let state = self.lock();
        json!({
            "cases": state.units.get("cases").map(|units| units.len()).unwrap_or(0),
            "data": state.units.get("data").map(|units| units.len()).unwrap_or(0),
        })
    }

    /// Swap every unit of `kind` (`analyze(all)`).
    pub fn replace_all(&self, kind: &'static str, units: Vec<UnitRecord>) {
        let mut state = self.lock();
        let store = state.units.entry(kind).or_default();
        store.clear();
        for unit in units {
            store.insert(unit.uri.clone(), unit);
        }
        *state.revisions.entry(kind).or_default() += 1;
    }

    /// Replace only the given URIs (`analyze(files)`).
    pub fn apply(&self, kind: &'static str, units: Vec<UnitRecord>) {
        if units.is_empty() {
            return;
        }
        let mut state = self.lock();
        let store = state.units.entry(kind).or_default();
        for unit in units {
            store.insert(unit.uri.clone(), unit);
        }
        *state.revisions.entry(kind).or_default() += 1;
    }

    pub fn remove(&self, kind: &'static str, uris: &[String]) {
        let mut state = self.lock();
        let mut removed = false;
        if let Some(store) = state.units.get_mut(kind) {
            for uri in uris {
                removed |= store.remove(uri).is_some();
            }
        }
        if removed {
            *state.revisions.entry(kind).or_default() += 1;
        }
    }

    pub fn clear(&self, kind: Option<&'static str>) {
        let mut state = self.lock();
        let kinds: Vec<&'static str> = match kind {
            Some(kind) => vec![kind],
            None => KINDS.to_vec(),
        };
        for kind in kinds {
            if let Some(store) = state.units.get_mut(kind) {
                store.clear();
            }
            *state.revisions.entry(kind).or_default() += 1;
        }
    }

    pub fn unit(&self, uri: &str) -> Option<UnitRecord> {
        let state = self.lock();
        for kind in KINDS {
            if let Some(record) = state.units.get(kind).and_then(|units| units.get(uri)) {
                return Some(record.clone());
            }
        }
        None
    }

    /// Every catalog case (all `case` unit payloads), for result joining.
    pub fn case_payloads(&self) -> Vec<Value> {
        let state = self.lock();
        let mut cases = Vec::new();
        if let Some(units) = state.units.get("cases") {
            for unit in units.values() {
                if let Some(items) = unit.payload.get("cases").and_then(Value::as_array) {
                    cases.extend(items.iter().filter(|item| item.is_object()).cloned());
                }
            }
        }
        cases
    }

    /// The `workspace.get` payload for one kind.
    ///
    /// A full projection is cached until the index changes. Tauri serializes
    /// the returned `Arc` in place, so repeated reads do not deep-copy every
    /// group/case object. `since` hits and misses are both served consistently.
    pub fn projection(&self, kind: &'static str, since: Option<&str>) -> Arc<Value> {
        self.projection_with_root(kind, since, None)
    }

    fn projection_with_root(
        &self,
        kind: &'static str,
        since: Option<&str>,
        data_root: Option<&str>,
    ) -> Arc<Value> {
        let mut state = self.lock();
        let revision = state.revisions.get(kind).copied().unwrap_or(0);
        let version = format!("v{revision}");
        let unchanged = since == Some(version.as_str());
        if unchanged {
            let mut payload = json!({
                "kind": kind,
                "version": version,
                "available": true,
                "unchanged": true,
                "units": Vec::<Value>::new(),
            });
            if kind == "data" {
                if let Some(root) = data_root {
                    payload["dataRoot"] = json!(root);
                }
            }
            return Arc::new(payload);
        }

        let data_root = data_root.map(str::to_string);
        if let Some(cached) = state.projections.get(kind) {
            if cached.revision == revision && cached.data_root == data_root {
                return Arc::clone(&cached.payload);
            }
        }
        let units: Vec<Value> = state
            .units
            .get(kind)
            .map(|units| units.values().map(slim_describe).collect())
            .unwrap_or_default();
        let mut payload = json!({
            "kind": kind,
            "version": version,
            "available": true,
            "unchanged": false,
            "units": units,
        });
        if kind == "data" {
            if let Some(root) = &data_root {
                payload["dataRoot"] = json!(root);
            }
        }
        let payload = Arc::new(payload);
        state.projections.insert(
            kind,
            CachedProjection {
                revision,
                data_root,
                payload: Arc::clone(&payload),
            },
        );
        payload
    }
}

/// `workspace.unit` payload (full, not slim).
fn describe_full(unit: &UnitRecord) -> Value {
    json!({
        "uri": unit.uri,
        "kind": unit.kind,
        "version": unit.version,
        "inputs": unit.inputs,
        "payload": unit.payload,
    })
}

fn slim_describe(unit: &UnitRecord) -> Value {
    let mut value = json!({ "uri": unit.uri });
    if unit.kind == "cases" {
        let (prefix, payload) = slim_cases(&unit.payload);
        if !prefix.is_empty() {
            value["keyPrefix"] = json!(prefix);
        }
        value["payload"] = payload;
    } else {
        value["payload"] = slim_data(&unit.payload);
    }
    value
}

fn slim_cases(payload: &Value) -> (String, Value) {
    let Some(items) = payload.get("cases").and_then(Value::as_array) else {
        return (String::new(), json!({ "cases": [] }));
    };
    let cases: Vec<&Value> = items.iter().filter(|item| item.is_object()).collect();
    let keys: Vec<String> = cases
        .iter()
        .map(|case| {
            case.get("key")
                .and_then(Value::as_str)
                .unwrap_or_default()
                .to_string()
        })
        .collect();
    let mut prefix = key_prefix(&keys);
    if !prefix.is_empty() && keys.iter().any(|key| key == &prefix) {
        // A key that *is* the prefix would project as an empty string.
        prefix.clear();
    }
    let slim: Vec<Value> = cases.iter().map(|case| slim_case(case, &prefix)).collect();
    (prefix, json!({ "cases": slim }))
}

fn slim_case(case: &Value, prefix: &str) -> Value {
    let key = case
        .get("key")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string();
    let projected_key = key.strip_prefix(prefix).unwrap_or(&key).to_string();
    let mut slim = Map::new();
    slim.insert("key".into(), json!(projected_key));
    if let Some(title) = case.get("title").and_then(Value::as_str) {
        if !title.is_empty() && title != case_leaf(&key).as_str() {
            slim.insert("title".into(), json!(title));
        }
    }
    if let Some(line) = case
        .get("locator")
        .and_then(|locator| locator.get("line"))
        .and_then(Value::as_i64)
    {
        if line > 0 {
            slim.insert("line".into(), json!(line));
        }
    }
    if let Some(end_line) = case
        .get("locator")
        .and_then(|locator| locator.get("endLine"))
        .and_then(Value::as_i64)
    {
        if end_line > 0
            && case
                .get("locator")
                .and_then(|locator| locator.get("line"))
                .and_then(Value::as_i64)
                .is_some_and(|line| line > 0 && end_line > line)
        {
            slim.insert("endLine".into(), json!(end_line));
        }
    }
    if let Some(traits) = case.get("traits").and_then(Value::as_object) {
        for field in ["feature", "story", "severity", "doc"] {
            if let Some(value) = traits.get(field).and_then(Value::as_str) {
                if !value.is_empty() {
                    slim.insert(field.into(), json!(value));
                }
            }
        }
        if let Some(skip) = traits.get("skip") {
            if skip.is_object() {
                slim.insert("skip".into(), skip.clone());
            }
        }
        if let Some(fixtures) = traits.get("fixtures").and_then(Value::as_array) {
            let fixtures: Vec<&str> = fixtures.iter().filter_map(Value::as_str).collect();
            if !fixtures.is_empty() {
                slim.insert("fixtures".into(), json!(fixtures));
            }
        }
        if let Some(tags) = traits.get("tags").and_then(Value::as_array) {
            let tags: Vec<&str> = tags.iter().filter_map(Value::as_str).collect();
            if !tags.is_empty() {
                slim.insert("tags".into(), json!(tags));
            }
        }
    }
    if let Some(target) = case.get("runTarget").and_then(Value::as_str) {
        if !target.is_empty() && target != key {
            slim.insert("runTarget".into(), json!(target));
        }
    }
    Value::Object(slim)
}

/// Longest common prefix cut at a `::`/`#`/`.`/`/` boundary.
fn key_prefix(keys: &[String]) -> String {
    if keys.len() < 2 || keys.iter().any(|key| key.is_empty()) {
        return String::new();
    }
    let mut common = keys[0].clone();
    for key in &keys[1..] {
        let mut index = 0;
        let left: Vec<char> = common.chars().collect();
        let right: Vec<char> = key.chars().collect();
        while index < left.len() && index < right.len() && left[index] == right[index] {
            index += 1;
        }
        common = left[..index].iter().collect();
        if common.is_empty() {
            return String::new();
        }
    }

    let mut cut = 0;
    for separator in ["::", "#", ".", "/"] {
        if let Some(found) = common.rfind(separator) {
            cut = cut.max(found + separator.len());
        }
    }
    let prefix = &common[..cut];
    if prefix.chars().count() >= 8 {
        prefix.to_string()
    } else {
        String::new()
    }
}

/// The name a reader derives when `title` is absent (same rule as the UI).
fn case_leaf(key: &str) -> String {
    let mut parts = key.split("::");
    let first = parts.next().unwrap_or_default();
    let rest: Vec<&str> = parts.collect();
    let qualname = if rest.is_empty() {
        first.to_string()
    } else {
        rest.join("::")
    };
    match qualname.rsplit_once('.') {
        Some((_head, leaf)) => leaf.to_string(),
        None => qualname,
    }
}

fn slim_data(payload: &Value) -> Value {
    let Some(groups) = payload.get("groups").and_then(Value::as_array) else {
        return json!({ "groups": [] });
    };
    let groups: Vec<Value> = groups
        .iter()
        .filter_map(Value::as_object)
        .map(slim_data_group)
        .collect();
    json!({ "groups": groups })
}

/// Projection of one validated data group.
///
/// `id` and `source` are only consumed through `workspace.unit`/`dataRoot`;
/// default-valued fields (`mapping`, `string`, `false`, `0`, empty text/list)
/// are implied by the v2 reader. `labels.env` and real issues stay because the
/// data page filters on them. `bindings` is always present: an empty array means
/// "bindings are known and there are none", while an absent field means unknown.
fn slim_data_group(group: &Map<String, Value>) -> Value {
    let mut slim = Map::new();
    if let Some(name) = group.get("name") {
        slim.insert("name".into(), name.clone());
    }
    if let Some(columns) = group.get("columns").and_then(Value::as_array) {
        let columns: Vec<Value> = columns
            .iter()
            .filter_map(Value::as_object)
            .map(|column| {
                let mut compact = Map::new();
                if let Some(name) = column.get("name") {
                    compact.insert("name".into(), name.clone());
                }
                if let Some(kind) = column.get("type").and_then(Value::as_str) {
                    if !kind.is_empty() && kind != "string" {
                        compact.insert("type".into(), json!(kind));
                    }
                }
                if column.get("secret").and_then(Value::as_bool) == Some(true) {
                    compact.insert("secret".into(), json!(true));
                }
                Value::Object(compact)
            })
            .collect();
        if !columns.is_empty() {
            slim.insert("columns".into(), Value::Array(columns));
        }
    }
    if let Some(count) = group.get("rowCount").and_then(Value::as_u64) {
        if count > 0 {
            slim.insert("rowCount".into(), json!(count));
        }
    }
    if let Some(labels) = group.get("labels") {
        if labels.as_object().is_some_and(|labels| !labels.is_empty()) {
            slim.insert("labels".into(), labels.clone());
        }
    }
    if let Some(issues) = group.get("issues") {
        if issues.as_array().is_some_and(|items| !items.is_empty()) {
            slim.insert("issues".into(), issues.clone());
        }
    }
    if let Some(desc) = group.get("desc").and_then(Value::as_str) {
        if !desc.is_empty() {
            slim.insert("desc".into(), json!(desc));
        }
    }
    if let Some(form) = group.get("form").and_then(Value::as_str) {
        if !form.is_empty() && form != "mapping" {
            slim.insert("form".into(), json!(form));
        }
    }
    let bindings: Vec<Value> = group
        .get("bindings")
        .and_then(Value::as_array)
        .map(|items| items.iter().filter_map(slim_binding).collect())
        .unwrap_or_default();
    slim.insert("bindings".into(), Value::Array(bindings));
    Value::Object(slim)
}

fn slim_binding(binding: &Value) -> Option<Value> {
    let binding = binding.as_object()?;
    let mut slim = Map::new();
    for key in ["testFile", "testName"] {
        if let Some(value) = binding.get(key) {
            slim.insert(key.into(), value.clone());
        }
    }
    if let Some(class_name) = binding.get("className").and_then(Value::as_str) {
        if !class_name.is_empty() {
            slim.insert("className".into(), json!(class_name));
        }
    }
    if let Some(line) = binding.get("markerLine").and_then(Value::as_u64) {
        if line > 0 {
            slim.insert("markerLine".into(), json!(line));
        }
    }
    for key in ["params", "fixtures"] {
        if let Some(values) = binding.get(key).and_then(Value::as_array) {
            if !values.is_empty() {
                slim.insert(key.into(), Value::Array(values.clone()));
            }
        }
    }
    Some(Value::Object(slim))
}

// ---------------------------------------------------------------------------
// Service
// ---------------------------------------------------------------------------

/// One open workspace: projections + the lazy analyzer behind them.
pub struct Workspace {
    project: Arc<HostProject>,
    python: Option<PathBuf>,
    index: WorkspaceIndex,
    adapter: AdapterSupervisor,
    loaded: Mutex<bool>,
    diagnostics: Mutex<Vec<Value>>,
    opened: Mutex<bool>,
    /// Analyzer cache namespace (`id:schema:entryHash:python`); a change
    /// invalidates every cached unit, exactly like the sidecar.
    namespace: Mutex<Option<String>>,
    sink: Mutex<Option<Arc<dyn Fn(&str, Value) + Send + Sync>>>,
    watcher: Mutex<Option<Arc<super::watch::PollingWatcher>>>,
    runs: Mutex<Option<Arc<super::run::RunService>>>,
    opened_at: String,
    analysis_lock: Mutex<()>,
}

impl Workspace {
    pub fn new(project: Arc<HostProject>, python: Option<PathBuf>) -> Self {
        Self {
            project,
            python,
            index: WorkspaceIndex::default(),
            adapter: AdapterSupervisor::default(),
            loaded: Mutex::new(false),
            diagnostics: Mutex::new(Vec::new()),
            opened: Mutex::new(false),
            namespace: Mutex::new(None),
            sink: Mutex::new(None),
            watcher: Mutex::new(None),
            runs: Mutex::new(None),
            opened_at: now_iso8601(),
            analysis_lock: Mutex::new(()),
        }
    }

    pub fn index(&self) -> &WorkspaceIndex {
        &self.index
    }

    pub fn project(&self) -> &Arc<HostProject> {
        &self.project
    }

    fn available(&self) -> [(&'static str, bool); 4] {
        match self.project.engine.as_ref() {
            Some(manifest) => [
                ("cases", manifest.has("cases")),
                ("data", manifest.has("data")),
                ("run", manifest.has("run")),
                ("edit", manifest.has("edit")),
            ],
            None => [
                ("cases", false),
                ("data", false),
                ("run", false),
                ("edit", false),
            ],
        }
    }

    fn available_map(&self) -> Value {
        let available = self.available();
        let mut map = Map::new();
        for (kind, enabled) in available {
            map.insert(kind.to_string(), json!(enabled));
        }
        Value::Object(map)
    }

    fn has(&self, kind: &str) -> bool {
        self.available()
            .iter()
            .any(|(name, enabled)| *name == kind && *enabled)
    }

    pub fn versions(&self) -> Value {
        self.index.versions()
    }

    fn workspace_id(&self) -> String {
        format!("v2:{}", self.project.root.to_string_lossy())
    }

    fn workspace_version(&self) -> String {
        format!(
            "cases:{}-data:{}",
            self.index.version("cases"),
            self.index.version("data")
        )
    }

    fn roots_value(&self) -> Value {
        let roots: Vec<Value> = self
            .project
            .file
            .roots
            .iter()
            .map(|root| json!({ "id": root.id, "kind": root.kind, "path": root.path }))
            .collect();
        Value::Array(roots)
    }

    fn data_root(&self) -> String {
        self.project
            .file
            .roots
            .iter()
            .find(|root| root.kind == "testData")
            .map(|root| {
                let path = root.path.replace('\\', "/");
                let path = path.trim_matches('/');
                if path.is_empty() || path == "." {
                    String::new()
                } else {
                    path.to_string()
                }
            })
            .unwrap_or_default()
    }

    /// Resolve the interpreter used for `{python}`.
    pub fn python_string(&self) -> String {
        if let Some(python) = &self.python {
            return python.to_string_lossy().to_string();
        }
        let store = super::project_config::ProjectConfigStore::new(&self.project.app_data);
        if let Some(configured) = store
            .get(&self.project.root)
            .and_then(|config| config.python)
        {
            return configured;
        }
        let engine_root = self
            .project
            .engine
            .as_ref()
            .map(|manifest| manifest.root().to_path_buf());
        python::resolve_python(&self.project.root, engine_root.as_deref())
            .map(|path| path.to_string_lossy().to_string())
            .unwrap_or_else(|| "python".to_string())
    }

    /// The `workspace.open` payload.
    pub fn open(&self) -> Value {
        *self
            .opened
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner()) = true;
        let manifest = self.project.engine.as_ref();
        let python = manifest.map(|_| self.python_string());
        json!({
            "schemaVersion": 2,
            "workspaceId": self.workspace_id(),
            "projectRoot": self.project.root.to_string_lossy(),
            "python": python,
            "engine": manifest.map(|manifest| json!({
                "id": manifest.id,
                "version": manifest.version,
                "root": manifest.root().to_string_lossy(),
                "profile": manifest.profile(),
            })),
            "roots": self.roots_value(),
            "available": self.available_map(),
            "version": self.versions(),
            "workspaceVersion": self.workspace_version(),
            "watching": self.watching(),
        })
    }

    /// The `workspace.delta` / `workspace.changed` payload.
    pub fn delta(&self, since: Option<&Value>, reason: &str) -> Value {
        let versions = self.versions();
        let mut changed = Map::new();
        for kind in KINDS {
            let version = versions.get(kind).and_then(Value::as_str).unwrap_or("v0");
            let previous = since
                .and_then(|since| since.get(kind))
                .and_then(Value::as_str);
            if previous != Some(version) {
                changed.insert(kind.to_string(), json!(true));
            }
        }
        json!({
            "workspaceId": self.workspace_id(),
            "workspaceVersion": self.workspace_version(),
            "ts": now_iso8601_ms(),
            "reason": reason,
            "versions": versions,
            "changed": changed,
        })
    }

    /// The `workspace.status` payload.
    pub fn status(&self) -> Value {
        let opened = *self
            .opened
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        let manifest = self.project.engine.as_ref();
        let analyzer = self.adapter.status();
        let loaded = *self
            .loaded
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        let diagnostics = self
            .diagnostics
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .len();
        json!({
            "mode": "v2",
            "opened": opened,
            "available": self.available_map(),
            "counts": self.index.counts(),
            "version": self.versions(),
            "engine": manifest.map(|manifest| json!(manifest.id)),
            "executionMode": manifest.map(|manifest| json!(manifest.execution.mode)),
            "namespace": self
                .namespace
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner())
                .clone()
                .map(Value::String)
                .unwrap_or(Value::Null),
            "manifest": manifest.map(|manifest| json!({
                "id": manifest.id,
                "version": manifest.version,
                "analysisSchema": manifest.analysis.as_ref().map(|analysis| analysis.schema),
            })),
            "analyzer": {
                "state": if analyzer.status == "ready" { "running" } else { "idle" },
                "loaded": loaded,
                "engine": analyzer.engine_id,
                "protocol": analyzer.protocol,
                "diagnostics": diagnostics,
                "lastError": analyzer.error.map(|error| json!({
                    "code": error.code,
                    "message": error.message,
                })),
            },
            "watch": self.watch_status(),
            "diagnostics": diagnostics,
            "ledger": Ledger::new(&self.project.app_data, self.engine_id()).stats(),
        })
    }

    /// The `workspace.get` payload for one kind.
    ///
    /// The returned `Arc` is shared with the revision cache; callers serialize
    /// it by reference and must not assume they own a fresh tree.
    pub fn get(&self, kind: &str, since: Option<&str>) -> Result<Arc<Value>, HostError> {
        let Some(kind) = KINDS.iter().find(|item| **item == kind).copied() else {
            return Err(HostError::new(
                "E_UNSUPPORTED",
                format!("未知的投影类型：{kind}"),
            ));
        };
        if !self.has(kind) {
            let version = self.index.version(kind);
            return Ok(Arc::new(json!({
                "kind": kind,
                "version": version,
                "available": false,
                "unchanged": since == Some(version.as_str()),
                "units": [],
            })));
        }
        self.ensure_loaded()?;
        let data_root = (kind == "data").then(|| self.data_root());
        Ok(self
            .index
            .projection_with_root(kind, since, data_root.as_deref()))
    }

    /// The full record for one unit.
    pub fn unit(&self, uri: &str) -> Result<Value, HostError> {
        match self.index.unit(uri) {
            Some(unit) => Ok(describe_full(&unit)),
            None => Err(HostError::new(
                "E_NOT_FOUND",
                format!("工作区没有 unit：{uri}"),
            )),
        }
    }

    /// Lazy data rows from the analyzer (`rows`).
    pub fn rows(&self, groups: &[Value]) -> Result<Value, HostError> {
        if !self.has("data") {
            return Ok(empty_rows(groups));
        }
        self.ensure_loaded()?;
        let Some(client) = self.client()? else {
            return Ok(empty_rows(groups));
        };
        let groups: Vec<Value> = groups.to_vec();
        client
            .request("rows", json!({ "groups": groups }), Duration::from_secs(30))
            .map_err(adapter_error)
    }

    /// `workspace.refresh`: clear the selected kinds, re-analyze, and return the
    /// delta (same shape as `workspace.delta`, `reason: "refresh"`).
    ///
    /// `kinds = None` or an empty list means both analysis kinds; an explicit
    /// list is filtered, so a caller that only names host-side domains rebuilds
    /// nothing (and `changed` is `{}`).
    pub fn refresh_delta(&self, kinds: Option<&[String]>) -> Result<Value, HostError> {
        let selected: Vec<&'static str> = match kinds {
            None => KINDS.to_vec(),
            Some(raw) if raw.is_empty() => KINDS.to_vec(),
            Some(raw) => raw
                .iter()
                .filter_map(|kind| KINDS.iter().find(|item| **item == kind.as_str()).copied())
                .collect(),
        };
        let before = self.versions();
        for kind in &selected {
            self.index.clear(Some(kind));
        }
        *self
            .loaded
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner()) = false;
        if !selected.is_empty() {
            self.ensure_loaded()?;
        }

        let versions = self.versions();
        let mut changed = Map::new();
        for kind in KINDS {
            if !selected.contains(&kind) {
                continue;
            }
            if before.get(kind) != versions.get(kind) {
                changed.insert(kind.to_string(), json!(true));
            }
        }
        Ok(json!({
            "workspaceId": self.workspace_id(),
            "workspaceVersion": self.workspace_version(),
            "ts": now_iso8601_ms(),
            "reason": "refresh",
            "versions": versions,
            "changed": changed,
        }))
    }

    /// `workspace.data.rows`: lazy parameter rows for up to 100 groups.
    pub fn data_rows(&self, ids: &[String], offset: u64, limit: u64) -> Result<Value, HostError> {
        let version = self.index.version("data");
        if ids.is_empty() || !self.has("data") {
            return Ok(json!({ "version": version, "groups": {} }));
        }
        self.ensure_loaded()?;
        let Some(client) = self.client()? else {
            return Ok(json!({ "version": self.index.version("data"), "groups": {} }));
        };
        let groups: Vec<Value> = ids
            .iter()
            .map(|id| json!({ "id": id, "offset": offset, "limit": limit }))
            .collect();
        let raw = client
            .request("rows", json!({ "groups": groups }), Duration::from_secs(30))
            .map_err(adapter_error)?;

        let mut out = Map::new();
        if let Some(groups) = raw.get("groups").and_then(Value::as_object) {
            for (id, entry) in groups {
                let columns: Vec<String> = entry
                    .get("columns")
                    .and_then(Value::as_array)
                    .map(|items| {
                        items
                            .iter()
                            .filter_map(|column| {
                                column
                                    .get("name")
                                    .and_then(Value::as_str)
                                    .map(str::to_string)
                            })
                            .collect()
                    })
                    .unwrap_or_default();
                let rows: Vec<Value> = entry
                    .get("rows")
                    .and_then(Value::as_array)
                    .map(|items| {
                        items
                            .iter()
                            .map(|row| {
                                if row.is_object() {
                                    row.clone()
                                } else if let Some(values) = row.as_array() {
                                    let mut object = Map::new();
                                    for (index, column) in columns.iter().enumerate() {
                                        object.insert(
                                            column.clone(),
                                            values.get(index).cloned().unwrap_or(Value::Null),
                                        );
                                    }
                                    Value::Object(object)
                                } else {
                                    row.clone()
                                }
                            })
                            .collect()
                    })
                    .unwrap_or_default();
                out.insert(id.clone(), Value::Array(rows));
            }
        }
        Ok(json!({
            "version": self.index.version("data"),
            "groups": Value::Object(out),
        }))
    }

    /// `watch.status` shape (the `running` flag is false: runs are not hosted yet).
    pub fn watch_status(&self) -> Value {
        let watcher = self
            .watcher
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .clone();
        match watcher {
            Some(watcher) => {
                let mut status = watcher.status();
                if let Some(object) = status.as_object_mut() {
                    object.insert("running".into(), json!(false));
                }
                status
            }
            None => json!({
                "watching": false,
                "intervalMs": 0,
                "debounceMs": 0,
                "seq": 0,
                "pending": 0,
                "truncated": false,
                "lastEventAt": Value::Null,
                "roots": [],
                "running": false,
            }),
        }
    }

    /// `workspace.diagnostics` payload.
    pub fn diagnostics(&self) -> Value {
        let items = self
            .diagnostics
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .clone();
        json!({
            "version": self.index.version("cases"),
            "items": items,
        })
    }

    /// `workspace.runs` / `run.history`: the run-ledger document, read-only.
    ///
    /// The ledger is still written by the Python host, so the Rust side reads the
    /// same files; `limit` is clamped to 1..=200 like the RPC layer.
    pub fn runs(&self, limit: usize, since: Option<&str>) -> Value {
        Ledger::new(&self.project.app_data, self.engine_id()).index(limit.clamp(1, 200), since)
    }

    /// `run.list`: recent ledger runs plus the currently executing run id.
    pub fn recent_runs(&self, limit: usize) -> Value {
        let limit = limit.clamp(1, 200);
        let engine = self.engine_id();
        let ledger = Ledger::new(&self.project.app_data, engine.clone());
        let mut runs = if engine.is_empty() {
            ledger.history(limit, 0)
        } else {
            ledger.list(&engine, limit, 0).unwrap_or_default()
        };
        for run in runs.iter_mut() {
            let status = super::run::ui_status(run);
            run["status"] = json!(status);
        }
        let active = self
            .runs
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .clone()
            .and_then(|service| service.active_run_id());
        json!({ "runs": runs, "activeRunId": active })
    }

    /// `run.latest`: `{run}` for the current engine (or `null`).
    pub fn latest_run(&self) -> Value {
        let engine = self.engine_id();
        let ledger = Ledger::new(&self.project.app_data, engine.clone());
        let mut run = if engine.is_empty() {
            ledger.history(1, 0).into_iter().next()
        } else {
            ledger.latest(&engine).unwrap_or(None)
        };
        if let Some(run) = run.as_mut() {
            let status = super::run::ui_status(run);
            run["status"] = json!(status);
        }
        json!({ "run": run })
    }

    /// `project.roots`: the read/write boundary, including the engine root.
    pub fn project_roots(&self) -> Value {
        json!({
            "schemaVersion": 2,
            "projectRoot": self.project.root.to_string_lossy(),
            "roots": self
                .project
                .policy
                .rules()
                .iter()
                .map(|rule| rule.describe())
                .collect::<Vec<_>>(),
        })
    }

    pub fn project_id(&self) -> String {
        let mut text = self.project.root.to_string_lossy().into_owned();
        if cfg!(windows) {
            text = text.to_lowercase();
        }
        let digest = Sha256::digest(text.as_bytes());
        digest
            .iter()
            .take(6)
            .map(|byte| format!("{byte:02x}"))
            .collect()
    }

    fn engine_summary(&self) -> Option<Value> {
        let manifest = self.project.engine.as_ref()?;
        let mut capabilities = manifest.capabilities();
        capabilities.sort_unstable();
        Some(json!({
            "id": manifest.id,
            "name": manifest.name,
            "version": manifest.version,
            "kind": manifest.kind,
            "root": manifest.root().to_string_lossy(),
            "profile": manifest.profile(),
            "runnable": manifest.has("run"),
            "editable": manifest.has("edit"),
            "capabilities": capabilities,
        }))
    }

    pub fn project_summary(&self) -> Value {
        // The descriptor is legacy/optional now. Report it only when the file
        // actually exists (external engine override or a project created by an
        // older version), never as a synthesized "generated" file.
        let descriptor = super::project::load_project_file(&self.project.root)
            .ok()
            .flatten();
        let project_roots: Vec<&super::paths::RootRule> =
            self.project.policy.project_rules().collect();
        json!({
            "id": self.project_id(),
            "name": self.project.root.file_name().map(|name| name.to_string_lossy().into_owned()).unwrap_or_else(|| self.project.root.to_string_lossy().into_owned()),
            "root": self.project.root.to_string_lossy(),
            "projectFileV2": descriptor.as_ref().map(|file| file.describe()),
            "schemaVersion": 2,
            "engine": self.engine_summary(),
            "python": self.python_string(),
            "roots": project_roots.iter().map(|rule| rule.describe()).collect::<Vec<_>>(),
            "git": self.project.git_status(),
            "openedAt": self.opened_at,
        })
    }

    fn project_config_value(&self) -> Value {
        describe_project_config(&self.project.root, &self.project.app_data)
    }

    /// `project.info`: project (including its engine facts) + config + recent state.
    ///
    /// Engine metadata lives only at `project.engine`; the old duplicate
    /// top-level `engine` object was removed.
    pub fn project_info(&self) -> Value {
        let mut state =
            super::session_state::SessionState::load(super::session_state::default_path())
                .describe();
        if state.get("warning").map(Value::is_null).unwrap_or(false) {
            state.as_object_mut().map(|object| object.remove("warning"));
        }
        json!({
            "schemaVersion": 2,
            "project": self.project_summary(),
            "config": self.project_config_value(),
            "state": state,
        })
    }

    /// `project.config.set`: validate roots/interpreter and persist the
    /// machine-local config.
    pub fn save_project_config(
        &self,
        roots: &[Value],
        python: Option<Option<String>>,
    ) -> Result<Value, HostError> {
        save_project_config_at(&self.project.root, &self.project.app_data, roots, python)
    }

    /// `project.validate` for the currently open project (read-only checks).
    pub fn validate_project(&self) -> Value {
        let mut checks: Vec<Value> = Vec::new();
        macro_rules! check {
            ($name:expr, $ok:expr, $message:expr, $detail:expr, $fail:expr, $warn:expr $(,)?) => {{
                let mut item = Map::new();
                item.insert("name".into(), json!($name));
                item.insert(
                    "status".into(),
                    json!(if $ok {
                        "ok"
                    } else if $warn {
                        "warn"
                    } else {
                        "error"
                    }),
                );
                item.insert(
                    "message".into(),
                    json!(if $ok {
                        $message
                    } else {
                        $fail.unwrap_or($message)
                    }),
                );
                if let Some(detail) = $detail.filter(|detail: &String| !detail.is_empty()) {
                    item.insert("detail".into(), json!(detail));
                }
                checks.push(Value::Object(item));
            }};
        }
        check!(
            "root",
            true,
            "项目目录存在".to_string(),
            Some(self.project.root.to_string_lossy().into_owned()),
            None,
            false,
        );
        // Legacy descriptor: checked only when it exists. The product no
        // longer generates it; app-data configuration is the source of truth.
        let descriptor = super::project::load_project_file(&self.project.root)
            .ok()
            .flatten();
        if let Some(file) = &descriptor {
            check!(
                "projectFile",
                true,
                format!("{} 可读", super::project::PROJECT_RELATIVE),
                Some(file.path.to_string_lossy().into_owned()),
                None,
                false,
            );
        }
        let manifest = self.project.engine.as_ref();
        let mut python: Option<String> = None;
        if let Some(manifest) = manifest {
            let where_text = if manifest.root() != self.project.root
                && manifest.root().starts_with(&self.project.root)
            {
                "（项目内）"
            } else {
                ""
            };
            check!(
                "engine",
                true,
                format!("引擎 {} {}{where_text}", manifest.id, manifest.version),
                Some(manifest.root().to_string_lossy().into_owned()),
                None,
                false,
            );
            let resolved = self.python_string();
            check!(
                "python",
                Path::new(&resolved).is_file(),
                format!("解释器 {resolved}"),
                Some(resolved.clone()),
                Some(format!("解释器不存在：{resolved}")),
                false,
            );
            for tool in super::preflight::check_tools(manifest, &resolved, Duration::from_secs(8)) {
                check!(
                    &format!("tool:{}", tool.name),
                    tool.ok,
                    tool.message.clone(),
                    tool.detail.clone(),
                    None,
                    false,
                );
            }
            python = Some(resolved);
        } else {
            checks.push(json!({
                "name": "engine",
                "status": "warn",
                "message": "没有可用的 pytest 引擎：当前以只读方式打开（检查项目根或随包引擎）",
            }));
        }
        for root in &self.project.file.roots {
            let target = self.project.root.join(&root.path);
            check!(
                &format!("root:{}", root.id),
                target.is_dir(),
                format!("根 {} 存在", root.id),
                Some(target.to_string_lossy().into_owned()),
                Some(format!("根 {} 不存在", root.id)),
                false,
            );
        }
        if self.project.file.roots.is_empty() {
            checks.push(json!({
                "name": "roots",
                "status": "warn",
                "message": "项目没有声明任何根",
            }));
        }
        if let Some(config) = super::pytest_config::read_pytest_config(&self.project.root) {
            let relative = config
                .path
                .strip_prefix(&self.project.root)
                .map(|relative| {
                    relative
                        .components()
                        .map(|component| component.as_os_str().to_string_lossy())
                        .collect::<Vec<_>>()
                        .join("/")
                })
                .unwrap_or_else(|_| {
                    config
                        .path
                        .file_name()
                        .map(|name| name.to_string_lossy().into_owned())
                        .unwrap_or_default()
                });
            if let Some(junitxml) = config.junitxml.as_deref() {
                checks.push(json!({
                    "name": "pytestConfig",
                    "status": "warn",
                    "message": format!(
                        "{relative} 的 addopts 已声明 --junitxml={junitxml}；应用运行时会追加自己的 --junitxml（后加生效），直接运行 pytest 不受影响"
                    ),
                    "detail": if config.addopts.is_empty() {
                        config.path.to_string_lossy().into_owned()
                    } else {
                        config.addopts.chars().take(300).collect::<String>()
                    },
                }));
            } else {
                check!(
                    "pytestConfig",
                    true,
                    format!("pytest 配置可读（{relative}）"),
                    Some(config.path.to_string_lossy().into_owned()),
                    None,
                    false,
                );
            }
        }
        let legacy = super::project::legacy_project_file_path(&self.project.root);
        if legacy.is_file() {
            checks.push(json!({
                "name": "legacyProjectFile",
                "status": "warn",
                "message": format!("根目录的 {} 已不再读取（配置生成在 {}）", super::project::PROJECT_FILE, super::project::PROJECT_RELATIVE),
                "detail": legacy.to_string_lossy(),
            }));
        }
        let git = self.project.git_status();
        let available = git
            .get("available")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        check!(
            "git",
            available,
            "Git 仓库可读".to_string(),
            (!available)
                .then(|| git
                    .get("reason")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string())
                .filter(|reason| !reason.is_empty()),
            Some("不是 Git 仓库（不阻断）".to_string()),
            true,
        );
        let valid = checks
            .iter()
            .all(|check| check.get("status").and_then(Value::as_str) != Some("error"));
        json!({
            "valid": valid,
            "root": self.project.root.to_string_lossy(),
            "schemaVersion": 2,
            "projectFileV2": descriptor.as_ref().map(|file| file.describe()),
            "python": python,
            "checks": checks,
            "git": git,
        })
    }

    /// `project.python.detect` for the currently open project.
    pub fn detect_python(&self) -> Value {
        let configured = super::project_config::ProjectConfigStore::new(&self.project.app_data)
            .get(&self.project.root)
            .and_then(|config| config.python);
        let engine_root = self.project.engine.as_ref().map(|manifest| manifest.root());
        let mut value =
            super::python_detect::detect(&self.project.root, engine_root, configured.as_deref());
        value["schemaVersion"] = json!(2);
        value["root"] = json!(self.project.root.to_string_lossy());
        value
    }

    pub fn case_templates(&self) -> Value {
        let Some(manifest) = self.project.engine.as_ref() else {
            return json!({ "schemaVersion": 2, "create": false, "templates": [] });
        };
        if !manifest.has("create") {
            return json!({ "schemaVersion": 2, "create": false, "templates": [] });
        }
        let rules: Vec<_> = self.project.policy.project_rules().collect();
        let templates: Vec<Value> = manifest
            .authoring
            .create
            .iter()
            .map(|template| {
                let roots: Vec<Value> = rules
                    .iter()
                    .filter(|rule| rule.kind == template.root_kind)
                    .map(|rule| {
                        json!({
                            "id": rule.id,
                            "path": rule.relative,
                            "writable": rule.writable,
                        })
                    })
                    .collect();
                let fields: Vec<Value> = template
                    .fields
                    .iter()
                    .map(|field| {
                        let mut map = Map::new();
                        map.insert("name".into(), json!(field.name));
                        map.insert("type".into(), json!(field.type_name));
                        map.insert("required".into(), json!(field.required));
                        if let Some(default) = &field.default {
                            map.insert("default".into(), default.clone());
                        }
                        if let Some(label) = &field.label {
                            map.insert("label".into(), json!(label));
                        }
                        if let Some(help) = &field.help {
                            map.insert("help".into(), json!(help));
                        }
                        Value::Object(map)
                    })
                    .collect();
                json!({
                    "id": template.id,
                    "name": template.name,
                    "template": template.template,
                    "target": template.target,
                    "rootKind": template.root_kind,
                    "roots": roots,
                    "fields": fields,
                })
            })
            .collect();
        json!({
            "schemaVersion": 2,
            "create": !templates.is_empty(),
            "templates": templates,
        })
    }

    pub fn case_create(
        &self,
        template_id: &str,
        fields: &Map<String, Value>,
        target: Option<&str>,
        root_id: Option<&str>,
    ) -> Result<Value, HostError> {
        let Some(manifest) = self.project.engine.as_ref() else {
            return Err(HostError::new(
                "E_ENGINE_NOT_FOUND",
                "当前项目没有可用的 pytest 引擎，不能新建用例",
            ));
        };
        if !manifest.has("create") {
            return Err(HostError::new(
                "E_NOT_AUTHORABLE",
                "该引擎没有提供 authoring.create",
            ));
        }
        let Some(template) = manifest
            .authoring
            .create
            .iter()
            .find(|template| template.id == template_id)
        else {
            return Err(HostError::new(
                "E_NOT_AUTHORABLE",
                format!("引擎没有提供模板：{template_id}"),
            ));
        };
        let mut values: BTreeMap<String, String> = BTreeMap::new();
        for (key, value) in fields {
            if let Some(value) = value.as_str() {
                values.insert(key.clone(), value.to_string());
            } else if value.is_number() {
                values.insert(key.clone(), value.to_string());
            } else {
                return Err(HostError::new(
                    "E_VALIDATION",
                    format!("模板字段 {key} 必须是字符串或数字"),
                ));
            }
        }
        for field in &template.fields {
            if !values.contains_key(&field.name) {
                if let Some(default) = &field.default {
                    let value = default
                        .as_str()
                        .map(str::to_string)
                        .unwrap_or_else(|| default.to_string());
                    values.insert(field.name.clone(), value);
                }
            }
            if field.required && values.get(&field.name).is_none_or(|v| v.is_empty()) {
                return Err(HostError::new(
                    "E_VALIDATION",
                    format!("缺少模板字段：{}", field.name),
                ));
            }
            // Optional fields participate in target/template rendering too;
            // an absent value is an empty string, never a leftover placeholder.
            values.entry(field.name.clone()).or_insert_with(String::new);
        }
        let title = values
            .get("title")
            .filter(|value| !value.trim().is_empty())
            .cloned()
            .unwrap_or_else(|| template.name.clone());
        let name = values
            .get("name")
            .filter(|value| !value.trim().is_empty())
            .cloned()
            .unwrap_or_else(|| {
                let slug = slug(&title);
                if slug.is_empty() {
                    "case".to_string()
                } else {
                    slug
                }
            });
        values.insert("title".into(), title);
        values.insert("name".into(), name);
        let target_text = target.unwrap_or(&template.target);
        let relative = render_target(target_text, &values)
            .map_err(|message| HostError::new("E_VALIDATION", message))?;
        let candidates: Vec<_> = self
            .project
            .policy
            .project_rules()
            .filter(|rule| rule.kind == template.root_kind)
            .collect();
        let root_id = match root_id {
            Some(root_id) => {
                if !candidates.iter().any(|rule| rule.id == root_id) {
                    return Err(HostError::new(
                        "E_NOT_AUTHORABLE",
                        format!("根 {root_id} 不是模板声明的 {} 根", template.root_kind),
                    ));
                }
                root_id.to_string()
            }
            None => match candidates.len() {
                0 => {
                    return Err(HostError::new(
                        "E_NOT_AUTHORABLE",
                        format!("项目没有 {} 根，无法新建", template.root_kind),
                    ))
                }
                1 => candidates[0].id.clone(),
                _ => {
                    return Err(HostError::new(
                        "E_NOT_AUTHORABLE",
                        format!("存在多个 {} 根，请指定 rootId", template.root_kind),
                    )
                    .with_detail(
                        serde_json::to_string(
                            &candidates.iter().map(|rule| &rule.id).collect::<Vec<_>>(),
                        )
                        .unwrap_or_default(),
                    ))
                }
            },
        };
        let resolved = self
            .project
            .policy
            .resolve_write(Some(&root_id), relative.trim_start_matches("./"))
            .map_err(|error| error.to_host_error())?;
        if resolved.path.exists() {
            return Err(HostError::new(
                "E_CONFLICT",
                format!("目标已存在：{relative}"),
            ));
        }
        let template_path = manifest.root().join(&template.template);
        if !template_path.starts_with(manifest.root()) {
            return Err(HostError::new("E_OUTSIDE_ROOT", "模板路径越界"));
        }
        let source = std::fs::read_to_string(&template_path).map_err(|error| {
            HostError::new(
                "E_NOT_FOUND",
                format!("模板文件不可读：{}（{error}）", template.template),
            )
        })?;
        let payload = render_template(&source, &values);
        let project_path = self
            .project
            .policy
            .project_relative(&resolved.root_id, &resolved.relative)
            .replace('\\', "/");
        if manifest.has("validate") && manifest.authoring.validate_level != "none" {
            let validation = self.case_validate(
                &project_path,
                Some(&payload),
                Some(&manifest.authoring.validate_level),
                Some(&resolved.root_id),
            )?;
            let diagnostics = validation
                .get("diagnostics")
                .and_then(Value::as_array)
                .cloned()
                .unwrap_or_default();
            if let Some(error) = diagnostics.iter().find(|diagnostic| {
                diagnostic.get("severity").and_then(Value::as_str) == Some("error")
            }) {
                let message = error
                    .get("message")
                    .and_then(Value::as_str)
                    .unwrap_or("生成内容未通过校验");
                let line = error.get("line").and_then(Value::as_i64).unwrap_or(0);
                let column = error.get("column").and_then(Value::as_i64).unwrap_or(0);
                return Err(HostError::new(
                    "E_VALIDATION",
                    format!("生成的用例未通过校验：第 {line} 行第 {column} 列：{message}"),
                )
                .with_detail(
                    serde_json::to_string(&diagnostics).unwrap_or_else(|_| "[]".to_string()),
                ));
            }
        }
        let payload = self.project.fs_write_text(
            Some(&resolved.root_id),
            &resolved.relative,
            &payload,
            None,
            false,
        )?;
        Ok(json!({
            "schemaVersion": 2,
            "rootId": resolved.root_id,
            "path": project_path,
            "version": payload.get("version").cloned().unwrap_or(Value::Null),
            "templateId": template.id,
        }))
    }

    pub fn case_validate(
        &self,
        path: &str,
        text: Option<&str>,
        level: Option<&str>,
        root_id: Option<&str>,
    ) -> Result<Value, HostError> {
        let Some(manifest) = self.project.engine.as_ref() else {
            return Ok(json!({
                "ok": true,
                "diagnostics": [],
                "skipped": true,
                "reason": "该引擎没有 validate 能力",
            }));
        };
        if !manifest.has("validate") {
            return Ok(json!({
                "ok": true,
                "diagnostics": [],
                "skipped": true,
                "reason": "该引擎没有 validate 能力",
            }));
        }
        let resolved = self
            .project
            .policy
            .resolve(root_id, path)
            .map_err(|error| error.to_host_error())?;
        let text = match text {
            Some(text) => text.to_string(),
            None => self
                .project
                .fs_read_text(Some(&resolved.root_id), &resolved.relative)?
                .get("text")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string(),
        };
        let level = level
            .filter(|level| ["syntax", "collect", "none"].contains(level))
            .map(str::to_string)
            .unwrap_or_else(|| manifest.authoring.validate_level.clone());
        if level == "none" {
            return Ok(json!({
                "ok": true,
                "diagnostics": [],
                "skipped": true,
                "reason": "level=none",
            }));
        }
        let uri = self
            .project
            .policy
            .project_relative(&resolved.root_id, &resolved.relative);
        let Some(client) = self.client()? else {
            return Err(HostError::new("E_ENGINE_UNAVAILABLE", "引擎适配器不可用"));
        };
        let timeout = Duration::try_from_secs_f64(manifest.authoring.validate_timeout_sec)
            .unwrap_or_else(|_| Duration::from_secs(10));
        let response = client
            .request(
                "validate",
                json!({ "files": [{ "uri": uri, "text": text }], "level": level }),
                timeout,
            )
            .map_err(adapter_error)?;
        let diagnostics = response
            .get("diagnostics")
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default();
        let ok = !diagnostics
            .iter()
            .any(|diagnostic| diagnostic.get("severity").and_then(Value::as_str) == Some("error"));
        Ok(json!({
            "ok": ok,
            "level": level,
            "path": uri,
            "diagnostics": diagnostics,
        }))
    }

    /// Save an unsaved-editor draft.
    pub fn draft_save(
        &self,
        path: &str,
        text: &str,
        version: Option<&str>,
    ) -> Result<Value, HostError> {
        let saved = super::draft::DraftStore::new(&self.project.app_data).save(
            &self.project_id(),
            path,
            text,
            version,
        )?;
        Ok(json!({ "draft": saved }))
    }

    pub fn draft_get(&self, path: &str) -> Value {
        json!({
            "draft": super::draft::DraftStore::new(&self.project.app_data)
                .get(&self.project_id(), path),
        })
    }

    pub fn draft_list(&self) -> Value {
        json!({
            "drafts": super::draft::DraftStore::new(&self.project.app_data)
                .list(&self.project_id()),
        })
    }

    pub fn draft_clear(&self, path: &str) -> Result<Value, HostError> {
        let cleared =
            super::draft::DraftStore::new(&self.project.app_data).clear(&self.project_id(), path);
        Ok(json!({ "cleared": cleared }))
    }

    /// `project.python.repair`: pick a working interpreter (and optionally
    /// install pytest into it), then persist the choice.
    pub fn repair_python(&self, install: bool) -> Result<Value, HostError> {
        let store = super::project_config::ProjectConfigStore::new(&self.project.app_data);
        let config = store.get(&self.project.root);
        let previous = config.as_ref().and_then(|config| config.python.clone());
        let detected = self.detect_python();
        let candidates = detected
            .get("candidates")
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default();
        let manifest = self.project.engine.as_ref();
        let needs_pytest = manifest
            .map(|manifest| {
                manifest
                    .runtime
                    .tools
                    .iter()
                    .any(|tool| tool.name == "pytest")
            })
            .unwrap_or(false);
        let usable: Vec<&Value> = candidates
            .iter()
            .filter(|candidate| {
                candidate
                    .get("ok")
                    .and_then(Value::as_bool)
                    .unwrap_or(false)
            })
            .collect();
        let preferred: Vec<&&Value> = if needs_pytest {
            usable
                .iter()
                .filter(|candidate| candidate.get("pytest").and_then(Value::as_str).is_some())
                .collect()
        } else {
            usable.iter().collect()
        };
        let chosen = preferred
            .first()
            .copied()
            .copied()
            .or_else(|| usable.first().copied());
        let Some(chosen) = chosen else {
            return Ok(json!({
                "schemaVersion": 2,
                "ok": false,
                "root": self.project.root.to_string_lossy(),
                "previousPython": previous,
                "python": Value::Null,
                "changed": false,
                "installed": false,
                "checks": [],
                "candidates": candidates,
                "message": "没有找到可用的 Python 解释器",
                "hint": "安装 Python 3.11+，或为项目创建 .venv，然后重新点「修复运行环境」",
                "canInstall": false,
            }));
        };
        let python = chosen
            .get("path")
            .and_then(Value::as_str)
            .unwrap_or("python")
            .to_string();
        let roots = config
            .as_ref()
            .map(|config| config.roots.clone())
            .unwrap_or_else(|| self.project.file.roots.clone());
        super::project_config::ProjectConfigStore::new(&self.project.app_data).set(
            &self.project.root,
            roots,
            super::project_config::PythonChoice(Some(Some(python.clone()))),
            None,
        );

        let mut checks = manifest
            .map(|manifest| {
                super::preflight::check_tools(manifest, &python, Duration::from_secs(8))
            })
            .unwrap_or_default();
        let mut installed = false;
        let mut install_output: Option<String> = None;
        let pytest_failed = checks
            .iter()
            .any(|check| check.name == "pytest" && !check.ok);
        if install && needs_pytest && pytest_failed {
            let (success, output) = run_pip_install(&python, &self.project.root);
            installed = success;
            install_output = output;
            if let Some(manifest) = manifest {
                checks = super::preflight::check_tools(manifest, &python, Duration::from_secs(8));
            }
        }
        let ok = checks.iter().all(|check| check.ok);
        let can_install = manifest.is_some()
            && needs_pytest
            && checks
                .iter()
                .any(|check| check.name == "pytest" && !check.ok);
        let mut message = if ok {
            format!("运行环境可用：{python}")
        } else if can_install {
            format!("已选择 {python}，但它的 pytest 不可用（缺失或版本过低）")
        } else {
            let failed: Vec<&str> = checks
                .iter()
                .filter(|check| !check.ok)
                .map(|check| check.message.as_str())
                .collect();
            if failed.is_empty() {
                "运行环境检查未通过".to_string()
            } else {
                failed.join("；")
            }
        };
        if installed && ok {
            message.push_str("（已安装 pytest）");
        }
        if let Some(output) = install_output.filter(|output| !output.is_empty()) {
            let tail: String = output
                .chars()
                .rev()
                .take(300)
                .collect::<Vec<_>>()
                .into_iter()
                .rev()
                .collect();
            message.push_str(&format!("（pip：{tail}）"));
        }
        let hint = if ok {
            Value::Null
        } else if can_install {
            json!("点「安装/升级 pytest」把它装进这个解释器，或改选其他解释器")
        } else {
            json!("在「项目配置」里改选解释器，或修正该解释器的依赖")
        };
        Ok(json!({
            "schemaVersion": 2,
            "ok": ok,
            "root": self.project.root.to_string_lossy(),
            "previousPython": previous,
            "python": python,
            "changed": previous.as_deref() != Some(python.as_str()),
            "installed": installed,
            "checks": checks.iter().map(|check| check.as_value()).collect::<Vec<_>>(),
            "candidates": candidates,
            "message": message,
            "hint": hint,
            "canInstall": can_install,
        }))
    }

    /// The engine id that scopes the analyzer and the ledger.
    pub fn engine_id(&self) -> String {
        self.project
            .engine
            .as_ref()
            .map(|manifest| manifest.id.clone())
            .unwrap_or_default()
    }

    /// `run.import`: parse an existing JUnit results directory into the ledger.
    pub fn import_run(
        &self,
        directory: &str,
        format: Option<&str>,
        label: &str,
    ) -> Result<Value, HostError> {
        let manifest = self.project.engine.as_ref().ok_or_else(|| {
            HostError::new("E_ENGINE_NOT_FOUND", "当前项目没有可用的 pytest 引擎")
        })?;
        let spec = manifest
            .execution
            .results
            .as_ref()
            .ok_or_else(|| HostError::new("E_UNSUPPORTED", "该引擎没有声明结果目录"))?;
        if let Some(format) = format {
            if format != spec.format {
                return Err(HostError::new(
                    "E_UNSUPPORTED",
                    format!("结果格式为 {}，不能按 {format} 导入", spec.format),
                ));
            }
        }
        if directory.trim().is_empty() {
            return Err(HostError::new("E_INVALID_PATH", "dir 不能为空"));
        }
        let candidate = {
            let path = std::path::Path::new(directory);
            if path.is_absolute() {
                path.to_path_buf()
            } else {
                self.project.root.join(path)
            }
        };
        let root = super::paths::canonicalize_lenient(&self.project.root)
            .map_err(|error| HostError::io(format!("项目根无法解析：{error}")))?;
        let resolved = super::paths::canonicalize_lenient(&candidate)
            .map_err(|_| HostError::new("E_OUTSIDE_ROOT", "结果目录必须位于项目根内"))?;
        if !resolved.starts_with(&root) {
            return Err(HostError::new("E_OUTSIDE_ROOT", "结果目录必须位于项目根内"));
        }
        let cases = self.index.case_payloads();
        super::run::import_results(
            manifest,
            &self.project.root,
            &cases,
            &self.project.app_data,
            &resolved,
            label,
        )
    }

    /// `run.status` for a finished run; `None` means "not in the ledger yet".
    pub fn run_status(&self, run_id: &str, include_tail: bool) -> Option<Value> {
        super::run::run_status(
            &self.project.app_data,
            &self.engine_id(),
            run_id,
            include_tail,
        )
    }

    /// `run.log` for a finished run; `None` means "not in the ledger yet".
    pub fn run_log(&self, run_id: &str) -> Option<Value> {
        super::run::run_log(&self.project.app_data, &self.engine_id(), run_id)
    }

    /// `run.attachment`: ledger artifact copy or reference directory.
    pub fn run_attachment(&self, run_id: &str, name: &str) -> Result<Value, HostError> {
        super::run::run_attachment(&self.project.app_data, &self.engine_id(), run_id, name)
    }

    /// Command-mode engines can be started by the host; adapter-mode runs stay
    /// in Python until the adapter execution path is migrated.
    pub fn can_host_run(&self) -> bool {
        self.project
            .engine
            .as_ref()
            .map(|manifest| matches!(manifest.execution.mode.as_str(), "command" | "adapter"))
            .unwrap_or(false)
    }

    fn run_service(&self) -> Result<Arc<super::run::RunService>, HostError> {
        let manifest = self
            .project
            .engine
            .as_ref()
            .ok_or_else(|| {
                HostError::new(
                    "E_ENGINE_NOT_FOUND",
                    "当前项目没有可用的 pytest 引擎，不能运行",
                )
            })?
            .clone();
        let python = self.python_string();
        let cases = self.index.case_payloads();
        let sink = self
            .sink
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .clone();
        let mut slot = self
            .runs
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        if let Some(existing) = slot.as_ref() {
            // Reuse the service only while the resolved interpreter is current.
            // An in-flight service stays in place so its status/cancel still
            // resolve; the new interpreter takes effect on the next run.
            if existing.python() == python || existing.active_run_id().is_some() {
                return Ok(existing.clone());
            }
        }
        let service = Arc::new(super::run::RunService::new(
            self.project.root.clone(),
            self.project.app_data.clone(),
            manifest,
            python,
            cases,
            sink,
            Some(self.adapter.clone()),
        ));
        *slot = Some(service.clone());
        Ok(service)
    }

    /// `run.start` (command mode only).
    pub fn start_run(&self, params: &Value) -> Result<Value, HostError> {
        let Some(manifest) = self.project.engine.as_ref() else {
            return Err(HostError::new(
                "E_ENGINE_NOT_FOUND",
                "当前项目没有可用的 pytest 引擎，不能运行",
            ));
        };
        if !manifest.has("run") {
            return Err(HostError::new("E_UNSUPPORTED", "该引擎没有 execution 能力"));
        }
        let python = self.python_string();
        let checks =
            crate::preflight::check_tools(manifest, &python, std::time::Duration::from_secs(8));
        let failed: Vec<&crate::preflight::ToolCheck> =
            checks.iter().filter(|check| !check.ok).collect();
        if !failed.is_empty() {
            let mut data = Map::new();
            data.insert("code".into(), json!("E_TOOLCHAIN"));
            data.insert("stage".into(), json!("toolchain"));
            data.insert("message".into(), json!("运行环境缺少必需工具"));
            data.insert(
                "detail".into(),
                Value::Array(failed.iter().map(|check| check.as_value()).collect()),
            );
            data.insert("python".into(), json!(python));
            data.insert(
                "hint".into(),
                json!("在『项目配置』里选择该项目的 Python 解释器"),
            );
            data.insert("fix".into(), json!("project.python.repair"));
            let mut error = HostError::new("E_TOOLCHAIN", "运行环境缺少必需工具");
            error.data = Some(Value::Object(data));
            return Err(error);
        }
        if !self.can_host_run() {
            return Err(HostError::new(
                "E_UNSUPPORTED",
                "该引擎的执行模式还不能由宿主运行",
            ));
        }
        let service = self.run_service()?;
        service.set_cases(self.index.case_payloads());
        service.start(params)
    }

    /// `run.cancel`: `None` means this run was never started by the host, so the
    /// gateway can forward to Python.
    pub fn cancel_run(&self, run_id: &str) -> Option<Result<Value, HostError>> {
        let service = self
            .runs
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .clone()?;
        Some(service.cancel(run_id))
    }

    /// `run.status`: live job first, then the ledger.
    pub fn run_status_live(&self, run_id: &str, include_tail: bool) -> Option<Value> {
        if let Some(service) = self
            .runs
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .clone()
        {
            if let Ok(status) = service.status(run_id, include_tail) {
                return Some(status);
            }
        }
        self.run_status(run_id, include_tail)
    }

    /// `run.log`: the live tail while running, the persisted log afterwards.
    pub fn run_log_live(&self, run_id: &str) -> Option<Value> {
        if let Some(service) = self
            .runs
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .clone()
        {
            if let Ok(status) = service.status(run_id, false) {
                if status.get("state").and_then(Value::as_str) == Some("running") {
                    return Some(service.log(run_id));
                }
            }
        }
        self.run_log(run_id)
    }

    pub fn close(&self) {
        let watcher = self
            .watcher
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .take();
        if let Some(watcher) = watcher {
            watcher.stop();
        }
        self.adapter.shutdown();
        self.index.clear(None);
        *self
            .loaded
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner()) = false;
        *self
            .opened
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner()) = false;
    }

    /// Where `workspace.changed` / `workspace.build` notifications go.
    pub fn set_event_sink(&self, sink: Arc<dyn Fn(&str, Value) + Send + Sync>) {
        *self
            .sink
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner()) = Some(sink);
    }

    pub fn watching(&self) -> bool {
        self.watcher
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .as_ref()
            .map(|watcher| watcher.is_watching())
            .unwrap_or(false)
    }

    /// Start the polling watcher once; a second call is a no-op.
    pub fn start_watching(self: &Arc<Self>) {
        if self
            .watcher
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .is_some()
        {
            return;
        }
        let Some(manifest) = self.project.engine.as_ref() else {
            return;
        };

        let mut excluded: Vec<String> = DEFAULT_EXCLUDE_DIRS
            .iter()
            .map(|name| (*name).to_string())
            .collect();
        for pattern in &manifest.watch.ignore {
            for part in pattern.replace('\\', "/").trim_matches('/').split('/') {
                if !part.is_empty()
                    && !part.contains(['*', '?', '['])
                    && !excluded.iter().any(|name| name == part)
                {
                    excluded.push(part.to_string());
                }
            }
        }

        let extensions = plan::watch_extensions(manifest);
        let mut specs: Vec<WatchSpec> = Vec::new();
        for root in &self.project.file.roots {
            let mut spec = WatchSpec::new(root.id.clone(), self.project.root.clone());
            spec.extensions = extensions.clone();
            spec.exclude_dirs = excluded.clone();
            if !root.path.is_empty() && root.path != "." {
                spec.subdirs = vec![root.path.clone()];
            }
            specs.push(spec);
        }
        if let Some(analysis) = manifest.analysis.as_ref() {
            let mut exact_files = Vec::new();
            let mut include_names = Vec::new();
            for input in &analysis.global_inputs {
                if input.contains(['*', '?', '[']) {
                    if let Some(name) = input.rsplit('/').next() {
                        if !name.is_empty() && !include_names.iter().any(|item| item == name) {
                            include_names.push(name.to_string());
                        }
                    }
                } else {
                    exact_files.push(input.clone());
                }
            }
            if !exact_files.is_empty() || !include_names.is_empty() {
                let mut spec = WatchSpec::new("global", self.project.root.clone());
                spec.exact_files = exact_files;
                spec.include_names = include_names;
                spec.exclude_dirs = excluded;
                specs.push(spec);
            }
        }
        if specs.is_empty() {
            return;
        }

        let weak = Arc::downgrade(self);
        let watcher = Arc::new(PollingWatcher::new(
            specs,
            Duration::from_millis(DEFAULT_INTERVAL_MS),
            Duration::from_millis(DEFAULT_DEBOUNCE_MS),
            Arc::new(move |changes: &[FileChange], truncated: bool| {
                if let Some(workspace) = weak.upgrade() {
                    workspace.on_watch_batch(changes, truncated);
                }
            }),
        ));
        watcher.prime();
        watcher.start();
        *self
            .watcher
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner()) = Some(watcher);
    }

    /// Apply one debounced watcher batch: plan → analyze(files/all) → events.
    pub fn on_watch_batch(&self, changes: &[FileChange], truncated: bool) {
        if changes.is_empty() && !truncated {
            return;
        }
        let Some(manifest) = self.project.engine.as_ref() else {
            return;
        };

        let deleted: Vec<String> = changes
            .iter()
            .filter(|change| change.kind == ChangeKind::Deleted)
            .map(|change| change.path.clone())
            .collect();
        let mut invalidated = false;
        if !deleted.is_empty() {
            for kind in KINDS {
                if self.has(kind) {
                    self.index.remove(kind, &deleted);
                    invalidated = true;
                }
            }
        }

        let planned: Vec<plan::Change> = changes
            .iter()
            .map(|change| plan::Change {
                uri: change.path.clone(),
                kind: change.kind.as_str().to_string(),
            })
            .collect();
        let results_dir = manifest
            .execution
            .results
            .as_ref()
            .map(|results| results.dir.clone());
        let tasks = plan::plan_changes(
            &planned,
            Some(manifest),
            &self.project.file.roots,
            Some(&self.project.root),
            results_dir.as_deref(),
            false,
            truncated,
        );
        if tasks.is_empty() {
            if invalidated {
                self.emit_changed(&KINDS);
            }
            return;
        }

        self.emit_build("running", None);
        let outcome = if tasks.iter().any(|task| task.mode == "all") {
            self.reload_all()
        } else {
            let mut files: Vec<String> = tasks
                .iter()
                .flat_map(|task| task.files.iter().cloned())
                .collect();
            files.sort();
            files.dedup();
            self.analyze_files(&files)
        };
        match outcome {
            Ok(()) => self.emit_build("ok", None),
            Err(error) => {
                crate::log::log(
                    "ERROR",
                    "workspace",
                    &format!("分析失败：{}（{}）", error.message, error.code),
                );
                self.emit_build("error", Some(&error));
            }
        }
    }

    fn emit_build(&self, state: &str, error: Option<&HostError>) {
        let now = now_iso8601_ms();
        let payload = json!({
            "domain": "all",
            "kinds": ["cases", "data"],
            "state": state,
            "attempt": 1,
            "reason": "",
            "queuedAt": Value::Null,
            "startedAt": if state == "running" { json!(now) } else { Value::Null },
            "finishedAt": if state == "running" { Value::Null } else { json!(now) },
            "elapsedMs": 0,
            "error": error.map(|error| json!({
                "code": error.code,
                "stage": "analyze",
                "message": error.message,
            })),
        });
        self.emit("workspace.build", payload);
    }

    fn emit_changed(&self, kinds: &[&'static str]) {
        if kinds.is_empty() {
            return;
        }
        let versions = self.versions();
        let mut changed = Map::new();
        for kind in kinds {
            changed.insert((*kind).to_string(), json!(true));
        }
        self.emit(
            "workspace.changed",
            json!({
                "workspaceId": self.workspace_id(),
                "workspaceVersion": self.workspace_version(),
                "reason": "watch",
                "versions": versions,
                "changed": changed,
            }),
        );
    }

    fn emit(&self, event: &str, mut payload: Value) {
        let sink = self
            .sink
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .clone();
        let Some(sink) = sink else {
            return;
        };
        if let Value::Object(map) = &mut payload {
            map.insert("type".into(), json!(event));
            if !map.contains_key("ts") {
                map.insert("ts".into(), json!(now_iso8601_ms()));
            }
        }
        // Events are advisory: a failing sink must not break the workspace.
        let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            sink(event, payload);
        }));
    }

    /// Namespace sync + analyzer start; `None` when the engine has no analyzer.
    fn prepare(&self) -> Result<Option<Arc<super::adapter::AdapterClient>>, HostError> {
        let Some(manifest) = self.project.engine.as_ref() else {
            return Ok(None);
        };
        if !manifest.has("cases") && !manifest.has("data") {
            return Ok(None);
        }
        let Some(analysis) = manifest.analysis.as_ref() else {
            return Ok(None);
        };
        if analysis.adapter.is_none() {
            return Ok(None);
        }

        // A change in analysis semantics, adapter bytes or interpreter
        // invalidates every cached unit before the new analysis lands.
        let namespace = format!(
            "{}:{}:{}:{}",
            manifest.id,
            analysis.schema,
            manifest
                .adapter_entry_hash()
                .unwrap_or_else(|| "-".to_string()),
            self.python_string()
        );
        {
            let mut current = self
                .namespace
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner());
            if current.as_deref() != Some(namespace.as_str()) {
                *current = Some(namespace);
                self.index.clear(None);
            }
        }
        self.start_adapter()
    }

    fn ensure_loaded(&self) -> Result<(), HostError> {
        if *self
            .loaded
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
        {
            return Ok(());
        }
        self.reload_all()
    }

    /// Force a full rebuild (`analyze(all)`), used by refresh and global inputs.
    pub fn reload_all(&self) -> Result<(), HostError> {
        let _guard = self
            .analysis_lock
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        let Some(client) = self.prepare()? else {
            return Ok(());
        };
        let units = self.analyze_all_with(&client)?;
        let changed = self.install_units(units, true);
        *self
            .loaded
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner()) = true;
        self.emit_changed(&changed);
        Ok(())
    }

    /// Incremental rebuild for project-relative files (`analyze(files)`).
    pub fn analyze_files(&self, files: &[String]) -> Result<(), HostError> {
        if files.is_empty() {
            return Ok(());
        }
        let _guard = self
            .analysis_lock
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        let Some(client) = self.prepare()? else {
            return Ok(());
        };
        let result = client
            .request(
                "analyze",
                json!({
                    "analysisId": format!("an-{}", token_hex(6)),
                    "stream": false,
                    "mode": "files",
                    "files": files,
                    "hashes": {},
                    "roots": self.roots_value(),
                    "options": { "projectRoot": self.project.root.to_string_lossy() },
                }),
                self.analyze_timeout(&client),
            )
            .map_err(adapter_error)?;
        self.store_diagnostics(&result);
        let units = validate_units(&result)?;
        let changed = self.install_units(units, false);
        *self
            .loaded
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner()) = true;
        self.emit_changed(&changed);
        Ok(())
    }

    fn analyze_all_with(
        &self,
        client: &super::adapter::AdapterClient,
    ) -> Result<Vec<UnitRecord>, HostError> {
        let result = client
            .request(
                "analyze",
                json!({
                    "analysisId": format!("an-{}", token_hex(6)),
                    "stream": false,
                    "mode": "all",
                    "files": [],
                    "hashes": {},
                    "roots": self.roots_value(),
                    "options": { "projectRoot": self.project.root.to_string_lossy() },
                }),
                self.analyze_timeout(client),
            )
            .map_err(adapter_error)?;
        self.store_diagnostics(&result);
        validate_units(&result)
    }

    fn analyze_timeout(&self, client: &super::adapter::AdapterClient) -> Duration {
        let mut timeout_ms = self
            .project
            .engine
            .as_ref()
            .and_then(|manifest| manifest.analysis.as_ref())
            .map(|analysis| analysis.max_analyze_ms)
            .unwrap_or(120_000)
            .max(1000);
        if let Some(hello) = client.hello_info() {
            if let Some(limit) = hello.limits.get("maxAnalyzeMs").and_then(Value::as_u64) {
                if limit > 0 {
                    timeout_ms = limit;
                }
            }
        }
        Duration::from_millis(timeout_ms)
    }

    fn install_units(&self, units: Vec<UnitRecord>, replace: bool) -> Vec<&'static str> {
        let mut changed = Vec::new();
        for kind in KINDS {
            let selected: Vec<UnitRecord> = units
                .iter()
                .filter(|unit| unit.kind == kind)
                .cloned()
                .collect();
            if selected.is_empty() {
                continue;
            }
            if replace {
                self.index.replace_all(kind, selected);
            } else {
                self.index.apply(kind, selected);
            }
            changed.push(kind);
        }
        changed
    }

    fn store_diagnostics(&self, result: &Value) {
        let diagnostics = result
            .get("diagnostics")
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default();
        *self
            .diagnostics
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner()) = diagnostics;
    }

    /// Start the analyzer if needed and return it.
    fn start_adapter(&self) -> Result<Option<Arc<super::adapter::AdapterClient>>, HostError> {
        let Some(manifest) = self.project.engine.as_ref() else {
            return Ok(None);
        };
        let Some(launch) = manifest.adapter_launch(&self.python_string()) else {
            return Ok(None);
        };
        match self.adapter.ensure_started_with(&launch) {
            Ok(client) => Ok(Some(client)),
            Err(error) if error.code == "E_NO_PROVIDER" => Ok(None),
            Err(error) => Err(error),
        }
    }

    fn client(&self) -> Result<Option<Arc<super::adapter::AdapterClient>>, HostError> {
        self.start_adapter()
    }
}

/// Render a target path. Every placeholder is required: an unresolved
/// placeholder must fail instead of producing a path with braces in it.
fn render_target(template: &str, values: &BTreeMap<String, String>) -> Result<String, String> {
    let mut rendered = String::with_capacity(template.len());
    let mut rest = template;
    while let Some(open) = rest.find('{') {
        rendered.push_str(&rest[..open]);
        if rest[open..].starts_with("{{") {
            return Err("目标路径不支持 {{...}} 占位符".to_string());
        }
        let body = &rest[open + 1..];
        let Some(close) = body.find('}') else {
            return Err("目标路径含有未闭合的占位符".to_string());
        };
        let key = &body[..close];
        let Some(value) = values.get(key) else {
            return Err(format!("目标路径残留未知占位符 {{{key}}}"));
        };
        rendered.push_str(value);
        rest = &body[close + 1..];
    }
    if rest.contains('}') {
        return Err("目标路径含有未闭合的占位符".to_string());
    }
    rendered.push_str(rest);
    Ok(rendered)
}

/// Render a code template in one pass.
///
/// ``{field}`` inserts the raw value; ``{{field}}`` inserts a JSON string
/// literal (valid Python) including its quotes. Braces that do not name a
/// provided field are left alone so ordinary code blocks keep working. The
/// single pass is important: a user value containing ``{other}`` must not be
/// interpreted a second time.
fn render_template(template: &str, values: &BTreeMap<String, String>) -> String {
    let mut rendered = String::with_capacity(template.len());
    let bytes = template.as_bytes();
    let mut index = 0;
    while index < template.len() {
        if bytes[index] == b'{' {
            if index + 1 < template.len() && bytes[index + 1] == b'{' {
                if let Some(relative) = template[index + 2..].find("}}") {
                    let end = index + 2 + relative;
                    let key = &template[index + 2..end];
                    if let Some(value) = values.get(key) {
                        if let Ok(literal) = serde_json::to_string(value) {
                            rendered.push_str(&literal);
                            index = end + 2;
                            continue;
                        }
                    }
                }
            } else if let Some(relative) = template[index + 1..].find('}') {
                let end = index + 1 + relative;
                let key = &template[index + 1..end];
                if let Some(value) = values.get(key) {
                    rendered.push_str(value);
                    index = end + 1;
                    continue;
                }
            }
        }
        let Some(character) = template[index..].chars().next() else {
            break;
        };
        rendered.push(character);
        index += character.len_utf8();
    }
    rendered
}

fn slug(text: &str) -> String {
    let cleaned: String = text
        .trim()
        .to_lowercase()
        .chars()
        .map(|character| {
            if character.is_alphanumeric() {
                character
            } else {
                '_'
            }
        })
        .collect();
    cleaned
        .split('_')
        .filter(|part| !part.is_empty())
        .collect::<Vec<_>>()
        .join("_")
}

/// Describe the machine-local config of `root` (`project.info.config` and the
/// `config` field of `project.config.set`).
pub fn describe_project_config(root: &Path, app_data: &Path) -> Value {
    let store = super::project_config::ProjectConfigStore::new(app_data);
    let config = store.get(root);
    let file_path = super::project::project_file_path(root);
    let legacy_path = super::project::legacy_project_file_path(root);
    let mut value = json!({
        "root": root.to_string_lossy(),
        "configured": config.is_some(),
        "python": config.as_ref().and_then(|config| config.python.clone()),
        "roots": config
            .as_ref()
            .map(|config| {
                config
                    .roots
                    .iter()
                    .map(|root| json!({ "id": root.id, "kind": root.kind, "path": root.path }))
                    .collect::<Vec<_>>()
            })
            .unwrap_or_default(),
        "updatedAt": config.as_ref().map(|config| config.updated_at.clone()),
        "file": {
            "path": file_path.to_string_lossy(),
            "relative": super::project::PROJECT_RELATIVE,
            "exists": file_path.is_file(),
        },
        "legacyFile": {
            "path": legacy_path.to_string_lossy(),
            "exists": legacy_path.is_file(),
        },
        "store": {
            "path": store.path().to_string_lossy(),
            "count": store.list().len(),
        },
    });
    if let Some(warning) = store.warning() {
        value["warning"] = json!(warning);
    }
    value
}

/// Persist a project's machine-local config.
///
/// Saving roots never changes how the engine is resolved: the bundled pytest
/// engine is implicit. Works for any project root, including one that is not
/// open: the 「添加项目」form saves the new project's roots before
/// `project.open`, and no project may be open yet.
fn save_project_config_at(
    root: &Path,
    app_data: &Path,
    roots: &[Value],
    python: Option<Option<String>>,
) -> Result<Value, HostError> {
    let mut parsed_roots = Vec::with_capacity(roots.len());
    for (index, item) in roots.iter().enumerate() {
        let object = item
            .as_object()
            .ok_or_else(|| project_invalid(format!("roots[{index}] 必须是对象"), None))?;
        parsed_roots.push(super::paths::ProjectRoot {
            id: object
                .get("id")
                .and_then(Value::as_str)
                .unwrap_or_default()
                .to_string(),
            kind: object
                .get("kind")
                .and_then(Value::as_str)
                .unwrap_or_default()
                .to_string(),
            path: object
                .get("path")
                .and_then(Value::as_str)
                .unwrap_or_default()
                .to_string(),
        });
    }
    let roots =
        super::project::validate_roots(&parsed_roots).map_err(|error| error.to_host_error())?;
    let python = resolve_python_choice(python)?;
    let mut store = super::project_config::ProjectConfigStore::new(app_data);
    let config = store.set(root, roots, python, None);
    let target = super::project::project_file_path(root);
    Ok(json!({
        "schemaVersion": 2,
        "path": target.to_string_lossy(),
        "relative": super::project::PROJECT_RELATIVE,
        "python": config.python,
        "roots": config.roots.iter().map(|root| json!({
            "id": root.id,
            "kind": root.kind,
            "path": root.path,
        })).collect::<Vec<_>>(),
        "updatedAt": config.updated_at,
        "config": describe_project_config(root, app_data),
    }))
}

/// `project.config.set` for a directory that is not necessarily the open
/// project. Resolves the directory, then saves roots + interpreter without
/// touching the open workspace.
pub fn save_project_config_for(
    raw_root: &str,
    app_data: &Path,
    roots: &[Value],
    python: Option<Option<String>>,
) -> Result<Value, HostError> {
    let raw_root = raw_root.trim();
    if raw_root.is_empty() {
        return Err(project_invalid("path 不能为空".to_string(), None));
    }
    let expanded = super::appdata::expand_user(raw_root);
    let root = super::paths::canonicalize_lenient(&expanded).unwrap_or(expanded);
    if !root.exists() {
        return Err(HostError::new(
            "E_PROJECT_NOT_FOUND",
            format!("目录不存在（先确认路径，再添加项目）：{}", root.display()),
        ));
    }
    if !root.is_dir() {
        return Err(project_invalid("路径不是目录".to_string(), None));
    }
    save_project_config_at(&root, app_data, roots, python)
}

fn resolve_python_choice(
    python: Option<Option<String>>,
) -> Result<super::project_config::PythonChoice, HostError> {
    Ok(match python {
        None => super::project_config::PythonChoice(None),
        Some(None) => super::project_config::PythonChoice(Some(None)),
        Some(Some(text)) => {
            let text = text.trim().to_string();
            if text.is_empty() {
                super::project_config::PythonChoice(Some(None))
            } else {
                let candidate = super::appdata::expand_user(&text);
                if !candidate.is_file() {
                    return Err(project_invalid(
                        format!("解释器不存在：{text}"),
                        Some("python"),
                    ));
                }
                if !looks_executable(&candidate) {
                    return Err(project_invalid(
                        format!("不是可执行文件：{text}"),
                        Some("python"),
                    ));
                }
                let resolved = super::paths::canonicalize_lenient(&candidate).unwrap_or(candidate);
                super::project_config::PythonChoice(Some(Some(
                    resolved.to_string_lossy().into_owned(),
                )))
            }
        }
    })
}

fn project_invalid(message: String, field: Option<&str>) -> HostError {
    let mut data = Map::new();
    data.insert("code".into(), json!("E_PROJECT_INVALID"));
    data.insert("stage".into(), json!("project"));
    data.insert("message".into(), json!(message));
    if let Some(field) = field {
        data.insert("field".into(), json!(field));
    }
    let mut error = HostError::new("E_PROJECT_INVALID", message);
    error.data = Some(Value::Object(data));
    error
}

fn looks_executable(path: &Path) -> bool {
    if !path.is_file() {
        return false;
    }
    #[cfg(windows)]
    {
        let extension = path
            .extension()
            .and_then(|extension| extension.to_str())
            .unwrap_or("")
            .to_ascii_lowercase();
        return matches!(extension.as_str(), "exe" | "com" | "bat" | "cmd");
    }
    #[cfg(not(windows))]
    {
        true
    }
}

fn run_pip_install(python: &str, cwd: &Path) -> (bool, Option<String>) {
    let mut command = std::process::Command::new(python);
    command
        .args(["-m", "pip", "install", "pytest"])
        .current_dir(cwd)
        .env("PYTHONUTF8", "1")
        .env("PYTHONIOENCODING", "utf-8")
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0800_0000);
    }
    let mut child = match command.spawn() {
        Ok(child) => child,
        Err(error) => return (false, Some(error.to_string())),
    };
    let started = std::time::Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(_)) => break,
            Ok(None) => {
                if started.elapsed() >= Duration::from_secs(180) {
                    crate::run::kill_tree(child.id());
                    let _ = child.wait();
                    return (false, Some("pip 安装超时".to_string()));
                }
                std::thread::sleep(Duration::from_millis(50));
            }
            Err(error) => return (false, Some(error.to_string())),
        }
    }
    let output = match child.wait_with_output() {
        Ok(output) => output,
        Err(error) => return (false, Some(error.to_string())),
    };
    let text = format!(
        "{}\n{}",
        String::from_utf8_lossy(&output.stdout),
        String::from_utf8_lossy(&output.stderr)
    )
    .trim()
    .to_string();
    if output.status.success() {
        return (true, None);
    }
    let tail: String = text
        .chars()
        .rev()
        .take(800)
        .collect::<Vec<_>>()
        .into_iter()
        .rev()
        .collect();
    let code = output
        .status
        .code()
        .map(|code| code.to_string())
        .unwrap_or_else(|| "signal".to_string());
    (
        false,
        Some(if tail.is_empty() {
            format!("pip 退出码 {code}")
        } else {
            tail
        }),
    )
}

fn empty_rows(groups: &[Value]) -> Value {
    let mut map = Map::new();
    for group in groups {
        let id = group.get("id").map(|id| id.to_string()).unwrap_or_default();
        map.insert(id, json!({ "columns": [], "rows": [], "total": 0 }));
    }
    json!({ "groups": map })
}

fn adapter_error(error: AdapterError) -> HostError {
    error.to_host_error()
}

fn token_hex(bytes: usize) -> String {
    // Not cryptographic: it only has to be unique per analysis in one process.
    static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
    let counter = COUNTER.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|duration| duration.as_nanos())
        .unwrap_or(0);
    format!("{counter:x}{nanos:x}")
        .chars()
        .cycle()
        .take(bytes * 2)
        .collect()
}

fn schema_error(message: impl Into<String>) -> HostError {
    let message = message.into();
    let mut data = Map::new();
    data.insert("code".into(), json!("E_ENGINE_SCHEMA"));
    data.insert("stage".into(), json!("analysis"));
    data.insert("message".into(), json!(message));
    let mut error = HostError::new("E_ENGINE_SCHEMA", message);
    error.data = Some(Value::Object(data));
    error
}

/// Validate analyzer units before they reach the index.
fn validate_units(result: &Value) -> Result<Vec<UnitRecord>, HostError> {
    let Some(units) = result.get("units") else {
        return Ok(Vec::new());
    };
    let Some(items) = units.as_array() else {
        return Err(schema_error("analysis.units 必须是数组"));
    };
    let mut records = Vec::with_capacity(items.len());
    for (index, unit) in items.iter().enumerate() {
        let Some(object) = unit.as_object() else {
            return Err(schema_error(format!("units[{index}] 必须是对象")));
        };
        let raw_kind = object.get("kind").and_then(Value::as_str).unwrap_or("");
        let kind = match raw_kind {
            "case" => "cases",
            "data" => "data",
            other => return Err(schema_error(format!("units[{index}].kind 非法：{other}"))),
        };
        let uri = object
            .get("uri")
            .and_then(Value::as_str)
            .filter(|uri| !uri.is_empty())
            .ok_or_else(|| schema_error(format!("units[{index}].uri 必须是非空字符串")))?;
        let version = required_string(object.get("version"), "unit.version")?;
        let inputs = string_list(object.get("inputs"), "unit.inputs")?;
        let payload = object
            .get("payload")
            .and_then(Value::as_object)
            .cloned()
            .ok_or_else(|| schema_error(format!("units[{index}].payload 必须是对象")))?;
        let payload = if kind == "cases" {
            normalize_case_payload(&payload, index)?
        } else {
            normalize_data_payload(&payload, index)?
        };
        records.push(UnitRecord {
            kind,
            uri: uri.to_string(),
            version,
            inputs,
            payload,
        });
    }
    Ok(records)
}

/// Rebuild a `case` payload the way the sidecar's validator does.
///
/// Adapters may omit fields, but the projection is a contract: every case comes
/// out with the same keys (`title`, `locator`, `resultKeys`, `runTarget`,
/// `traits`), and duplicate keys are rejected before they reach the index.
fn normalize_case_payload(
    payload: &Map<String, Value>,
    unit_index: usize,
) -> Result<Value, HostError> {
    let Some(raw_cases) = payload.get("cases") else {
        return Err(schema_error(format!(
            "units[{unit_index}].payload.cases 必须是数组"
        )));
    };
    let Some(items) = raw_cases.as_array() else {
        return Err(schema_error(format!(
            "units[{unit_index}].payload.cases 必须是数组"
        )));
    };
    let mut seen = std::collections::HashSet::new();
    let mut cases = Vec::with_capacity(items.len());
    for (case_index, item) in items.iter().enumerate() {
        let field = format!("units[{unit_index}].payload.cases[{case_index}]");
        let case = item
            .as_object()
            .ok_or_else(|| schema_error(format!("{field} 必须是对象")))?;
        let key = required_string(case.get("key"), &format!("{field}.key"))?;
        if !seen.insert(key.clone()) {
            return Err(schema_error(format!("用例 key 重复：{key}")));
        }
        let title = required_string(case.get("title"), &format!("{field}.title"))?;
        let locator = match case.get("locator") {
            None | Some(Value::Null) => Value::Null,
            Some(value) => {
                let locator = value
                    .as_object()
                    .ok_or_else(|| schema_error(format!("{field}.locator 必须是对象")))?;
                let uri = required_string(locator.get("uri"), &format!("{field}.locator.uri"))?;
                let line =
                    non_negative_int(locator.get("line"), &format!("{field}.locator.line"), 0)?;
                let end_line = non_negative_int(
                    locator.get("endLine"),
                    &format!("{field}.locator.endLine"),
                    line,
                )?;
                if end_line < line {
                    return Err(schema_error(format!(
                        "{field}.locator.endLine 不能小于 line"
                    )));
                }
                json!({ "uri": uri, "line": line, "endLine": end_line })
            }
        };
        let result_keys = string_list(case.get("resultKeys"), &format!("{field}.resultKeys"))?;
        let run_target = optional_string(case.get("runTarget"), &format!("{field}.runTarget"))?;
        let traits = match case.get("traits") {
            None | Some(Value::Null) => json!({}),
            Some(value) if value.is_object() => value.clone(),
            Some(_) => return Err(schema_error(format!("{field}.traits 必须是对象"))),
        };
        cases.push(json!({
            "key": key,
            "title": title,
            "locator": locator,
            "resultKeys": result_keys,
            "runTarget": run_target,
            "traits": traits,
        }));
    }
    Ok(json!({ "cases": cases }))
}

/// Rebuild a `data` payload the way the sidecar's validator does (defaults for
/// `desc`, `form`, `bindings`, `ranges`; no passthrough of unknown keys).
fn normalize_data_payload(
    payload: &Map<String, Value>,
    unit_index: usize,
) -> Result<Value, HostError> {
    let Some(raw_groups) = payload.get("groups") else {
        return Err(schema_error(format!(
            "units[{unit_index}].payload.groups 必须是数组"
        )));
    };
    let Some(items) = raw_groups.as_array() else {
        return Err(schema_error(format!(
            "units[{unit_index}].payload.groups 必须是数组"
        )));
    };
    let mut seen = std::collections::HashSet::new();
    let mut groups = Vec::with_capacity(items.len());
    for (group_index, item) in items.iter().enumerate() {
        let field = format!("units[{unit_index}].payload.groups[{group_index}]");
        let group = item
            .as_object()
            .ok_or_else(|| schema_error(format!("{field} 必须是对象")))?;
        let id = required_string(group.get("id"), &format!("{field}.id"))?;
        if !seen.insert(id.clone()) {
            return Err(schema_error(format!("数据组 id 重复：{id}")));
        }
        let name = required_string(group.get("name"), &format!("{field}.name"))?;
        let source = group
            .get("source")
            .and_then(Value::as_object)
            .ok_or_else(|| schema_error(format!("{field}.source 必须是对象")))?;
        let source_uri = required_string(source.get("uri"), &format!("{field}.source.uri"))?;
        if !source_uri.starts_with("file:") && !source_uri.starts_with("virtual:") {
            return Err(schema_error(format!(
                "{field}.source.uri 必须以 file: 或 virtual: 开头"
            )));
        }
        let format = required_string(source.get("format"), &format!("{field}.source.format"))?;
        let ranges = match source.get("ranges") {
            None | Some(Value::Null) => Vec::new(),
            Some(Value::Array(items)) => {
                let mut ranges = Vec::with_capacity(items.len());
                for (range_index, item) in items.iter().enumerate() {
                    let range_field = format!("{field}.source.ranges[{range_index}]");
                    let range = item
                        .as_object()
                        .ok_or_else(|| schema_error(format!("{range_field} 必须是对象")))?;
                    let start = non_negative_int(
                        range.get("startLine"),
                        &format!("{range_field}.startLine"),
                        0,
                    )?;
                    let end = non_negative_int(
                        range.get("endLine"),
                        &format!("{range_field}.endLine"),
                        0,
                    )?;
                    if end < start {
                        return Err(schema_error(format!(
                            "{range_field}.endLine 不能小于 startLine"
                        )));
                    }
                    ranges.push(json!({ "startLine": start, "endLine": end }));
                }
                ranges
            }
            Some(_) => return Err(schema_error(format!("{field}.source.ranges 必须是数组"))),
        };
        let columns = match group.get("columns") {
            None | Some(Value::Null) => Vec::new(),
            Some(Value::Array(items)) => {
                let mut columns = Vec::with_capacity(items.len());
                for (column_index, item) in items.iter().enumerate() {
                    let column_field = format!("{field}.columns[{column_index}]");
                    let column = item
                        .as_object()
                        .ok_or_else(|| schema_error(format!("{column_field} 必须是对象")))?;
                    let column_name =
                        required_string(column.get("name"), &format!("{column_field}.name"))?;
                    let column_type = column
                        .get("type")
                        .and_then(Value::as_str)
                        .unwrap_or("string")
                        .to_string();
                    let secret = column
                        .get("secret")
                        .and_then(Value::as_bool)
                        .unwrap_or(false);
                    columns.push(json!({
                        "name": column_name,
                        "type": column_type,
                        "secret": secret,
                    }));
                }
                columns
            }
            Some(_) => return Err(schema_error(format!("{field}.columns 必须是数组"))),
        };
        let row_count = non_negative_int(group.get("rowCount"), &format!("{field}.rowCount"), 0)?;
        let labels = match group.get("labels") {
            None | Some(Value::Null) => json!({}),
            Some(value) if value.is_object() => value.clone(),
            Some(_) => return Err(schema_error(format!("{field}.labels 必须是对象"))),
        };
        let issues = match group.get("issues") {
            None | Some(Value::Null) => Vec::new(),
            Some(Value::Array(items)) => {
                let mut issues = Vec::with_capacity(items.len());
                for (issue_index, item) in items.iter().enumerate() {
                    let issue_field = format!("{field}.issues[{issue_index}]");
                    let issue = item
                        .as_object()
                        .ok_or_else(|| schema_error(format!("{issue_field} 必须是对象")))?;
                    let code = required_string(issue.get("code"), &format!("{issue_field}.code"))?;
                    let level =
                        required_string(issue.get("level"), &format!("{issue_field}.level"))?;
                    if !matches!(level.as_str(), "info" | "warn" | "error") {
                        return Err(schema_error(format!("{issue_field}.level 非法：{level}")));
                    }
                    let message =
                        required_string(issue.get("message"), &format!("{issue_field}.message"))?;
                    issues.push(json!({ "code": code, "level": level, "message": message }));
                }
                issues
            }
            Some(_) => return Err(schema_error(format!("{field}.issues 必须是数组"))),
        };
        let desc =
            optional_string(group.get("desc"), &format!("{field}.desc"))?.unwrap_or_default();
        let form = optional_string(group.get("form"), &format!("{field}.form"))?
            .unwrap_or_else(|| "mapping".to_string());
        if !matches!(form.as_str(), "list" | "mapping") {
            return Err(schema_error(format!("{field}.form 非法：{form}")));
        }
        let bindings = normalize_bindings(group.get("bindings"), &field)?;
        let mut source_value = Map::new();
        source_value.insert("uri".into(), json!(source_uri));
        source_value.insert("format".into(), json!(format));
        if !ranges.is_empty() {
            source_value.insert("ranges".into(), Value::Array(ranges));
        }
        groups.push(json!({
            "id": id,
            "name": name,
            "source": Value::Object(source_value),
            "columns": columns,
            "rowCount": row_count,
            "labels": labels,
            "issues": issues,
            "desc": desc,
            "form": form,
            "bindings": bindings,
        }));
    }
    Ok(json!({ "groups": groups }))
}

fn normalize_bindings(value: Option<&Value>, group_field: &str) -> Result<Vec<Value>, HostError> {
    const MAX_BINDINGS: usize = 2000;
    let Some(Value::Array(items)) = value else {
        if matches!(value, None | Some(Value::Null)) {
            return Ok(Vec::new());
        }
        return Err(schema_error(format!("{group_field}.bindings 必须是数组")));
    };
    if items.len() > MAX_BINDINGS {
        return Err(schema_error(format!(
            "{group_field}.bindings 最多 {MAX_BINDINGS} 条"
        )));
    }
    let mut bindings = Vec::with_capacity(items.len());
    for (index, item) in items.iter().enumerate() {
        let field = format!("{group_field}.bindings[{index}]");
        let binding = item
            .as_object()
            .ok_or_else(|| schema_error(format!("{field} 必须是对象")))?;
        let test_file = required_string(binding.get("testFile"), &format!("{field}.testFile"))?;
        let class_name = optional_string(binding.get("className"), &format!("{field}.className"))?
            .unwrap_or_default();
        let test_name = required_string(binding.get("testName"), &format!("{field}.testName"))?;
        let marker_line =
            non_negative_int(binding.get("markerLine"), &format!("{field}.markerLine"), 0)?;
        let params = string_list(binding.get("params"), &format!("{field}.params"))?;
        let fixtures = string_list(binding.get("fixtures"), &format!("{field}.fixtures"))?;
        bindings.push(json!({
            "testFile": test_file,
            "className": class_name,
            "testName": test_name,
            "markerLine": marker_line,
            "params": params,
            "fixtures": fixtures,
        }));
    }
    Ok(bindings)
}

fn required_string(value: Option<&Value>, field: &str) -> Result<String, HostError> {
    match value.and_then(Value::as_str) {
        Some(text) if !text.is_empty() => Ok(text.to_string()),
        _ => Err(schema_error(format!("{field} 必须是非空字符串"))),
    }
}

fn optional_string(value: Option<&Value>, field: &str) -> Result<Option<String>, HostError> {
    match value {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        Some(_) => Err(schema_error(format!("{field} 必须是字符串"))),
    }
}

fn string_list(value: Option<&Value>, field: &str) -> Result<Vec<String>, HostError> {
    match value {
        None | Some(Value::Null) => Ok(Vec::new()),
        Some(Value::Array(items)) => {
            let mut result = Vec::with_capacity(items.len());
            for (index, item) in items.iter().enumerate() {
                let Some(text) = item.as_str().filter(|text| !text.is_empty()) else {
                    return Err(schema_error(format!("{field}[{index}] 必须是非空字符串")));
                };
                result.push(text.to_string());
            }
            Ok(result)
        }
        Some(_) => Err(schema_error(format!("{field} 必须是字符串数组"))),
    }
}

fn non_negative_int(value: Option<&Value>, field: &str, default: i64) -> Result<i64, HostError> {
    match value {
        None | Some(Value::Null) => Ok(default),
        Some(Value::Number(number)) if number.as_i64().map(|value| value >= 0).unwrap_or(false) => {
            Ok(number.as_i64().unwrap_or(default))
        }
        Some(_) => Err(schema_error(format!("{field} 必须是非负整数"))),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::project::{write_project_file, ProjectRoot};
    use crate::state::HostProject;

    #[test]
    fn a_project_without_an_engine_is_read_only() {
        let base = std::env::temp_dir().join(format!(
            "autotest-workspace-summary-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|duration| duration.as_nanos())
                .unwrap_or(0)
        ));
        std::fs::create_dir_all(&base).expect("create temp dir");
        let project =
            HostProject::open_read_only(&base, &base.join("appdata")).expect("read-only open");
        let workspace = Workspace::new(Arc::new(project), None);
        let summary = workspace.project_summary();
        assert!(summary["engine"].is_null());
        assert!(summary.get("healthy").is_none());
        assert!(summary.get("engineRoot").is_none());
        assert!(summary.get("writableRoots").is_none());
        assert!(summary.get("warnings").is_none());
        let error = workspace
            .case_create("pytest-case", &Map::new(), None, None)
            .expect_err("authoring needs an engine");
        assert_eq!(error.code, "E_ENGINE_NOT_FOUND");
        let validation = workspace.validate_project();
        let engine_check = validation["checks"]
            .as_array()
            .expect("checks")
            .iter()
            .find(|check| check["name"] == "engine")
            .expect("engine check");
        assert_eq!(engine_check["status"], "warn");
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn config_can_be_saved_for_a_project_that_is_not_open() {
        let base = std::env::temp_dir().join(format!(
            "autotest-workspace-config-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|duration| duration.as_nanos())
                .unwrap_or(0)
        ));
        let root = base.join("new-project");
        let app_data = base.join("appdata");
        std::fs::create_dir_all(root.join("tests")).expect("create project dir");
        let roots = vec![json!({ "id": "cases", "kind": "testCase", "path": "tests" })];
        let saved = save_project_config_for(
            root.to_string_lossy().as_ref(),
            &app_data,
            &roots,
            Some(None),
        )
        .expect("save config for an unopened project");
        assert_eq!(saved["roots"][0]["id"], json!("cases"));
        assert_eq!(saved["config"]["configured"], json!(true));
        assert_eq!(saved["config"]["roots"][0]["path"], json!("tests"));
        assert!(
            !crate::project::project_file_path(&root).is_file(),
            "bundled-engine config is app-data only"
        );
        let stored = crate::project_config::ProjectConfigStore::new(&app_data)
            .get(&root)
            .expect("machine-local config persisted");
        assert_eq!(stored.roots.len(), 1);
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn config_only_project_reports_no_project_file() {
        let base = std::env::temp_dir().join(format!(
            "autotest-workspace-config-only-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|duration| duration.as_nanos())
                .unwrap_or(0)
        ));
        let project = base.join("project");
        let app_data = base.join("appdata");
        std::fs::create_dir_all(project.join("tests")).expect("project dir");
        crate::project_config::ProjectConfigStore::new(&app_data).set(
            &project,
            vec![ProjectRoot {
                id: "cases".into(),
                kind: "testCase".into(),
                path: "tests".into(),
            }],
            crate::project_config::PythonChoice(None),
            None,
        );
        let host = HostProject::open(&project, &app_data, &[]).expect("open");
        let workspace = Workspace::new(Arc::new(host), None);
        let summary = workspace.project_summary();
        assert!(summary["projectFileV2"].is_null());
        let validation = workspace.validate_project();
        assert!(
            validation["checks"]
                .as_array()
                .expect("checks")
                .iter()
                .all(|check| check["name"] != "projectFile"),
            "{validation}"
        );
        assert!(!crate::project::project_file_path(&project).is_file());
        let _ = std::fs::remove_dir_all(&base);
    }

    fn case_unit(uri: &str, cases: Value) -> UnitRecord {
        UnitRecord {
            kind: "cases",
            uri: uri.to_string(),
            version: "v1".to_string(),
            inputs: vec![],
            payload: json!({ "cases": cases }),
        }
    }

    #[test]
    fn case_projection_shares_the_key_prefix() {
        let index = WorkspaceIndex::default();
        index.replace_all(
            "cases",
            vec![case_unit(
                "file:tests/test_a.py",
                json!([
                    { "key": "tests/test_a.py::test_one", "title": "test_one", "locator": { "line": 3 } },
                    { "key": "tests/test_a.py::test_two", "title": "test_two" },
                ]),
            )],
        );
        let projection = index.projection("cases", None);
        let unit = &projection["units"][0];
        assert_eq!(unit["keyPrefix"], "tests/test_a.py::");
        assert_eq!(unit["payload"]["cases"][0]["key"], "test_one");
        assert_eq!(unit["payload"]["cases"][0]["line"], 3);
        // Title equals the key leaf: omitted (the reader derives it).
        assert!(unit["payload"]["cases"][0].get("title").is_none());
        assert_eq!(projection["version"], "v1");
        assert_eq!(projection["unchanged"], false);
    }

    #[test]
    fn case_projection_keeps_metadata_and_the_full_definition_range() {
        let index = WorkspaceIndex::default();
        index.replace_all(
            "cases",
            vec![case_unit(
                "file:tests/test_a.py",
                json!([{
                    "key": "tests/test_a.py::test_meta",
                    "title": "创建用户",
                    "locator": { "uri": "tests/test_a.py", "line": 3, "endLine": 11 },
                    "traits": {
                        "tags": ["smoke"],
                        "feature": "登录",
                        "story": "账号",
                        "severity": "critical",
                        "doc": "创建用户",
                        "skip": { "reason": "缺少 API 环境", "source": "skipif" },
                        "fixtures": ["client", "db"],
                        "decorators": ["@pytest.mark.smoke"],
                        "signature": "()",
                        "defLine": ["def test_meta():"],
                    },
                }]),
            )],
        );
        let projection = index.projection("cases", None);
        let case = &projection["units"][0]["payload"]["cases"][0];
        assert_eq!(case["line"], 3);
        assert_eq!(case["endLine"], 11);
        assert_eq!(case["feature"], "登录");
        assert_eq!(case["story"], "账号");
        assert_eq!(case["severity"], "critical");
        assert_eq!(case["doc"], "创建用户");
        assert_eq!(case["skip"]["reason"], "缺少 API 环境");
        assert_eq!(case["fixtures"][1], "db");
        assert_eq!(case["tags"][0], "smoke");
        // Source details stay in `workspace.unit`; the summary is for list/filter.
        assert!(case.get("decorators").is_none());
        assert!(case.get("defLine").is_none());
    }

    #[test]
    fn create_renderer_escapes_quoted_values_in_one_pass() {
        let mut values = BTreeMap::new();
        values.insert("module".to_string(), "api".to_string());
        values.insert("name".to_string(), "add_user".to_string());
        values.insert("title".to_string(), "a\"b {module}".to_string());
        let rendered = render_template("def test_{name}():\n    {{title}}\n", &values);
        assert_eq!(rendered, "def test_add_user():\n    \"a\\\"b {module}\"\n");
        assert_eq!(
            render_target("{module}/test_{name}.py", &values).expect("target"),
            "api/test_add_user.py"
        );
        assert_eq!(
            render_target("tests/test_{missing}.py", &values).expect_err("missing"),
            "目标路径残留未知占位符 {missing}"
        );
    }

    #[test]
    fn unchanged_projection_carries_no_units_and_bumps_revision() {
        let index = WorkspaceIndex::default();
        index.replace_all("cases", vec![case_unit("file:a.py", json!([]))]);
        assert_eq!(index.projection("cases", Some("v1"))["unchanged"], true);
        assert_eq!(
            index.projection("cases", Some("v1"))["units"]
                .as_array()
                .map(Vec::len),
            Some(0)
        );
        index.apply("cases", vec![case_unit("file:b.py", json!([]))]);
        assert_eq!(index.version("cases"), "v2");
        assert_eq!(index.counts()["cases"], 2);
    }

    #[test]
    fn run_target_and_tags_are_kept_only_when_they_add_something() {
        let index = WorkspaceIndex::default();
        index.replace_all(
            "cases",
            vec![case_unit(
                "file:a.py",
                json!([
                    { "key": "pkg/a.py::test_x", "runTarget": "pkg/a.py::test_x" },
                    { "key": "pkg/a.py::test_y", "runTarget": "pkg/a.py::test_y[1]", "traits": { "tags": ["smoke"] } },
                ]),
            )],
        );
        let cases = &index.projection("cases", None)["units"][0]["payload"]["cases"];
        assert!(cases[0].get("runTarget").is_none());
        assert_eq!(cases[1]["runTarget"], "pkg/a.py::test_y[1]");
        assert_eq!(cases[1]["tags"][0], "smoke");
    }

    #[test]
    fn data_projection_never_carries_rows_and_keeps_the_known_keys() {
        let unit = UnitRecord {
            kind: "data",
            uri: "file:test_data/demo.yaml".to_string(),
            version: "v1".to_string(),
            inputs: vec![],
            payload: json!({
                "groups": [{
                    "id": "demo#g",
                    "name": "g",
                    "rowCount": 2,
                    "rows": [["a"], ["b"]],
                    "secretPaths": ["0.1"],
                    "columns": [{ "name": "a", "type": "string", "secret": false }],
                }],
            }),
        };
        let index = WorkspaceIndex::default();
        index.replace_all("data", vec![unit]);
        let projection = index.projection("data", None);
        let group = &projection["units"][0]["payload"]["groups"][0];
        assert_eq!(group["rowCount"], 2);
        assert!(group.get("rows").is_none());
        assert!(group.get("secretPaths").is_none());
        assert!(group.get("id").is_none());
        assert!(group.get("source").is_none());
        assert_eq!(group["columns"], json!([{ "name": "a" }]));
        assert_eq!(group["bindings"], json!([]));
    }

    #[test]
    fn data_projection_drops_defaults_and_compacts_columns_and_bindings() {
        let payload = json!({
            "groups": [
                {
                    "id": "test_data/a.yaml#empty",
                    "name": "empty",
                    "source": { "uri": "file:test_data/a.yaml", "format": "yaml" },
                    "columns": [{ "name": "name", "type": "string", "secret": false }],
                    "rowCount": 0,
                    "labels": {},
                    "issues": [],
                    "desc": "",
                    "form": "mapping",
                    "bindings": [],
                },
                {
                    "id": "test_data/a.yaml#rich",
                    "name": "rich",
                    "source": { "uri": "file:test_data/a.yaml", "format": "yaml" },
                    "columns": [
                        { "name": "name", "type": "string", "secret": false },
                        { "name": "age", "type": "integer", "secret": false },
                        { "name": "token", "type": "string", "secret": true },
                        { "name": "options", "type": "object", "secret": true },
                    ],
                    "rowCount": 3,
                    "labels": { "env": "beta" },
                    "issues": [{
                        "code": "plaintext-secret",
                        "level": "warn",
                        "message": "明文凭据：token",
                    }],
                    "desc": "创建用户",
                    "form": "list",
                    "bindings": [
                        {
                            "testFile": "tests/test_a.py",
                            "className": "",
                            "testName": "test_plain",
                            "markerLine": 0,
                            "params": [],
                            "fixtures": [],
                        },
                        {
                            "testFile": "tests/test_a.py",
                            "className": "TestUser",
                            "testName": "test_create",
                            "markerLine": 12,
                            "params": ["name"],
                            "fixtures": ["client"],
                        },
                    ],
                },
            ],
        });
        let projected = slim_data(&payload);
        let groups = projected["groups"].as_array().expect("groups");
        assert_eq!(
            groups[0],
            json!({
                "name": "empty",
                "columns": [{ "name": "name" }],
                "bindings": [],
            })
        );
        let rich = &groups[1];
        assert_eq!(rich["name"], "rich");
        assert!(rich.get("id").is_none());
        assert!(rich.get("source").is_none());
        assert_eq!(
            rich["columns"],
            json!([
                { "name": "name" },
                { "name": "age", "type": "integer" },
                { "name": "token", "secret": true },
                { "name": "options", "type": "object", "secret": true },
            ])
        );
        assert_eq!(rich["rowCount"], 3);
        assert_eq!(rich["labels"], json!({ "env": "beta" }));
        assert_eq!(rich["issues"][0]["code"], "plaintext-secret");
        assert_eq!(rich["desc"], "创建用户");
        assert_eq!(rich["form"], "list");
        assert_eq!(
            rich["bindings"],
            json!([
                { "testFile": "tests/test_a.py", "testName": "test_plain" },
                {
                    "testFile": "tests/test_a.py",
                    "testName": "test_create",
                    "className": "TestUser",
                    "markerLine": 12,
                    "params": ["name"],
                    "fixtures": ["client"],
                },
            ])
        );
    }

    #[test]
    fn full_projection_is_reused_until_the_revision_changes() {
        fn data_unit(count: u32) -> UnitRecord {
            UnitRecord {
                kind: "data",
                uri: "file:test_data/a.yaml".to_string(),
                version: format!("v{count}"),
                inputs: vec![],
                payload: json!({
                    "groups": [{
                        "id": "test_data/a.yaml#users",
                        "name": "users",
                        "source": { "uri": "file:test_data/a.yaml", "format": "yaml" },
                        "columns": [{ "name": "name", "type": "string", "secret": false }],
                        "rowCount": count,
                        "labels": {},
                        "issues": [],
                        "desc": "",
                        "form": "mapping",
                        "bindings": [],
                    }],
                }),
            }
        }

        let index = WorkspaceIndex::default();
        index.replace_all("data", vec![data_unit(1)]);
        let first = index.projection_with_root("data", None, Some("test_data"));
        let second = index.projection_with_root("data", None, Some("test_data"));
        assert!(Arc::ptr_eq(&first, &second));
        assert_eq!(second["dataRoot"], "test_data");
        assert_eq!(second["units"][0]["payload"]["groups"][0]["rowCount"], 1);

        // A different root is a different payload even at the same revision.
        let other_root = index.projection_with_root("data", None, Some("elsewhere"));
        assert!(!Arc::ptr_eq(&first, &other_root));
        assert_eq!(other_root["dataRoot"], "elsewhere");

        index.apply("data", vec![data_unit(2)]);
        let third = index.projection_with_root("data", None, Some("test_data"));
        assert!(!Arc::ptr_eq(&first, &third));
        assert_eq!(third["version"], "v2");
        assert_eq!(third["units"][0]["payload"]["groups"][0]["rowCount"], 2);

        let unchanged = index.projection_with_root("data", Some("v2"), Some("test_data"));
        assert_eq!(unchanged["unchanged"], true);
        assert_eq!(unchanged["dataRoot"], "test_data");
        assert_eq!(unchanged["units"].as_array().map(Vec::len), Some(0));
    }

    #[test]
    fn data_projection_stays_compact_for_many_groups() {
        let groups: Vec<Value> = (0..2000)
            .map(|index| {
                json!({
                    "id": format!("test_data/test_cases/users.yaml#scenario_{index}"),
                    "name": format!("scenario_{index}_create_user"),
                    "source": {
                        "uri": "file:test_data/test_cases/users.yaml",
                        "format": "yaml",
                    },
                    "columns": [
                        { "name": "desc", "type": "string", "secret": false },
                        { "name": "username", "type": "string", "secret": false },
                        { "name": "password", "type": "string", "secret": false },
                        { "name": "role", "type": "string", "secret": false },
                        { "name": "enabled", "type": "string", "secret": false },
                    ],
                    "rowCount": 5,
                    "labels": { "env": "beta" },
                    "issues": [],
                    "desc": "创建用户的正常、异常与权限场景",
                    "form": "mapping",
                    "bindings": [],
                })
            })
            .collect();
        let full = json!({ "groups": groups });
        let projected = slim_data(&full);
        let full_bytes = serde_json::to_vec(&full).expect("full JSON").len();
        let slim_bytes = serde_json::to_vec(&projected).expect("slim JSON").len();
        eprintln!("data projection: {full_bytes} -> {slim_bytes} bytes for 2000 groups");
        assert!(
            slim_bytes * 2 < full_bytes,
            "expected less than half the old payload: {slim_bytes} vs {full_bytes}"
        );
        let group = &projected["groups"][0];
        assert!(group.get("id").is_none());
        assert!(group.get("source").is_none());
        assert_eq!(group["columns"][0], json!({ "name": "desc" }));
    }

    #[test]
    fn key_prefix_needs_two_keys_and_a_boundary() {
        assert_eq!(
            key_prefix(&["tests/a.py::test_x".into(), "tests/a.py::test_y".into()]),
            "tests/a.py::"
        );
        assert_eq!(key_prefix(&["a".into(), "ab".into()]), "");
        assert_eq!(key_prefix(&["abc::x".into()]), "");
    }

    #[test]
    fn case_leaf_matches_the_ui_rule() {
        assert_eq!(case_leaf("tests/a.py::test_one"), "test_one");
        assert_eq!(case_leaf("pkg.Class.test"), "test");
        assert_eq!(case_leaf("plain"), "plain");
    }

    #[test]
    fn units_are_validated_before_entering_the_index() {
        let result = json!({
            "units": [
                { "kind": "case", "uri": "file:a.py", "version": "v1", "payload": { "cases": [] } },
            ],
        });
        let units = validate_units(&result).expect("valid");
        assert_eq!(units.len(), 1);
        assert_eq!(units[0].kind, "cases");

        let bad = json!({ "units": [{ "kind": "nope", "uri": "file:a.py" }] });
        assert_eq!(
            validate_units(&bad).expect_err("bad kind").code,
            "E_ENGINE_SCHEMA"
        );
    }

    #[test]
    fn start_run_reports_toolchain_failures() {
        static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let base = std::env::temp_dir().join(format!(
            "autotest-workspace-toolchain-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, std::sync::atomic::Ordering::SeqCst)
        ));
        let project = base.join("project");
        let engine = base.join("engine");
        let app_data = base.join("appdata");
        std::fs::create_dir_all(project.join("tests")).expect("tests");
        std::fs::create_dir_all(&engine).expect("engine");
        std::fs::create_dir_all(&app_data).expect("appdata");
        std::fs::write(
            engine.join("autotest.engine.yaml"),
            r#"schemaVersion: 2
id: "builtin-pytest"
kind: "installed"
protocol: "2.1"
language: { id: "python", extensions: [".py"] }
runtime:
  kind: "python"
  tools:
    - { name: "python", probe: ["{python}", "-c", "import sys; sys.exit(2)"] }
execution:
  mode: "command"
  cwd: "."
  argv: ["{python}", "-c", "print(1)"]
authoring:
  roots:
    - rootKind: "testCase"
"#,
        )
        .expect("manifest");
        write_project_file(
            &project,
            &[ProjectRoot {
                id: "tests".into(),
                kind: "testCase".into(),
                path: "tests".into(),
            }],
            Some("builtin-pytest"),
        )
        .expect("project file");
        let host =
            Arc::new(HostProject::open(&project, &app_data, &[engine]).expect("open project"));
        let workspace = Workspace::new(host, None);
        let error = workspace
            .start_run(&json!({ "targets": [], "label": "tools" }))
            .expect_err("toolchain must fail");
        assert_eq!(error.code, "E_TOOLCHAIN");
        let data = error.data.expect("toolchain data");
        assert_eq!(data["detail"][0]["name"], "tool:python");
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn case_create_renders_escaped_values_and_validates_before_writing() {
        static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let base = std::env::temp_dir().join(format!(
            "autotest-workspace-create-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, std::sync::atomic::Ordering::SeqCst)
        ));
        let project = base.join("project");
        let app_data = base.join("appdata");
        std::fs::create_dir_all(project.join("tests")).expect("tests");
        std::fs::create_dir_all(&app_data).expect("appdata");
        let engine = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("..")
            .join("..")
            .join("engine");
        let engine =
            crate::paths::simplify_path(engine.canonicalize().unwrap_or_else(|_| engine.clone()));
        if crate::python::resolve_python(&project, Some(&engine)).is_none() {
            eprintln!("skip: python unavailable");
            let _ = std::fs::remove_dir_all(&base);
            return;
        }
        write_project_file(
            &project,
            &[ProjectRoot {
                id: "tests".into(),
                kind: "testCase".into(),
                path: "tests".into(),
            }],
            Some("builtin-pytest"),
        )
        .expect("project file");
        let host =
            Arc::new(HostProject::open(&project, &app_data, &[engine]).expect("open project"));
        let workspace = Workspace::new(host, None);
        let fields = json!({
            "module": "api",
            "name": "quoted",
            "title": "含 \"引号\" 与 {module}",
        });
        let fields = fields.as_object().expect("fields").clone();
        let created = workspace
            .case_create("pytest-case", &fields, None, Some("tests"))
            .expect("create");
        assert_eq!(created["path"], "tests/api/test_quoted.py");
        let text = std::fs::read_to_string(project.join("tests/api/test_quoted.py"))
            .expect("created case");
        assert!(text.contains("import pytest"));
        assert!(!text.contains("allure"));
        assert!(text.contains("含 \\\"引号\\\" 与 {module}"));

        let bad = json!({
            "module": "api",
            "name": "bad name",
            "title": "x",
        });
        let bad = bad.as_object().expect("bad fields").clone();
        let error = workspace
            .case_create("pytest-case", &bad, None, Some("tests"))
            .expect_err("invalid python must be rejected");
        assert_eq!(error.code, "E_VALIDATION");
        assert!(!project.join("tests/api/test_bad name.py").exists());
        drop(workspace);
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn case_templates_reflect_the_builtin_manifest() {
        static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let base = std::env::temp_dir().join(format!(
            "autotest-workspace-templates-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, std::sync::atomic::Ordering::SeqCst)
        ));
        let project = base.join("project");
        let app_data = base.join("appdata");
        std::fs::create_dir_all(project.join("tests")).expect("tests");
        std::fs::create_dir_all(&app_data).expect("appdata");
        write_project_file(
            &project,
            &[ProjectRoot {
                id: "tests".into(),
                kind: "testCase".into(),
                path: "tests".into(),
            }],
            Some("builtin-pytest"),
        )
        .expect("project file");
        let engine = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("..")
            .join("..")
            .join("engine");
        let host =
            Arc::new(HostProject::open(&project, &app_data, &[engine]).expect("open project"));
        let workspace = Workspace::new(host, None);
        let templates = workspace.case_templates();
        assert_eq!(templates["create"], true, "{templates}");
        assert!(templates.get("engineId").is_none(), "{templates}");
        assert!(templates["templates"]
            .as_array()
            .expect("templates")
            .iter()
            .any(
                |template| template["id"] == "pytest-case" && template["roots"][0]["id"] == "tests"
            ));
        let field_names: Vec<&str> = templates["templates"][0]["fields"]
            .as_array()
            .expect("fields")
            .iter()
            .filter_map(|field| field["name"].as_str())
            .collect();
        assert_eq!(field_names, ["module", "name", "title"]);
        assert_eq!(templates["templates"][0]["fields"][0]["label"], "模块目录");
        assert!(templates["templates"][0]["fields"]
            .as_array()
            .expect("fields")
            .iter()
            .all(|field| field["name"] != "tags"));
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn runtime_payloads_carry_no_engine_binding_or_trust_state() {
        let base = std::env::temp_dir().join(format!(
            "autotest-workspace-no-binding-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|duration| duration.as_nanos())
                .unwrap_or(0)
        ));
        let project = base.join("project");
        let app_data = base.join("appdata");
        std::fs::create_dir_all(project.join("tests")).expect("tests");
        write_project_file(
            &project,
            &[ProjectRoot {
                id: "tests".into(),
                kind: "testCase".into(),
                path: "tests".into(),
            }],
            None,
        )
        .expect("project file");
        let engine = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("..")
            .join("..")
            .join("engine");
        let host =
            Arc::new(HostProject::open(&project, &app_data, &[engine]).expect("open project"));
        let workspace = Workspace::new(host, None);

        let info = workspace.project_info();
        assert!(info.get("registry").is_none(), "project.info.registry");
        assert!(
            info.get("engine").is_none(),
            "project.info.engine is folded into project.engine"
        );
        let engine = &info["project"]["engine"];
        assert!(engine.get("trusted").is_none(), "engine.trusted");
        assert!(engine.get("source").is_none(), "engine.source");
        assert!(engine["runnable"].is_boolean(), "engine.runnable");
        assert!(engine["editable"].is_boolean(), "engine.editable");
        assert!(engine["capabilities"].is_array(), "engine.capabilities");
        let summary = workspace.project_summary();
        assert!(summary["engine"].get("trusted").is_none(), "summary engine");
        assert!(
            summary["engine"]["root"].is_string(),
            "summary engine root is authoritative"
        );
        assert!(summary.get("healthy").is_none(), "summary healthy");
        assert!(summary.get("engineRoot").is_none(), "summary engineRoot");
        assert!(
            summary.get("writableRoots").is_none(),
            "summary writableRoots"
        );
        assert!(summary.get("warnings").is_none(), "summary warnings");
        let status = workspace.status();
        assert!(status.get("trust").is_none(), "workspace.status.trust");
        let open = workspace.open();
        assert!(open.get("trust").is_none(), "workspace.open.trust");
        assert!(
            open.get("engineRoot").is_none(),
            "workspace.open.engineRoot"
        );
        assert!(
            open["engine"]["root"].is_string(),
            "workspace.open engine root is authoritative"
        );
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn repair_python_picks_and_persists_a_working_interpreter() {
        static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let base = std::env::temp_dir().join(format!(
            "autotest-workspace-repair-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, std::sync::atomic::Ordering::SeqCst)
        ));
        let project = base.join("project");
        let engine = base.join("engine");
        let app_data = base.join("appdata");
        std::fs::create_dir_all(project.join("tests")).expect("tests");
        std::fs::create_dir_all(&engine).expect("engine");
        std::fs::create_dir_all(&app_data).expect("appdata");
        std::fs::write(
            engine.join("autotest.engine.yaml"),
            r#"schemaVersion: 2
id: "builtin-pytest"
kind: "installed"
protocol: "2.1"
language: { id: "python", extensions: [".py"] }
runtime:
  kind: "python"
  tools:
    - { name: "python", probe: ["{python}", "--version"], minVersion: "3.11" }
    - { name: "pytest", probe: ["{python}", "-c", "import pytest; print(pytest.__version__)"], minVersion: "7.0" }
execution:
  mode: "command"
  cwd: "."
  argv: ["{python}", "-c", "print(1)"]
authoring:
  roots:
    - rootKind: "testCase"
"#,
        )
        .expect("manifest");
        write_project_file(
            &project,
            &[ProjectRoot {
                id: "tests".into(),
                kind: "testCase".into(),
                path: "tests".into(),
            }],
            Some("builtin-pytest"),
        )
        .expect("project file");
        let host =
            Arc::new(HostProject::open(&project, &app_data, &[engine]).expect("open project"));
        let workspace = Workspace::new(host, None);
        let result = workspace.repair_python(false).expect("repair");
        assert_eq!(result["ok"], true, "{result}");
        let python = result["python"].as_str().expect("python");
        let config = crate::project_config::ProjectConfigStore::new(&app_data)
            .get(&project)
            .expect("config");
        assert_eq!(config.python.as_deref(), Some(python));
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn run_service_uses_the_project_interpreter() {
        static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let base = std::env::temp_dir().join(format!(
            "autotest-workspace-run-python-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, std::sync::atomic::Ordering::SeqCst)
        ));
        let project = base.join("project");
        let engine = base.join("engine");
        let app_data = base.join("appdata");
        std::fs::create_dir_all(project.join("tests")).expect("tests");
        std::fs::create_dir_all(&engine).expect("engine");
        std::fs::create_dir_all(&app_data).expect("appdata");
        std::fs::write(
            engine.join("autotest.engine.yaml"),
            r#"schemaVersion: 2
id: "builtin-pytest"
kind: "installed"
protocol: "2.1"
language: { id: "python", extensions: [".py"] }
runtime: { kind: "python" }
execution:
  mode: "command"
  cwd: "."
  argv: ["{python}", "-c", "print(1)"]
authoring:
  roots:
    - rootKind: "testCase"
"#,
        )
        .expect("manifest");
        write_project_file(
            &project,
            &[ProjectRoot {
                id: "tests".into(),
                kind: "testCase".into(),
                path: "tests".into(),
            }],
            Some("builtin-pytest"),
        )
        .expect("project file");
        let venv = project.join(".venv");
        #[cfg(windows)]
        let venv_python = venv.join("Scripts").join("python.exe");
        #[cfg(not(windows))]
        let venv_python = venv.join("bin").join("python");
        std::fs::create_dir_all(venv_python.parent().expect("venv bin")).expect("venv bin");
        std::fs::write(&venv_python, b"#!fake").expect("fake venv python");
        let host =
            Arc::new(HostProject::open(&project, &app_data, &[engine]).expect("open project"));
        let workspace = Workspace::new(host, None);

        // Without an explicit choice, the project's .venv wins over PATH.
        let service = workspace.run_service().expect("run service");
        assert_eq!(
            std::path::Path::new(service.python()),
            venv_python.as_path()
        );

        // An explicit project choice replaces the cached service's interpreter.
        let custom = project.join("custom").join("python.exe");
        std::fs::create_dir_all(custom.parent().expect("custom dir")).expect("custom dir");
        std::fs::write(&custom, b"#!fake").expect("fake custom python");
        let mut store = crate::project_config::ProjectConfigStore::new(&app_data);
        store.set(
            &project,
            Vec::new(),
            crate::project_config::PythonChoice(Some(Some(custom.to_string_lossy().into_owned()))),
            None,
        );
        let configured = workspace.run_service().expect("configured run service");
        assert_eq!(std::path::Path::new(configured.python()), custom.as_path());
        let _ = std::fs::remove_dir_all(&base);
    }
}
