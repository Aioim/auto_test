//! Engine manifest v2 (`autotest.engine.yaml`).
//!
//! The manifest is the only engine knowledge the host has before spawning code:
//! how to start the analyzer, which project root kinds may be edited, how tests
//! run, and what the engine can do. It is validated strictly — unknown fields
//! are rejected and command placeholders are scoped — so a typo cannot silently
//! disable behaviour.
//!
//! Capabilities are **derived** from the manifest structure (never declared), so
//! the two cannot contradict each other. Mirrors the sidecar's
//! `engines/manifest.py`; the host reads the same files and reaches the same
//! decisions.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use serde::Deserialize;
use serde_json::{json, Value};
use serde_yaml::Value as Yaml;
use sha2::{Digest, Sha256};

use super::adapter::AdapterLaunch;
use super::error::HostError;
use super::paths::simplify_path;

pub const MANIFEST_FILE: &str = "autotest.engine.yaml";
pub const SCHEMA_VERSION: i64 = 2;
pub const KINDS: [&str; 3] = ["builtin", "installed", "project"];
pub const ROOT_KINDS: [&str; 3] = ["code", "testCase", "testData"];
pub const EXECUTION_MODES: [&str; 3] = ["command", "adapter", "none"];
pub const TARGET_MODES: [&str; 2] = ["file", "case"];
pub const RESULT_FORMATS: [&str; 3] = ["junit", "allure", "ctrf"];
pub const CLEAN_MODES: [&str; 2] = ["none", "run"];
pub const ARTIFACT_MODES: [&str; 2] = ["copy", "reference"];
pub const VALIDATE_LEVELS: [&str; 3] = ["syntax", "collect", "none"];
pub const PROVIDES: [&str; 2] = ["cases", "data"];
pub const DEFAULT_JOIN: [&str; 3] = ["key", "resultKeys", "title"];
pub const DEFAULT_MAX_ANALYZE_MS: u64 = 120_000;

/// A manifest is missing, unreadable, or does not match the v2 schema.
#[derive(Debug, Clone)]
pub struct ManifestError {
    pub code: &'static str,
    pub message: String,
    pub path: Option<PathBuf>,
    pub field: Option<String>,
}

impl ManifestError {
    pub fn new(message: impl Into<String>, path: Option<&Path>, field: Option<&str>) -> Self {
        Self {
            code: "E_ENGINE_SCHEMA",
            message: message.into(),
            path: path.map(Path::to_path_buf),
            field: field.map(str::to_string),
        }
    }

    pub fn to_host_error(&self) -> HostError {
        let mut data = serde_json::Map::new();
        data.insert("code".into(), json!(self.code));
        data.insert("stage".into(), json!("manifest"));
        data.insert("message".into(), json!(self.message));
        data.insert(
            "detail".into(),
            match &self.path {
                Some(path) => json!(path.to_string_lossy()),
                None => Value::Null,
            },
        );
        if let Some(field) = &self.field {
            data.insert("field".into(), json!(field));
        }
        let mut error = HostError::new(self.code, self.message.clone());
        error.data = Some(Value::Object(data));
        error
    }
}

impl std::fmt::Display for ManifestError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(formatter, "{}: {}", self.code, self.message)
    }
}

impl std::error::Error for ManifestError {}

// ---------------------------------------------------------------------------
// Raw schema (unknown fields rejected by serde)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
struct RawManifest {
    schema_version: i64,
    id: String,
    #[serde(default)]
    name: Option<String>,
    #[serde(default)]
    version: Option<String>,
    kind: String,
    protocol: String,
    language: RawLanguage,
    runtime: RawRuntime,
    #[serde(default)]
    execution: Option<RawExecution>,
    #[serde(default)]
    analysis: Option<RawAnalysis>,
    #[serde(default)]
    authoring: Option<RawAuthoring>,
    #[serde(default)]
    watch: Option<RawWatch>,
    #[serde(default)]
    integrity: Option<RawIntegrity>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
struct RawLanguage {
    id: String,
    #[serde(default)]
    extensions: Vec<String>,
    #[serde(default)]
    test_patterns: Vec<String>,
    #[serde(default)]
    data_patterns: Vec<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
struct RawRuntime {
    kind: String,
    #[serde(default)]
    tools: Vec<RawTool>,
    #[serde(default)]
    env: BTreeMap<String, String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
struct RawTool {
    name: String,
    probe: Vec<String>,
    #[serde(default)]
    min_version: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
struct RawAdapter {
    command: Vec<String>,
    #[serde(default = "default_cwd")]
    cwd: String,
    #[serde(default)]
    env: BTreeMap<String, String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
struct RawAnalysis {
    #[serde(default)]
    adapter: Option<RawAdapter>,
    #[serde(default)]
    provides: Vec<String>,
    #[serde(default = "default_one")]
    schema: u64,
    #[serde(default)]
    global_inputs: Vec<String>,
    #[serde(default)]
    extensions: Vec<String>,
    #[serde(default = "default_max_analyze")]
    max_analyze_ms: u64,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
struct RawTargets {
    mode: String,
    argv: Vec<String>,
    #[serde(default = "default_join_separator")]
    join: String,
    #[serde(default)]
    default: Vec<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
struct RawEnv {
    #[serde(default)]
    argv: Vec<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
struct RawRetention {
    #[serde(default = "default_retention_runs")]
    max_runs: u64,
    #[serde(default = "default_retention_bytes")]
    max_bytes: u64,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
struct RawResults {
    format: String,
    dir: String,
    #[serde(default = "default_clean")]
    clean: String,
    #[serde(default = "default_artifacts")]
    artifacts: String,
    #[serde(default)]
    retention: Option<RawRetention>,
    #[serde(default)]
    join: Option<Vec<String>>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
struct RawExecution {
    #[serde(default = "default_execution_mode")]
    mode: String,
    #[serde(default = "default_cwd")]
    cwd: String,
    #[serde(default)]
    argv: Vec<String>,
    #[serde(default)]
    targets: Option<RawTargets>,
    #[serde(default)]
    filters: Option<serde_yaml::Mapping>,
    #[serde(default)]
    env: Option<RawEnv>,
    #[serde(default)]
    results: Option<RawResults>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
struct RawAuthoringRoot {
    root_kind: String,
    #[serde(default)]
    include: Vec<String>,
    #[serde(default)]
    exclude: Vec<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
struct RawValidate {
    #[serde(default = "default_syntax")]
    level: String,
    #[serde(default = "default_validate_timeout")]
    timeout_sec: f64,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
struct RawCreateField {
    name: String,
    #[serde(rename = "type", default = "default_string_type")]
    type_name: String,
    #[serde(default)]
    required: bool,
    #[serde(rename = "default", default)]
    default: Option<Yaml>,
    #[serde(default)]
    label: Option<String>,
    #[serde(default)]
    help: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
struct RawCreate {
    id: String,
    #[serde(default)]
    name: Option<String>,
    template: String,
    target: String,
    #[serde(default = "default_test_case")]
    root_kind: String,
    #[serde(default)]
    fields: Vec<RawCreateField>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
struct RawAuthoring {
    #[serde(default)]
    roots: Vec<RawAuthoringRoot>,
    #[serde(default)]
    validate: Option<RawValidate>,
    #[serde(default)]
    create: Vec<RawCreate>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
struct RawWatch {
    #[serde(default)]
    extensions: Vec<String>,
    #[serde(default)]
    ignore: Vec<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
struct RawIntegrity {
    #[serde(default)]
    files: Option<String>,
}

fn default_cwd() -> String {
    ".".to_string()
}
fn default_one() -> u64 {
    1
}
fn default_max_analyze() -> u64 {
    DEFAULT_MAX_ANALYZE_MS
}
fn default_join_separator() -> String {
    ",".to_string()
}
fn default_retention_runs() -> u64 {
    50
}
fn default_retention_bytes() -> u64 {
    2 * 1024 * 1024 * 1024
}
fn default_clean() -> String {
    "run".to_string()
}
fn default_artifacts() -> String {
    "copy".to_string()
}
fn default_execution_mode() -> String {
    "none".to_string()
}
fn default_syntax() -> String {
    "syntax".to_string()
}
fn default_validate_timeout() -> f64 {
    10.0
}
fn default_string_type() -> String {
    "string".to_string()
}
fn default_test_case() -> String {
    "testCase".to_string()
}

// ---------------------------------------------------------------------------
// Validated model
// ---------------------------------------------------------------------------

#[derive(Debug, Clone)]
pub struct LanguageSpec {
    pub id: String,
    pub extensions: Vec<String>,
    pub test_patterns: Vec<String>,
    pub data_patterns: Vec<String>,
}

#[derive(Debug, Clone)]
pub struct ToolProbe {
    pub name: String,
    pub probe: Vec<String>,
    pub min_version: Option<String>,
}

#[derive(Debug, Clone)]
pub struct RuntimeSpec {
    pub kind: String,
    pub tools: Vec<ToolProbe>,
    pub env: BTreeMap<String, String>,
}

#[derive(Debug, Clone)]
pub struct AdapterSpec {
    pub command: Vec<String>,
    pub cwd: String,
    pub env: BTreeMap<String, String>,
}

#[derive(Debug, Clone)]
pub struct AnalysisSpec {
    pub adapter: Option<AdapterSpec>,
    pub provides: Vec<String>,
    pub schema: u64,
    pub global_inputs: Vec<String>,
    pub extensions: Vec<String>,
    pub max_analyze_ms: u64,
}

#[derive(Debug, Clone)]
pub struct FilterSpec {
    pub name: String,
    pub argv: Vec<String>,
}

#[derive(Debug, Clone)]
pub struct TargetsSpec {
    pub mode: String,
    pub argv: Vec<String>,
    pub join: String,
    pub default: Vec<String>,
}

#[derive(Debug, Clone)]
pub struct ResultsSpec {
    pub format: String,
    pub dir: String,
    pub clean: String,
    pub artifacts: String,
    pub max_runs: u64,
    pub max_bytes: u64,
    pub join: Vec<String>,
}

#[derive(Debug, Clone)]
pub struct ExecutionSpec {
    pub mode: String,
    pub cwd: String,
    pub argv: Vec<String>,
    pub targets: Option<TargetsSpec>,
    pub filters: Vec<FilterSpec>,
    pub env_argv: Vec<String>,
    pub results: Option<ResultsSpec>,
}

#[derive(Debug, Clone)]
pub struct AuthoringRoot {
    pub root_kind: String,
    pub include: Vec<String>,
    pub exclude: Vec<String>,
}

#[derive(Debug, Clone)]
pub struct CreateField {
    pub name: String,
    pub type_name: String,
    pub required: bool,
    pub default: Option<Value>,
    pub label: Option<String>,
    pub help: Option<String>,
}

#[derive(Debug, Clone)]
pub struct CreateSpec {
    pub id: String,
    pub name: String,
    pub template: String,
    pub target: String,
    pub root_kind: String,
    pub fields: Vec<CreateField>,
}

#[derive(Debug, Clone)]
pub struct AuthoringSpec {
    pub roots: Vec<AuthoringRoot>,
    pub validate_level: String,
    pub validate_timeout_sec: f64,
    pub create: Vec<CreateSpec>,
}

#[derive(Debug, Clone)]
pub struct WatchSpec {
    pub extensions: Vec<String>,
    pub ignore: Vec<String>,
}

/// A validated engine manifest.
#[derive(Debug, Clone)]
pub struct EngineManifest {
    pub path: PathBuf,
    pub id: String,
    pub name: String,
    pub version: String,
    pub kind: String,
    /// `(major, minor)`.
    pub protocol: (u32, u32),
    pub language: LanguageSpec,
    pub runtime: RuntimeSpec,
    pub analysis: Option<AnalysisSpec>,
    pub execution: ExecutionSpec,
    pub authoring: AuthoringSpec,
    pub watch: WatchSpec,
    pub integrity_files: Option<String>,
}

impl EngineManifest {
    /// The manifest directory (the engine package root).
    pub fn root(&self) -> &Path {
        self.path.parent().unwrap_or(Path::new("."))
    }

    /// Project root kinds the engine allows editing.
    pub fn authoring_kinds(&self) -> Vec<String> {
        self.authoring
            .roots
            .iter()
            .map(|root| root.root_kind.clone())
            .collect()
    }

    pub fn has_analyzer(&self) -> bool {
        self.analysis
            .as_ref()
            .and_then(|analysis| analysis.adapter.as_ref())
            .is_some()
    }

    /// Derived capabilities (design doc 5.2). Never declared by hand.
    pub fn available(&self) -> [(&'static str, bool); 7] {
        let has_analyzer = self.has_analyzer();
        let provides: Vec<&str> = self
            .analysis
            .as_ref()
            .map(|analysis| analysis.provides.iter().map(String::as_str).collect())
            .unwrap_or_default();
        [
            ("run", self.execution.mode != "none"),
            ("results", self.execution.results.is_some()),
            ("cases", has_analyzer && provides.contains(&"cases")),
            ("data", has_analyzer && provides.contains(&"data")),
            ("edit", !self.authoring.roots.is_empty()),
            (
                "validate",
                has_analyzer && self.authoring.validate_level != "none",
            ),
            ("create", !self.authoring.create.is_empty()),
        ]
    }

    pub fn has(&self, capability: &str) -> bool {
        self.available()
            .iter()
            .any(|(name, enabled)| *name == capability && *enabled)
    }

    pub fn capabilities(&self) -> Vec<&'static str> {
        let mut names: Vec<&'static str> = self
            .available()
            .iter()
            .filter(|(_name, enabled)| *enabled)
            .map(|(name, _enabled)| *name)
            .collect();
        names.sort_unstable();
        names
    }

    /// The UI's editing gate: `readonly` / `runner` / `authoring` / `full`.
    pub fn profile(&self, trusted: bool) -> &'static str {
        if !trusted {
            return "readonly";
        }
        let available = self.available();
        let enabled = |name: &str| {
            available
                .iter()
                .any(|(capability, on)| *capability == name && *on)
        };
        match (enabled("run"), enabled("edit")) {
            (true, true) => "full",
            (false, true) => "authoring",
            (true, false) => "runner",
            (false, false) => "readonly",
        }
    }

    /// Absolute cwd of the analyzer process.
    pub fn adapter_cwd(&self) -> Option<PathBuf> {
        let analysis = self.analysis.as_ref()?;
        let adapter = analysis.adapter.as_ref()?;
        let joined = self.root().join(Path::new(&adapter.cwd));
        Some(simplify_path(joined.canonicalize().unwrap_or(joined)))
    }

    /// How to start the analyzer for this engine, given a project interpreter.
    pub fn adapter_launch(&self, python: &str) -> Option<AdapterLaunch> {
        let analysis = self.analysis.as_ref()?;
        let adapter = analysis.adapter.as_ref()?;
        let mut command = adapter.command.iter();
        let program = command.next()?.replace("{python}", python);
        let args: Vec<String> = command
            .map(|argument| argument.replace("{python}", python))
            .collect();
        let mut launch = AdapterLaunch::new(program).args(args);
        if let Some(cwd) = self.adapter_cwd() {
            launch = launch.cwd(cwd);
        }
        // Runtime env is the base; adapter env wins on conflicts.
        for (key, value) in &self.runtime.env {
            launch = launch.env(key.clone(), value.clone());
        }
        for (key, value) in &adapter.env {
            launch = launch.env(key.clone(), value.clone());
        }
        Some(launch)
    }

    /// Best-effort analyzer entry file, for trust hashing.
    pub fn adapter_entry_path(&self) -> Option<PathBuf> {
        let analysis = self.analysis.as_ref()?;
        let adapter = analysis.adapter.as_ref()?;
        let cwd = self.adapter_cwd()?;
        let mut bases = vec![cwd, self.root().to_path_buf()];
        bases.dedup();
        let suffixes = [
            ".py", ".js", ".mjs", ".cjs", ".ts", ".go", ".jar", ".sh", ".cmd", ".bat", ".exe",
        ];
        for token in adapter.command.iter().skip(1) {
            if suffixes.iter().any(|suffix| token.ends_with(suffix)) {
                for base in &bases {
                    let candidate = base.join(token);
                    let candidate = simplify_path(candidate.canonicalize().unwrap_or(candidate));
                    if candidate.is_file() {
                        return Some(candidate);
                    }
                }
            }
        }
        if let Some(index) = adapter.command.iter().position(|token| token == "-m") {
            if let Some(module) = adapter.command.get(index + 1) {
                let relative = format!("{}.py", module.replace('.', "/"));
                for base in &bases {
                    let candidate = base.join(&relative);
                    let candidate = simplify_path(candidate.canonicalize().unwrap_or(candidate));
                    if candidate.is_file() {
                        return Some(candidate);
                    }
                }
            }
        }
        let first = adapter.command.first()?;
        if !Path::new(first).is_absolute() {
            for base in &bases {
                let candidate = base.join(first);
                let candidate = simplify_path(candidate.canonicalize().unwrap_or(candidate));
                if candidate.is_file() {
                    return Some(candidate);
                }
            }
        }
        None
    }

    pub fn adapter_entry_hash(&self) -> Option<String> {
        let entry = self.adapter_entry_path()?;
        let bytes = std::fs::read(entry).ok()?;
        Some(hex(Sha256::digest(bytes).as_slice()))
    }

    /// Aggregate hash of the files listed in `integrity.files`.
    ///
    /// `None` means "not declared or unreadable"; callers that require an
    /// integrity file treat unreadable as a mismatch. The Python sidecar
    /// truncates this digest to 16 hex chars, so the host does too — the stored
    /// trust record must remain comparable across the two implementations.
    pub fn integrity_hash(&self) -> Option<String> {
        let files = self.integrity_files.as_ref()?;
        let sums = self.root().join(files);
        let text = std::fs::read_to_string(&sums).ok()?;
        let mut digest = Sha256::new();
        let mut entries = 0u64;
        let mut missing = 0u64;
        for raw in text.lines() {
            let line = raw.trim();
            if line.is_empty() || line.starts_with('#') {
                continue;
            }
            let Some((expected, rest)) = line.split_once(char::is_whitespace) else {
                continue;
            };
            let relative = rest.trim().trim_start_matches('*').trim();
            if relative.is_empty() {
                continue;
            }
            entries += 1;
            let actual = match std::fs::read(self.root().join(relative)) {
                Ok(bytes) => hex(Sha256::digest(bytes).as_slice()),
                Err(_) => {
                    missing += 1;
                    "missing".to_string()
                }
            };
            digest.update(format!(
                "{}  {relative}  {actual}\n",
                expected.to_lowercase()
            ));
        }
        digest.update(format!("entries={entries} missing={missing}"));
        Some(hex(digest.finalize().as_slice())[..16].to_string())
    }

    /// SHA-256 of the manifest file itself (full hex).
    pub fn manifest_hash(&self) -> Option<String> {
        let bytes = std::fs::read(&self.path).ok()?;
        Some(hex(Sha256::digest(bytes).as_slice()))
    }

    /// Validate the declared protocol major against the host.
    pub fn require_protocol(&self) -> Result<(u32, u32), ManifestError> {
        if self.protocol.0 != 2 {
            return Err(ManifestError::new(
                "引擎清单协议主版本不受支持（需要 2.x）",
                Some(&self.path),
                Some("protocol"),
            ));
        }
        Ok(self.protocol)
    }

    pub fn describe(&self) -> Value {
        let available: BTreeMap<&str, bool> = self.available().into_iter().collect();
        json!({
            "schemaVersion": SCHEMA_VERSION,
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "kind": self.kind,
            "protocol": format!("{}.{}", self.protocol.0, self.protocol.1),
            "root": self.root().to_string_lossy(),
            "language": {
                "id": self.language.id,
                "extensions": self.language.extensions,
                "testPatterns": self.language.test_patterns,
                "dataPatterns": self.language.data_patterns,
            },
            "runtime": {
                "kind": self.runtime.kind,
                "tools": self.runtime.tools.iter().map(|tool| {
                    let mut item = serde_json::Map::new();
                    item.insert("name".into(), json!(tool.name));
                    item.insert("probe".into(), json!(tool.probe));
                    if let Some(version) = &tool.min_version {
                        item.insert("minVersion".into(), json!(version));
                    }
                    Value::Object(item)
                }).collect::<Vec<_>>(),
                "env": self.runtime.env,
            },
            "execution": {
                "mode": self.execution.mode,
                "cwd": self.execution.cwd,
                "argv": self.execution.argv,
                "targets": self.execution.targets.as_ref().map(|targets| json!({
                    "mode": targets.mode,
                    "argv": targets.argv,
                    "join": targets.join,
                    "default": targets.default,
                })),
                "filters": self
                    .execution
                    .filters
                    .iter()
                    .map(|filter| (filter.name.clone(), json!(filter.argv)))
                    .collect::<serde_json::Map<String, Value>>(),
                "env": { "argv": self.execution.env_argv },
                "results": self.execution.results.as_ref().map(|results| json!({
                    "format": results.format,
                    "dir": results.dir,
                    "clean": results.clean,
                    "artifacts": results.artifacts,
                    "retention": { "maxRuns": results.max_runs, "maxBytes": results.max_bytes },
                    "join": results.join,
                })),
            },
            "analysis": self.analysis.as_ref().map(|analysis| json!({
                "adapter": analysis.adapter.as_ref().map(|adapter| json!({
                    "command": adapter.command,
                    "cwd": adapter.cwd,
                    "env": adapter.env,
                })),
                "provides": analysis.provides,
                "schema": analysis.schema,
                "globalInputs": analysis.global_inputs,
                "extensions": analysis.extensions,
                "maxAnalyzeMs": analysis.max_analyze_ms,
            })),
            "authoring": {
                "roots": self.authoring.roots.iter().map(|root| json!({
                    "rootKind": root.root_kind,
                    "include": root.include,
                    "exclude": root.exclude,
                })).collect::<Vec<_>>(),
                "validate": {
                    "level": self.authoring.validate_level,
                    "timeoutSec": self.authoring.validate_timeout_sec,
                },
                "create": self.authoring.create.iter().map(|create| json!({
                    "id": create.id,
                    "name": create.name,
                    "template": create.template,
                    "target": create.target,
                    "rootKind": create.root_kind,
                    "fields": create.fields.iter().map(|field| {
                        let mut map = serde_json::Map::new();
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
                    }).collect::<Vec<_>>(),
                })).collect::<Vec<_>>(),
            },
            "watch": {
                "extensions": self.watch.extensions,
                "ignore": self.watch.ignore,
            },
            "integrity": { "files": self.integrity_files },
            "available": available,
            "capabilities": self.capabilities(),
        })
    }
}

fn hex(bytes: &[u8]) -> String {
    let mut text = String::with_capacity(bytes.len() * 2);
    for byte in bytes {
        text.push_str(&format!("{byte:02x}"));
    }
    text
}

// ---------------------------------------------------------------------------
// Loading and validation
// ---------------------------------------------------------------------------

/// Load a manifest from a file or an engine directory.
pub fn load_manifest(path: &Path) -> Result<EngineManifest, ManifestError> {
    let target = if path.is_dir() {
        path.join(MANIFEST_FILE)
    } else {
        path.to_path_buf()
    };
    let text = std::fs::read_to_string(&target).map_err(|error| {
        ManifestError::new(format!("无法读取引擎清单：{error}"), Some(&target), None)
    })?;
    parse_manifest_text(&text, &target)
}

/// Parse and validate a manifest from text; `path` is used for messages and hashing.
pub fn parse_manifest_text(text: &str, path: &Path) -> Result<EngineManifest, ManifestError> {
    let raw: RawManifest = serde_yaml::from_str(text).map_err(|error| {
        ManifestError::new(format!("引擎清单不符合 v2 结构：{error}"), Some(path), None)
    })?;
    validate_manifest(raw, path)
}

fn validate_manifest(raw: RawManifest, path: &Path) -> Result<EngineManifest, ManifestError> {
    let fail = |message: String, field: &str| ManifestError::new(message, Some(path), Some(field));

    if raw.schema_version != SCHEMA_VERSION {
        return Err(fail(
            format!("引擎清单 schemaVersion 必须为 {SCHEMA_VERSION}"),
            "schemaVersion",
        ));
    }
    if !is_valid_id(&raw.id) {
        return Err(fail("id 非法".to_string(), "id"));
    }
    let name = raw
        .name
        .map(|value| value.trim().to_string())
        .filter(|value| !value.is_empty())
        .unwrap_or_else(|| raw.id.clone());
    let version = raw
        .version
        .map(|value| value.trim().to_string())
        .filter(|value| !value.is_empty())
        .unwrap_or_else(|| "0.0.0".to_string());
    if !KINDS.contains(&raw.kind.as_str()) {
        return Err(fail(format!("kind 非法：{}", raw.kind), "kind"));
    }
    let protocol = parse_protocol(&raw.protocol)
        .ok_or_else(|| fail("protocol 必须是 major.minor 字符串".to_string(), "protocol"))?;
    if protocol.0 != 2 {
        return Err(fail("protocol 主版本必须为 2".to_string(), "protocol"));
    }

    // -- language ----------------------------------------------------------
    if !is_token(&raw.language.id) {
        return Err(fail(
            format!("language.id 格式非法：{:?}", raw.language.id),
            "language.id",
        ));
    }
    check_extensions(&raw.language.extensions, "language.extensions", path)?;

    // -- runtime -----------------------------------------------------------
    if !is_token(&raw.runtime.kind) {
        return Err(fail(
            format!("runtime.kind 格式非法：{:?}", raw.runtime.kind),
            "runtime.kind",
        ));
    }
    let mut tools = Vec::with_capacity(raw.runtime.tools.len());
    for (index, tool) in raw.runtime.tools.iter().enumerate() {
        let field = format!("runtime.tools[{index}]");
        if tool.name.trim().is_empty() {
            return Err(fail(format!("{field}.name 不能为空"), &field));
        }
        if tool.probe.is_empty() {
            return Err(fail(format!("{field}.probe 不能为空数组"), &field));
        }
        for (arg_index, argument) in tool.probe.iter().enumerate() {
            check_placeholders(
                argument,
                &["python"],
                &format!("{field}.probe[{arg_index}]"),
                path,
            )?;
        }
        tools.push(ToolProbe {
            name: tool.name.clone(),
            probe: tool.probe.clone(),
            min_version: tool.min_version.clone(),
        });
    }

    // -- analysis ----------------------------------------------------------
    let analysis = match raw.analysis {
        None => None,
        Some(analysis) => {
            let adapter = match analysis.adapter {
                None => None,
                Some(adapter) => {
                    if adapter.command.is_empty() {
                        return Err(fail(
                            "analysis.adapter.command 不能为空数组".to_string(),
                            "analysis.adapter.command",
                        ));
                    }
                    for (index, argument) in adapter.command.iter().enumerate() {
                        check_placeholders(
                            argument,
                            &["python"],
                            &format!("analysis.adapter.command[{index}]"),
                            path,
                        )?;
                    }
                    Some(AdapterSpec {
                        command: adapter.command,
                        cwd: relative_path(&adapter.cwd, "analysis.adapter.cwd", path)?,
                        env: adapter.env,
                    })
                }
            };
            for (index, provide) in analysis.provides.iter().enumerate() {
                if !PROVIDES.contains(&provide.as_str()) {
                    return Err(fail(
                        format!("analysis.provides 含有未知项：{provide}"),
                        &format!("analysis.provides[{index}]"),
                    ));
                }
            }
            if !analysis.provides.is_empty() && adapter.is_none() {
                return Err(fail(
                    "analysis.provides 非空时必须提供 analysis.adapter".to_string(),
                    "analysis.adapter",
                ));
            }
            if analysis.schema == 0 {
                return Err(fail(
                    "analysis.schema 必须是正整数".to_string(),
                    "analysis.schema",
                ));
            }
            if analysis.max_analyze_ms == 0 {
                return Err(fail(
                    "analysis.maxAnalyzeMs 必须是正整数".to_string(),
                    "analysis.maxAnalyzeMs",
                ));
            }
            check_extensions(&analysis.extensions, "analysis.extensions", path)?;
            Some(AnalysisSpec {
                adapter,
                provides: analysis.provides,
                schema: analysis.schema,
                global_inputs: analysis.global_inputs,
                extensions: analysis.extensions,
                max_analyze_ms: analysis.max_analyze_ms,
            })
        }
    };

    // -- execution ---------------------------------------------------------
    let execution = match raw.execution {
        None => ExecutionSpec {
            mode: "none".to_string(),
            cwd: ".".to_string(),
            argv: Vec::new(),
            targets: None,
            filters: Vec::new(),
            env_argv: Vec::new(),
            results: None,
        },
        Some(execution) => validate_execution(execution, path)?,
    };

    // -- authoring ---------------------------------------------------------
    let authoring = match raw.authoring {
        None => AuthoringSpec {
            roots: Vec::new(),
            validate_level: "none".to_string(),
            validate_timeout_sec: 10.0,
            create: Vec::new(),
        },
        Some(authoring) => {
            let mut roots = Vec::with_capacity(authoring.roots.len());
            for (index, root) in authoring.roots.iter().enumerate() {
                let field = format!("authoring.roots[{index}]");
                if !ROOT_KINDS.contains(&root.root_kind.as_str()) {
                    return Err(fail(
                        format!("{field}.rootKind 非法：{}", root.root_kind),
                        &format!("{field}.rootKind"),
                    ));
                }
                roots.push(AuthoringRoot {
                    root_kind: root.root_kind.clone(),
                    include: root.include.clone(),
                    exclude: root.exclude.clone(),
                });
            }
            let (level, timeout_sec) = match authoring.validate {
                None => ("none".to_string(), 10.0),
                Some(validate) => {
                    if !VALIDATE_LEVELS.contains(&validate.level.as_str()) {
                        return Err(fail(
                            format!("authoring.validate.level 非法：{}", validate.level),
                            "authoring.validate.level",
                        ));
                    }
                    if !(validate.timeout_sec > 0.0) || !validate.timeout_sec.is_finite() {
                        return Err(fail(
                            "authoring.validate.timeoutSec 必须是正数".to_string(),
                            "authoring.validate.timeoutSec",
                        ));
                    }
                    (validate.level, validate.timeout_sec)
                }
            };
            let mut create = Vec::with_capacity(authoring.create.len());
            for (index, entry) in authoring.create.iter().enumerate() {
                let field = format!("authoring.create[{index}]");
                if !is_valid_id(&entry.id) {
                    return Err(fail(format!("{field}.id 非法"), &format!("{field}.id")));
                }
                if !ROOT_KINDS.contains(&entry.root_kind.as_str()) {
                    return Err(fail(
                        format!("{field}.rootKind 非法：{}", entry.root_kind),
                        &format!("{field}.rootKind"),
                    ));
                }
                let template = relative_path(&entry.template, &format!("{field}.template"), path)?;
                let target = relative_path(&entry.target, &format!("{field}.target"), path)?;
                let mut fields = Vec::with_capacity(entry.fields.len());
                for (field_index, item) in entry.fields.iter().enumerate() {
                    if item.name.trim().is_empty() {
                        return Err(fail(
                            format!("{field}.fields[{field_index}].name 不能为空"),
                            &format!("{field}.fields[{field_index}].name"),
                        ));
                    }
                    fields.push(CreateField {
                        name: item.name.clone(),
                        type_name: item.type_name.clone(),
                        required: item.required,
                        default: item.default.as_ref().map(yaml_to_json),
                        label: item.label.clone(),
                        help: item.help.clone(),
                    });
                }
                create.push(CreateSpec {
                    id: entry.id.clone(),
                    name: entry.name.clone().unwrap_or_else(|| entry.id.clone()),
                    template,
                    target,
                    root_kind: entry.root_kind.clone(),
                    fields,
                });
            }
            AuthoringSpec {
                roots,
                validate_level: level,
                validate_timeout_sec: timeout_sec,
                create,
            }
        }
    };

    // -- watch / integrity -------------------------------------------------
    let watch = raw.watch.unwrap_or(RawWatch {
        extensions: Vec::new(),
        ignore: Vec::new(),
    });
    check_extensions(&watch.extensions, "watch.extensions", path)?;
    let integrity_files = match raw.integrity {
        None => None,
        Some(integrity) => match integrity.files {
            None => None,
            Some(files) => Some(relative_path(&files, "integrity.files", path)?),
        },
    };

    Ok(EngineManifest {
        path: path.to_path_buf(),
        id: raw.id,
        name,
        version,
        kind: raw.kind,
        protocol,
        language: LanguageSpec {
            id: raw.language.id,
            extensions: raw.language.extensions,
            test_patterns: raw.language.test_patterns,
            data_patterns: raw.language.data_patterns,
        },
        runtime: RuntimeSpec {
            kind: raw.runtime.kind,
            tools,
            env: raw.runtime.env,
        },
        analysis,
        execution,
        authoring,
        watch: WatchSpec {
            extensions: watch.extensions,
            ignore: watch.ignore,
        },
        integrity_files,
    })
}

fn validate_execution(
    execution: RawExecution,
    path: &Path,
) -> Result<ExecutionSpec, ManifestError> {
    let fail = |message: String, field: &str| ManifestError::new(message, Some(path), Some(field));

    if !EXECUTION_MODES.contains(&execution.mode.as_str()) {
        return Err(fail(
            format!("execution.mode 非法：{}", execution.mode),
            "execution.mode",
        ));
    }
    for (index, argument) in execution.argv.iter().enumerate() {
        check_placeholders(
            argument,
            &["resultsDir", "projectRoot", "python"],
            &format!("execution.argv[{index}]"),
            path,
        )?;
    }
    if execution.mode == "command" && execution.argv.is_empty() {
        return Err(fail(
            "execution.argv 不能为空数组".to_string(),
            "execution.argv",
        ));
    }
    if execution.mode == "none" {
        if execution.targets.is_some() {
            return Err(fail(
                "execution.mode 为 none 时不能声明 targets".to_string(),
                "execution.targets",
            ));
        }
        if execution.filters.is_some() {
            return Err(fail(
                "execution.mode 为 none 时不能声明 filters".to_string(),
                "execution.filters",
            ));
        }
        if execution.env.is_some() {
            return Err(fail(
                "execution.mode 为 none 时不能声明 env".to_string(),
                "execution.env",
            ));
        }
    }

    let targets = match execution.targets {
        None => None,
        Some(targets) => {
            if !TARGET_MODES.contains(&targets.mode.as_str()) {
                return Err(fail(
                    format!("execution.targets.mode 非法：{}", targets.mode),
                    "execution.targets.mode",
                ));
            }
            for (index, argument) in targets.argv.iter().enumerate() {
                check_placeholders(
                    argument,
                    &["target", "targets"],
                    &format!("execution.targets.argv[{index}]"),
                    path,
                )?;
            }
            if targets.argv.is_empty() {
                return Err(fail(
                    "execution.targets.argv 不能为空数组".to_string(),
                    "execution.targets.argv",
                ));
            }
            Some(TargetsSpec {
                mode: targets.mode,
                argv: targets.argv,
                join: targets.join,
                default: targets.default,
            })
        }
    };

    let mut filters = Vec::new();
    if let Some(mapping) = execution.filters {
        for (key, value) in mapping {
            let Some(name) = key.as_str() else {
                return Err(fail(
                    "execution.filters 的名称必须是字符串".to_string(),
                    "execution.filters",
                ));
            };
            if name.is_empty() {
                return Err(fail(
                    "execution.filters 的名称不能为空".to_string(),
                    "execution.filters",
                ));
            }
            let Yaml::Sequence(items) = value else {
                return Err(fail(
                    format!("execution.filters.{name} 必须是字符串数组"),
                    &format!("execution.filters.{name}"),
                ));
            };
            let mut argv = Vec::with_capacity(items.len());
            for (index, item) in items.iter().enumerate() {
                let Some(argument) = item.as_str() else {
                    return Err(fail(
                        format!("execution.filters.{name}[{index}] 必须是字符串"),
                        &format!("execution.filters.{name}[{index}]"),
                    ));
                };
                check_placeholders(
                    argument,
                    &["value"],
                    &format!("execution.filters.{name}[{index}]"),
                    path,
                )?;
                argv.push(argument.to_string());
            }
            filters.push(FilterSpec {
                name: name.to_string(),
                argv,
            });
        }
    }

    let env_argv = match execution.env {
        None => Vec::new(),
        Some(env) => {
            for (index, argument) in env.argv.iter().enumerate() {
                check_placeholders(
                    argument,
                    &["value"],
                    &format!("execution.env.argv[{index}]"),
                    path,
                )?;
            }
            env.argv
        }
    };

    let results = match execution.results {
        None => None,
        Some(results) => {
            if !RESULT_FORMATS.contains(&results.format.as_str()) {
                return Err(fail(
                    format!("execution.results.format 非法：{}", results.format),
                    "execution.results.format",
                ));
            }
            if !CLEAN_MODES.contains(&results.clean.as_str()) {
                return Err(fail(
                    format!("execution.results.clean 非法：{}", results.clean),
                    "execution.results.clean",
                ));
            }
            if !ARTIFACT_MODES.contains(&results.artifacts.as_str()) {
                return Err(fail(
                    format!("execution.results.artifacts 非法：{}", results.artifacts),
                    "execution.results.artifacts",
                ));
            }
            let (max_runs, max_bytes) = match results.retention {
                None => (50, 2 * 1024 * 1024 * 1024),
                Some(retention) => {
                    if retention.max_runs == 0 || retention.max_bytes == 0 {
                        return Err(fail(
                            "execution.results.retention 必须是正整数".to_string(),
                            "execution.results.retention",
                        ));
                    }
                    (retention.max_runs, retention.max_bytes)
                }
            };
            let join = match results.join {
                None => DEFAULT_JOIN.iter().map(|item| item.to_string()).collect(),
                Some(join) => {
                    if join.is_empty() {
                        return Err(fail(
                            "execution.results.join 必须是非空数组".to_string(),
                            "execution.results.join",
                        ));
                    }
                    for item in &join {
                        if !DEFAULT_JOIN.contains(&item.as_str()) {
                            return Err(fail(
                                format!("execution.results.join 含有未知项：{item}"),
                                "execution.results.join",
                            ));
                        }
                    }
                    join
                }
            };
            Some(ResultsSpec {
                format: results.format,
                dir: relative_path(&results.dir, "execution.results.dir", path)?,
                clean: results.clean,
                artifacts: results.artifacts,
                max_runs,
                max_bytes,
                join,
            })
        }
    };

    Ok(ExecutionSpec {
        mode: execution.mode,
        cwd: relative_path(&execution.cwd, "execution.cwd", path)?,
        argv: execution.argv,
        targets,
        filters,
        env_argv,
        results,
    })
}

fn check_extensions(extensions: &[String], field: &str, path: &Path) -> Result<(), ManifestError> {
    let mut seen = std::collections::HashSet::new();
    for (index, extension) in extensions.iter().enumerate() {
        let valid = extension.len() >= 2
            && extension.len() <= 16
            && extension.starts_with('.')
            && extension[1..].chars().all(|character| {
                character.is_ascii_alphanumeric() || matches!(character, '_' | '+' | '.' | '-')
            });
        if !valid {
            return Err(ManifestError::new(
                format!("{field}[{index}] 格式非法：{extension:?}"),
                Some(path),
                Some(&format!("{field}[{index}]")),
            ));
        }
        if !seen.insert(extension.clone()) {
            return Err(ManifestError::new(
                format!("{field} 存在重复项"),
                Some(path),
                Some(field),
            ));
        }
    }
    Ok(())
}

/// Validate a project/engine-relative POSIX path.
fn relative_path(value: &str, field: &str, path: &Path) -> Result<String, ManifestError> {
    let text = value.trim();
    if text.is_empty() {
        return Err(ManifestError::new(
            format!("{field} 不能为空"),
            Some(path),
            Some(field),
        ));
    }
    if text.contains('\\') {
        return Err(ManifestError::new(
            format!("{field} 必须使用 POSIX 分隔符 /"),
            Some(path),
            Some(field),
        ));
    }
    if text.starts_with('/') || is_drive(text) {
        return Err(ManifestError::new(
            format!("{field} 必须是相对路径"),
            Some(path),
            Some(field),
        ));
    }
    let parts: Vec<&str> = text
        .split('/')
        .filter(|part| !part.is_empty() && *part != ".")
        .collect();
    if parts.iter().any(|part| *part == "..") {
        return Err(ManifestError::new(
            format!("{field} 不能包含 .."),
            Some(path),
            Some(field),
        ));
    }
    let joined = parts.join("/");
    Ok(if joined.is_empty() {
        ".".to_string()
    } else {
        joined
    })
}

/// Placeholders are scoped: a token outside its field's scope is a manifest bug.
fn check_placeholders(
    text: &str,
    allowed: &[&str],
    field: &str,
    path: &Path,
) -> Result<(), ManifestError> {
    let bytes = text.as_bytes();
    let mut index = 0;
    while index < bytes.len() {
        match bytes[index] {
            b'{' => {
                let Some(end) = text[index + 1..].find('}') else {
                    return Err(ManifestError::new(
                        format!("{field} 含有不成对的占位符花括号"),
                        Some(path),
                        Some(field),
                    ));
                };
                let token = &text[index + 1..index + 1 + end];
                if !allowed.contains(&token) {
                    return Err(ManifestError::new(
                        format!(
                            "{field} 使用了越界占位符 {{{token}}}；允许：{}",
                            allowed.join(", ")
                        ),
                        Some(path),
                        Some(field),
                    ));
                }
                index += end + 2;
            }
            b'}' => {
                return Err(ManifestError::new(
                    format!("{field} 含有不成对的占位符花括号"),
                    Some(path),
                    Some(field),
                ));
            }
            _ => index += 1,
        }
    }
    Ok(())
}

fn parse_protocol(text: &str) -> Option<(u32, u32)> {
    let mut parts = text.split('.');
    let major = parts.next()?.parse().ok()?;
    let minor = parts.next()?.parse().ok()?;
    if parts.next().is_some() {
        return None;
    }
    Some((major, minor))
}

/// `^[a-z0-9][a-z0-9._-]{1,63}$`
fn is_valid_id(text: &str) -> bool {
    let mut chars = text.chars();
    let Some(first) = chars.next() else {
        return false;
    };
    if !(first.is_ascii_lowercase() || first.is_ascii_digit()) {
        return false;
    }
    let rest: String = chars.collect();
    if rest.is_empty() || rest.len() > 63 {
        return false;
    }
    rest.chars().all(|character| {
        character.is_ascii_lowercase()
            || character.is_ascii_digit()
            || matches!(character, '.' | '_' | '-')
    })
}

/// `^[a-z][a-z0-9-]{0,31}$`
fn is_token(text: &str) -> bool {
    let mut chars = text.chars();
    let Some(first) = chars.next() else {
        return false;
    };
    if !first.is_ascii_lowercase() {
        return false;
    }
    chars.all(|character| {
        character.is_ascii_lowercase() || character.is_ascii_digit() || character == '-'
    })
}

fn is_drive(text: &str) -> bool {
    let bytes = text.as_bytes();
    bytes.len() >= 2 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':'
}

fn yaml_to_json(value: &Yaml) -> Value {
    match value {
        Yaml::Null => Value::Null,
        Yaml::Bool(value) => json!(value),
        Yaml::Number(number) => number
            .as_i64()
            .map(|value| json!(value))
            .or_else(|| number.as_u64().map(|value| json!(value)))
            .or_else(|| number.as_f64().map(|value| json!(value)))
            .unwrap_or(Value::Null),
        Yaml::String(value) => json!(value),
        Yaml::Sequence(items) => Value::Array(items.iter().map(yaml_to_json).collect()),
        Yaml::Mapping(mapping) => {
            let mut object = serde_json::Map::new();
            for (key, item) in mapping {
                let key = match key {
                    Yaml::String(key) => key.clone(),
                    other => format!("{other:?}"),
                };
                object.insert(key, yaml_to_json(item));
            }
            Value::Object(object)
        }
        Yaml::Tagged(tagged) => yaml_to_json(&tagged.value),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn repository_manifest() -> Option<PathBuf> {
        let path = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("..")
            .join("..")
            .join("engine")
            .join(MANIFEST_FILE);
        path.is_file().then_some(path)
    }

    fn minimal_manifest(extra: &str) -> String {
        format!(
            "schemaVersion: 2\nid: \"demo\"\nkind: \"installed\"\nprotocol: \"2.1\"\n\
             language: {{ id: \"python\" }}\nruntime: {{ kind: \"python\" }}\n{extra}"
        )
    }

    #[test]
    fn parses_the_repository_manifest() {
        let Some(path) = repository_manifest() else {
            eprintln!("skip: builtin manifest missing");
            return;
        };
        let manifest = load_manifest(&path).expect("parse builtin manifest");
        assert_eq!(manifest.id, "builtin-pytest");
        assert_eq!(manifest.kind, "builtin");
        assert_eq!(manifest.protocol, (2, 1));
        assert!(manifest.has_analyzer());
        assert_eq!(manifest.authoring_kinds(), vec!["testCase", "testData"]);
        assert_eq!(manifest.execution.mode, "command");
        assert!(manifest.execution.results.is_some());
        assert_eq!(
            manifest
                .execution
                .results
                .as_ref()
                .map(|r| r.format.as_str()),
            Some("junit")
        );
        assert!(manifest.has("run"));
        assert!(manifest.has("edit"));
        assert!(manifest.has("cases"));
        assert!(manifest.has("data"));
        assert!(manifest.has("create"));
        assert_eq!(manifest.profile(true), "full");
        assert_eq!(manifest.profile(false), "readonly");
        assert!(manifest.manifest_hash().is_some());
        assert!(manifest.adapter_entry_path().is_some());
        assert!(manifest.adapter_entry_hash().is_some());

        let adapter = manifest
            .analysis
            .as_ref()
            .and_then(|analysis| analysis.adapter.as_ref())
            .expect("adapter declared");
        assert_eq!(adapter.command[0], "{python}");
        let launch = manifest
            .adapter_launch("C:/Python/python.exe")
            .expect("launch");
        assert_eq!(launch.program, "C:/Python/python.exe");
        assert_eq!(launch.args, vec!["-m", "scripts.adapter_v2"]);
        let expected_cwd = crate::paths::simplify_path(
            manifest
                .root()
                .canonicalize()
                .unwrap_or_else(|_| manifest.root().to_path_buf()),
        );
        assert_eq!(launch.cwd.as_deref(), Some(expected_cwd.as_path()));
    }

    #[test]
    fn describe_contains_capabilities_and_adapter() {
        let Some(path) = repository_manifest() else {
            eprintln!("skip: builtin manifest missing");
            return;
        };
        let manifest = load_manifest(&path).expect("parse");
        let value = manifest.describe();
        assert_eq!(value["id"], "builtin-pytest");
        assert_eq!(value["protocol"], "2.1");
        assert_eq!(value["execution"]["mode"], "command");
        assert_eq!(value["analysis"]["adapter"]["command"][0], "{python}");
        assert!(value["capabilities"]
            .as_array()
            .expect("capabilities")
            .iter()
            .any(|item| item == "run"));
    }

    #[test]
    fn rejects_unknown_fields() {
        let error = parse_manifest_text(
            &minimal_manifest("surprise: 1\n"),
            Path::new("autotest.engine.yaml"),
        )
        .expect_err("unknown field");
        assert_eq!(error.code, "E_ENGINE_SCHEMA");
    }

    #[test]
    fn rejects_bad_protocol_and_kind() {
        let mut text = minimal_manifest("").replace("\"2.1\"", "\"3.0\"");
        assert!(parse_manifest_text(&text, Path::new("m.yaml")).is_err());
        text = minimal_manifest("").replace("installed", "mystery");
        assert!(parse_manifest_text(&text, Path::new("m.yaml")).is_err());
    }

    #[test]
    fn provides_requires_an_adapter() {
        let error = parse_manifest_text(
            &minimal_manifest("analysis: { provides: [\"cases\"] }\n"),
            Path::new("m.yaml"),
        )
        .expect_err("provides without adapter");
        assert!(error.message.contains("analysis.adapter"), "{error}");
    }

    #[test]
    fn placeholders_are_scoped() {
        let error = parse_manifest_text(
            &minimal_manifest("analysis:\n  adapter:\n    command: [\"{python}\", \"{target}\"]\n"),
            Path::new("m.yaml"),
        )
        .expect_err("out-of-scope placeholder");
        assert!(error.message.contains("越界占位符"), "{error}");

        let error = parse_manifest_text(
            &minimal_manifest("execution: { mode: command, argv: [\"{python}\", \"{target}\"] }\n"),
            Path::new("m.yaml"),
        )
        .expect_err("target in base argv");
        assert!(error.message.contains("越界占位符"), "{error}");
    }

    #[test]
    fn accepts_a_minimal_manifest_and_derives_capabilities() {
        let manifest =
            parse_manifest_text(&minimal_manifest(""), Path::new("m.yaml")).expect("parse");
        assert_eq!(manifest.name, "demo");
        assert_eq!(manifest.version, "0.0.0");
        assert!(!manifest.has("run"));
        assert!(!manifest.has("edit"));
        assert_eq!(manifest.profile(true), "readonly");
        assert!(manifest.adapter_launch("python").is_none());
    }

    #[test]
    fn parses_flow_style_like_the_generator_writes() {
        let text = minimal_manifest(
            "authoring:\n  roots:\n    - { rootKind: \"testCase\", include: [\"**/*.py\"] }\n  validate: { level: \"syntax\", timeoutSec: 10 }\n",
        );
        let manifest = parse_manifest_text(&text, Path::new("m.yaml")).expect("parse");
        assert_eq!(manifest.authoring_kinds(), vec!["testCase"]);
        assert_eq!(manifest.authoring.validate_level, "syntax");
        assert!(manifest.has("edit"));
        assert_eq!(manifest.profile(true), "authoring");
    }

    #[test]
    fn rejects_unbalanced_braces() {
        let error = parse_manifest_text(
            &minimal_manifest("analysis:\n  adapter:\n    command: [\"{python\", \"-m\"]\n"),
            Path::new("m.yaml"),
        )
        .expect_err("unbalanced");
        assert!(error.message.contains("花括号"), "{error}");
    }
}
