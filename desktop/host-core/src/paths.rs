//! Path policy: the single read/write boundary of the host.
//!
//! Every project declares several roots (`tests`, `test_data`, maybe `pages`),
//! each with a kind; the engine package is an extra **read-only** root. This
//! module is the only place that turns `(root id, relative path)` into an
//! absolute path, so every service inherits the same containment rules:
//!
//! * no absolute paths, drive letters, `..` or NUL;
//! * the resolved real path must stay inside the root (symlinks included);
//! * writes only land in a project root declared by `authoring`;
//! * the engine package, `.git`, `.venv`, `node_modules`, `output` and cache
//!   directories are never writable.
//!
//! It mirrors the sidecar's `path_policy.py`; the Rust host and the Python host
//! must accept and reject exactly the same paths.

use std::collections::HashMap;
use std::ffi::OsString;
use std::path::{Path, PathBuf};

use serde_json::{json, Value};

use super::error::HostError;

/// Reserved root id for the engine package.
pub const ENGINE_ROOT_ID: &str = "engine";
/// Longest accepted project-relative path.
pub const MAX_PATH_LENGTH: usize = 1024;
/// Never writable, even inside an authoring root.
pub const DENY_WRITE_PREFIXES: [&str; 8] = [
    ".git/",
    ".venv/",
    "node_modules/",
    "output/",
    "__pycache__/",
    ".pytest_cache/",
    ".autotest/",
    ".mypy_cache/",
];

/// A rejected path: outside its root, malformed, or not writable.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PathError {
    pub code: &'static str,
    pub message: String,
    pub detail: Option<String>,
}

impl PathError {
    fn new(code: &'static str, message: impl Into<String>, detail: Option<String>) -> Self {
        Self {
            code,
            message: message.into(),
            detail,
        }
    }

    pub fn invalid(message: impl Into<String>, detail: Option<String>) -> Self {
        Self::new("E_INVALID_PATH", message, detail)
    }

    pub fn outside(message: impl Into<String>, detail: Option<String>) -> Self {
        Self::new("E_OUTSIDE_ROOT", message, detail)
    }

    pub fn readonly(message: impl Into<String>) -> Self {
        Self::new("E_READONLY", message, None)
    }

    pub fn not_authorable(message: impl Into<String>) -> Self {
        Self::new("E_NOT_AUTHORABLE", message, None)
    }

    /// `{code, message, data:{stage, detail}}`; the code keeps its `E_*` token.
    pub fn to_host_error(&self) -> HostError {
        let mut error = HostError::new(self.code, self.message.clone());
        let mut data = serde_json::Map::new();
        data.insert("stage".into(), Value::String("resolve".into()));
        if let Some(detail) = &self.detail {
            data.insert("detail".into(), Value::String(detail.clone()));
        }
        error.data = Some(Value::Object(data));
        error
    }
}

impl std::fmt::Display for PathError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(formatter, "{}: {}", self.code, self.message)
    }
}

impl std::error::Error for PathError {}

/// Where a root comes from: the project (writable when authorable) or the
/// read-only engine package.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RootOrigin {
    Project,
    Engine,
}

/// One declared root.
#[derive(Debug, Clone)]
pub struct RootRule {
    pub id: String,
    pub kind: String,
    pub path: PathBuf,
    /// Project-relative prefix (`""` when the root is the project itself).
    pub relative: String,
    pub origin: RootOrigin,
    pub writable: bool,
}

impl RootRule {
    pub fn describe(&self) -> Value {
        json!({
            "id": self.id,
            "kind": self.kind,
            "path": self.path.to_string_lossy(),
            "relative": self.relative,
            "origin": match self.origin { RootOrigin::Project => "project", RootOrigin::Engine => "engine" },
            "writable": self.writable,
        })
    }
}

/// A resolved `(root, relative)` pair.
#[derive(Debug, Clone)]
pub struct ResolvedPath {
    pub root_id: String,
    pub path: PathBuf,
    pub relative: String,
    pub kind: String,
    pub origin: RootOrigin,
}

/// A project root as declared by the project file.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProjectRoot {
    pub id: String,
    pub kind: String,
    pub path: String,
}

/// The read/write boundary for one open project.
#[derive(Debug)]
pub struct PathPolicy {
    project_root: PathBuf,
    rules: Vec<RootRule>,
    by_id: HashMap<String, usize>,
    /// Project root indexes, longest `relative` first.
    prefixes: Vec<usize>,
}

impl PathPolicy {
    /// Build a policy from the project's declared roots plus the engine package.
    pub fn build(
        project_root: &Path,
        engine_root: Option<&Path>,
        project_roots: &[ProjectRoot],
        authoring_kinds: &[&str],
    ) -> Result<Self, PathError> {
        let project_root = canonicalize_lenient(project_root)
            .map_err(|error| PathError::invalid("项目根无法解析", Some(error.to_string())))?;

        let mut rules = Vec::with_capacity(project_roots.len() + 1);
        for root in project_roots {
            if root.id == ENGINE_ROOT_ID {
                return Err(PathError::new(
                    "E_ENGINE_PATH",
                    format!("项目根 id 不能是保留名 {ENGINE_ROOT_ID:?}"),
                    None,
                ));
            }
            let target = canonicalize_lenient(&project_root.join(&root.path)).map_err(|error| {
                PathError::invalid(
                    format!("根路径无法解析：{}", root.path),
                    Some(error.to_string()),
                )
            })?;
            rules.push(RootRule {
                id: root.id.clone(),
                kind: root.kind.clone(),
                path: target,
                relative: if root.path == "." {
                    String::new()
                } else {
                    root.path.clone()
                },
                origin: RootOrigin::Project,
                writable: authoring_kinds.iter().any(|kind| *kind == root.kind),
            });
        }

        if let Some(engine_root) = engine_root {
            if rules.iter().any(|rule| rule.id == ENGINE_ROOT_ID) {
                return Err(PathError::new(
                    "E_ENGINE_PATH",
                    format!("项目根 id 不能是保留名 {ENGINE_ROOT_ID:?}"),
                    None,
                ));
            }
            let path = canonicalize_lenient(engine_root)
                .map_err(|error| PathError::invalid("引擎根无法解析", Some(error.to_string())))?;
            rules.push(RootRule {
                id: ENGINE_ROOT_ID.to_string(),
                kind: "code".to_string(),
                path,
                relative: String::new(),
                origin: RootOrigin::Engine,
                writable: false,
            });
        }

        Ok(Self::new(project_root, rules))
    }

    fn new(project_root: PathBuf, rules: Vec<RootRule>) -> Self {
        let mut by_id = HashMap::with_capacity(rules.len());
        for (index, rule) in rules.iter().enumerate() {
            by_id.insert(rule.id.clone(), index);
        }
        let mut prefixes: Vec<usize> = rules
            .iter()
            .enumerate()
            .filter(|(_index, rule)| rule.origin == RootOrigin::Project)
            .map(|(index, _rule)| index)
            .collect();
        prefixes.sort_by_key(|index| std::cmp::Reverse(rules[*index].relative.len()));
        Self {
            project_root,
            rules,
            by_id,
            prefixes,
        }
    }

    pub fn project_root(&self) -> &Path {
        &self.project_root
    }

    pub fn rules(&self) -> &[RootRule] {
        &self.rules
    }

    pub fn project_rules(&self) -> impl Iterator<Item = &RootRule> {
        self.rules
            .iter()
            .filter(|rule| rule.origin == RootOrigin::Project)
    }

    pub fn engine_rule(&self) -> Option<&RootRule> {
        self.by_id
            .get(ENGINE_ROOT_ID)
            .map(|index| &self.rules[*index])
    }

    pub fn get(&self, root_id: &str) -> Result<&RootRule, PathError> {
        match self.by_id.get(root_id) {
            Some(index) => Ok(&self.rules[*index]),
            None => {
                let mut known: Vec<&str> = self.by_id.keys().map(String::as_str).collect();
                known.sort_unstable();
                let known = if known.is_empty() {
                    "（无）".to_string()
                } else {
                    known.join(", ")
                };
                Err(PathError::invalid(
                    format!("未知的根：{root_id}（可用：{known}）"),
                    None,
                ))
            }
        }
    }

    pub fn root_kind(&self, root_id: &str) -> Option<&str> {
        self.by_id
            .get(root_id)
            .map(|index| self.rules[*index].kind.as_str())
    }

    pub fn writable(&self, root_id: &str) -> bool {
        match self.by_id.get(root_id) {
            Some(index) => {
                let rule = &self.rules[*index];
                rule.writable && rule.origin == RootOrigin::Project
            }
            None => false,
        }
    }

    /// Resolve a read path.
    ///
    /// With `root_id` the path is root-relative. Without it the path is
    /// project-relative: the longest matching project root wins, and only when
    /// none matches is the engine package tried. An ambiguous match is an error
    /// rather than a silent pick.
    pub fn resolve(&self, root_id: Option<&str>, path: &str) -> Result<ResolvedPath, PathError> {
        let relative = normalize(path)?;
        if let Some(root_id) = root_id.filter(|id| !id.is_empty()) {
            let index = self.index_of(root_id)?;
            return self.resolve_one(index, &relative);
        }

        let mut best_length: Option<usize> = None;
        let mut best: Vec<usize> = Vec::new();
        for &index in &self.prefixes {
            let rule = &self.rules[index];
            if strip_prefix(&relative, &rule.relative).is_some() {
                let length = rule.relative.len();
                match best_length {
                    Some(current) if length < current => {}
                    Some(current) if length == current => best.push(index),
                    _ => {
                        best_length = Some(length);
                        best.clear();
                        best.push(index);
                    }
                }
            }
        }

        if let Some(_length) = best_length {
            if best.len() > 1 {
                let mut ids: Vec<&str> = best
                    .iter()
                    .map(|index| self.rules[*index].id.as_str())
                    .collect();
                ids.sort_unstable();
                return Err(PathError::invalid(
                    format!(
                        "路径 {path:?} 同时命中多个根（{}），请显式传入 rootId",
                        ids.join(", ")
                    ),
                    None,
                ));
            }
            let index = best[0];
            let stripped = strip_prefix(&relative, &self.rules[index].relative).unwrap_or_default();
            return self.resolve_one(index, &stripped);
        }

        if let Some(index) = self.by_id.get(ENGINE_ROOT_ID).copied() {
            return self.resolve_one(index, &relative);
        }

        let mut known: Vec<&str> = self.by_id.keys().map(String::as_str).collect();
        known.sort_unstable();
        let known = if known.is_empty() {
            "（无）".to_string()
        } else {
            known.join(", ")
        };
        Err(PathError::outside(
            format!("路径不在任何已声明的根内：{path:?}（可用根：{known}）"),
            None,
        ))
    }

    /// Resolve a write path; rejects non-authorable and engine paths.
    pub fn resolve_write(
        &self,
        root_id: Option<&str>,
        path: &str,
    ) -> Result<ResolvedPath, PathError> {
        let resolved = self.resolve(root_id, path)?;
        let index = self.index_of(&resolved.root_id)?;
        let rule = &self.rules[index];

        if rule.origin != RootOrigin::Project {
            return Err(PathError::readonly(format!(
                "引擎包只读，不能写入：{path:?}"
            )));
        }
        if !rule.writable {
            return Err(PathError::not_authorable(format!(
                "该根不允许写入：{}（kind={}）",
                rule.id, rule.kind
            )));
        }

        let lowered = canonical_relative(&resolved.relative);
        for prefix in DENY_WRITE_PREFIXES {
            let bare = prefix.trim_end_matches('/');
            if lowered == bare || lowered.starts_with(prefix) {
                return Err(PathError::readonly(format!(
                    "该路径禁止写入：{}",
                    resolved.relative
                )));
            }
        }

        // The engine package may live inside the project (vendor/engine, a CI
        // copy). A project root such as "." covers it, but the engine stays
        // read-only — unless the engine repository *is* the project.
        if let Some(engine) = self.engine_rule() {
            if engine.path != self.project_root && resolved.path.starts_with(&engine.path) {
                return Err(PathError::readonly(format!(
                    "引擎包只读，不能写入：{path:?}"
                )));
            }
        }
        Ok(resolved)
    }

    /// True when `path` (absolute) is inside a declared root.
    pub fn contains(&self, path: &Path) -> bool {
        let Ok(candidate) = canonicalize_lenient(path) else {
            return false;
        };
        self.rules
            .iter()
            .any(|rule| candidate.starts_with(&rule.path))
    }

    pub fn project_relative(&self, root_id: &str, relative: &str) -> String {
        match self.by_id.get(root_id) {
            Some(index) => {
                let rule = &self.rules[*index];
                if rule.origin == RootOrigin::Engine || rule.relative.is_empty() {
                    relative.to_string()
                } else {
                    format!("{}/{relative}", rule.relative)
                }
            }
            None => relative.to_string(),
        }
    }

    pub fn describe(&self) -> Value {
        json!({
            "projectRoot": self.project_root.to_string_lossy(),
            "roots": self.rules.iter().map(RootRule::describe).collect::<Vec<_>>(),
        })
    }

    fn index_of(&self, root_id: &str) -> Result<usize, PathError> {
        self.by_id.get(root_id).copied().ok_or_else(|| {
            let mut known: Vec<&str> = self.by_id.keys().map(String::as_str).collect();
            known.sort_unstable();
            let known = if known.is_empty() {
                "（无）".to_string()
            } else {
                known.join(", ")
            };
            PathError::invalid(format!("未知的根：{root_id}（可用：{known}）"), None)
        })
    }

    fn resolve_one(&self, index: usize, relative: &str) -> Result<ResolvedPath, PathError> {
        let rule = &self.rules[index];
        if relative.is_empty() || relative == "." {
            return Ok(ResolvedPath {
                root_id: rule.id.clone(),
                path: rule.path.clone(),
                relative: ".".to_string(),
                kind: rule.kind.clone(),
                origin: rule.origin,
            });
        }

        let parts: Vec<&str> = relative
            .split('/')
            .filter(|part| !part.is_empty() && *part != ".")
            .collect();
        if parts.is_empty() {
            return Err(PathError::invalid("路径不能为空", None));
        }

        let mut joined = rule.path.clone();
        for part in &parts {
            joined.push(part);
        }
        let candidate = canonicalize_lenient(&joined).map_err(|error| {
            PathError::outside(
                format!("路径越出根目录：{relative}"),
                Some(error.to_string()),
            )
        })?;
        if !candidate.starts_with(&rule.path) {
            return Err(PathError::outside(
                format!("路径越出根目录：{relative}"),
                None,
            ));
        }
        let normalized = candidate
            .strip_prefix(&rule.path)
            .map_err(|error| PathError::outside("路径越出根目录", Some(error.to_string())))?;
        let relative_path = to_posix(normalized);

        Ok(ResolvedPath {
            root_id: rule.id.clone(),
            path: candidate,
            relative: relative_path,
            kind: rule.kind.clone(),
            origin: rule.origin,
        })
    }
}

/// Normalize a project-relative path and reject every escape.
fn normalize(path: &str) -> Result<String, PathError> {
    let raw = path.replace('\\', "/");
    let raw = raw.trim();
    if raw.is_empty() {
        return Err(PathError::invalid("路径不能为空", None));
    }
    if raw.chars().count() > MAX_PATH_LENGTH {
        return Err(PathError::invalid(
            format!("路径超过 {MAX_PATH_LENGTH} 个字符"),
            None,
        ));
    }
    if raw.contains('\0') {
        return Err(PathError::invalid("路径包含非法字符", None));
    }
    if raw.starts_with('/') || is_drive(raw) {
        return Err(PathError::outside(
            format!("只接受相对路径：{path:?}"),
            None,
        ));
    }

    let parts: Vec<&str> = raw.split('/').collect();
    if parts.iter().any(|part| *part == "..") {
        return Err(PathError::outside(
            format!("路径不能越出根目录：{path:?}"),
            None,
        ));
    }
    for part in &parts {
        if *part != "" && *part != "." {
            check_component(part, path)?;
        }
    }

    Ok(parts
        .iter()
        .filter(|part| !part.is_empty() && **part != ".")
        .copied()
        .collect::<Vec<_>>()
        .join("/"))
}

fn is_drive(raw: &str) -> bool {
    let bytes = raw.as_bytes();
    bytes.len() >= 2 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':'
}

/// Reject names Windows normalizes behind our back.
///
/// `.git./config` resolves to `.git/config` and `x.py:stream` writes an
/// alternate data stream; both used to slip past the write boundary.
fn check_component(part: &str, original: &str) -> Result<(), PathError> {
    if part.contains(':') {
        return Err(PathError::invalid(
            format!("路径组件不能包含 ':'：{original:?}"),
            None,
        ));
    }
    if part.ends_with('.') || part.ends_with(' ') {
        return Err(PathError::invalid(
            format!("路径组件不能以点或空格结尾：{original:?}"),
            None,
        ));
    }
    let stem = part.split('.').next().unwrap_or(part).trim().to_lowercase();
    if is_device_name(&stem) {
        return Err(PathError::invalid(
            format!("路径不能使用 Windows 设备名：{original:?}"),
            None,
        ));
    }
    Ok(())
}

fn is_device_name(stem: &str) -> bool {
    matches!(
        stem,
        "con"
            | "prn"
            | "aux"
            | "nul"
            | "com1"
            | "com2"
            | "com3"
            | "com4"
            | "com5"
            | "com6"
            | "com7"
            | "com8"
            | "com9"
            | "lpt1"
            | "lpt2"
            | "lpt3"
            | "lpt4"
            | "lpt5"
            | "lpt6"
            | "lpt7"
            | "lpt8"
            | "lpt9"
    )
}

/// Return the path below `prefix`, or `None` when it is not inside.
fn strip_prefix(relative: &str, prefix: &str) -> Option<String> {
    if prefix.is_empty() {
        return Some(relative.to_string());
    }
    if relative == prefix {
        return Some(String::new());
    }
    let with_slash = format!("{prefix}/");
    relative
        .strip_prefix(&with_slash)
        .map(|rest| rest.to_string())
}

/// Lower-cased path with trailing dots/spaces stripped per component.
fn canonical_relative(relative: &str) -> String {
    relative
        .split('/')
        .map(|part| part.trim_end_matches(['.', ' ']).to_lowercase())
        .collect::<Vec<_>>()
        .join("/")
}

/// Resolve symlinks and `..` without requiring the leaf to exist.
///
/// `std::fs::canonicalize` fails on a missing file, but `fs.stat` must report
/// `exists:false`; we canonicalize the longest existing ancestor and append the
/// rest. The result is still safe to compare with `starts_with`.
pub(crate) fn canonicalize_lenient(path: &Path) -> std::io::Result<PathBuf> {
    let mut probe = path.to_path_buf();
    let mut suffix: Vec<OsString> = Vec::new();
    loop {
        if let Ok(canonical) = std::fs::canonicalize(&probe) {
            let mut result = simplify_path(canonical);
            for part in suffix.iter().rev() {
                result.push(part);
            }
            return Ok(result);
        }
        let Some(name) = probe.file_name().map(|name| name.to_os_string()) else {
            return Err(std::io::Error::new(
                std::io::ErrorKind::NotFound,
                "路径无法解析",
            ));
        };
        suffix.push(name);
        if !probe.pop() {
            return Err(std::io::Error::new(
                std::io::ErrorKind::NotFound,
                "路径无法解析",
            ));
        }
    }
}

/// Windows canonicalization returns `\\?\C:\...`; the rest of the app (and
/// `ShellExecuteW`) expects the familiar form.
#[cfg(windows)]
pub(crate) fn simplify_path(path: PathBuf) -> PathBuf {
    let text = path.to_string_lossy();
    if let Some(rest) = text.strip_prefix(r"\\?\UNC\") {
        return PathBuf::from(format!(r"\\{rest}"));
    }
    if let Some(rest) = text.strip_prefix(r"\\?\") {
        return PathBuf::from(rest);
    }
    path
}

#[cfg(not(windows))]
pub(crate) fn simplify_path(path: PathBuf) -> PathBuf {
    path
}

fn to_posix(path: &Path) -> String {
    path.components()
        .map(|component| component.as_os_str().to_string_lossy())
        .collect::<Vec<_>>()
        .join("/")
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicU64, Ordering};

    struct TempDir {
        path: PathBuf,
    }

    impl TempDir {
        fn new(label: &str) -> Self {
            static COUNTER: AtomicU64 = AtomicU64::new(0);
            let path = std::env::temp_dir().join(format!(
                "autotest-host-paths-{label}-{}-{}",
                std::process::id(),
                COUNTER.fetch_add(1, Ordering::SeqCst)
            ));
            std::fs::create_dir_all(&path).expect("create temp dir");
            Self { path }
        }

        fn path(&self) -> &Path {
            &self.path
        }
    }

    impl Drop for TempDir {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.path);
        }
    }

    struct Fixture {
        _temp: TempDir,
        project: PathBuf,
        engine: PathBuf,
        policy: PathPolicy,
    }

    fn fixture() -> Fixture {
        let temp = TempDir::new("fixture");
        let project = temp.path().join("project");
        for name in ["tests", "test_data", "src"] {
            std::fs::create_dir_all(project.join(name)).expect("create root");
        }
        let engine = temp.path().join("engine");
        std::fs::create_dir_all(engine.join("scripts")).expect("create engine");
        std::fs::write(engine.join("scripts").join("adapter.py"), "x\n").expect("write adapter");

        let policy = PathPolicy::build(
            &project,
            Some(&engine),
            &[
                ProjectRoot {
                    id: "cases".into(),
                    kind: "testCase".into(),
                    path: "tests".into(),
                },
                ProjectRoot {
                    id: "data".into(),
                    kind: "testData".into(),
                    path: "test_data".into(),
                },
                ProjectRoot {
                    id: "code".into(),
                    kind: "code".into(),
                    path: "src".into(),
                },
            ],
            &["testCase", "testData"],
        )
        .expect("build policy");

        Fixture {
            _temp: temp,
            project,
            engine,
            policy,
        }
    }

    fn assert_code(code: &str, result: Result<ResolvedPath, PathError>) {
        match result {
            Ok(resolved) => panic!("expected {code}, resolved {:?}", resolved.path),
            Err(error) => assert_eq!(error.code, code, "{error}"),
        }
    }

    #[test]
    fn project_relative_resolution() {
        let fixture = fixture();
        let resolved = fixture
            .policy
            .resolve(None, "tests/api/test_a.py")
            .expect("resolve");
        assert_eq!(resolved.root_id, "cases");
        assert_eq!(resolved.relative, "api/test_a.py");
        assert_eq!(
            fixture.policy.project_relative("cases", &resolved.relative),
            "tests/api/test_a.py"
        );
        assert_eq!(fixture.policy.root_kind("cases"), Some("testCase"));
    }

    #[test]
    fn longest_prefix_wins() {
        let fixture = fixture();
        let policy = PathPolicy::build(
            &fixture.project,
            Some(&fixture.engine),
            &[
                ProjectRoot {
                    id: "all".into(),
                    kind: "code".into(),
                    path: ".".into(),
                },
                ProjectRoot {
                    id: "cases".into(),
                    kind: "testCase".into(),
                    path: "tests".into(),
                },
            ],
            &[],
        )
        .expect("build policy");
        assert_eq!(policy.resolve(None, "tests/x.py").unwrap().root_id, "cases");
        assert_eq!(policy.resolve(None, "src/x.py").unwrap().root_id, "all");
    }

    #[test]
    fn explicit_root_id_uses_root_relative_paths() {
        let fixture = fixture();
        let resolved = fixture
            .policy
            .resolve(Some("cases"), "api/test_a.py")
            .expect("resolve");
        assert_eq!(resolved.relative, "api/test_a.py");
        assert_eq!(resolved.kind, "testCase");
    }

    #[test]
    fn escapes_are_rejected() {
        let fixture = fixture();
        assert_code("E_OUTSIDE_ROOT", fixture.policy.resolve(None, "../x"));
        assert_code(
            "E_OUTSIDE_ROOT",
            fixture.policy.resolve(Some("cases"), "../x"),
        );
        assert_code(
            "E_OUTSIDE_ROOT",
            fixture.policy.resolve(None, "C:/Windows/x"),
        );
        assert_code(
            "E_OUTSIDE_ROOT",
            fixture.policy.resolve(None, "/etc/passwd"),
        );
        assert_code(
            "E_INVALID_PATH",
            fixture.policy.resolve(None, "tests/bad\0name"),
        );
        assert_code("E_INVALID_PATH", fixture.policy.resolve(Some("nope"), "x"));
    }

    #[test]
    fn unknown_project_path_falls_back_to_engine() {
        let fixture = fixture();
        let resolved = fixture
            .policy
            .resolve(None, "scripts/adapter.py")
            .expect("resolve");
        assert_eq!(resolved.root_id, "engine");
        assert_eq!(resolved.origin, RootOrigin::Engine);
    }

    #[test]
    fn unreachable_path_is_outside_root() {
        let fixture = fixture();
        let policy = PathPolicy::build(
            &fixture.project,
            None,
            &[ProjectRoot {
                id: "cases".into(),
                kind: "testCase".into(),
                path: "tests".into(),
            }],
            &["testCase"],
        )
        .expect("build policy");
        assert_code("E_OUTSIDE_ROOT", policy.resolve(None, "src/x.py"));
    }

    #[test]
    fn writes_are_limited_to_authoring_roots() {
        let fixture = fixture();
        assert_eq!(
            fixture
                .policy
                .resolve_write(None, "tests/test_a.py")
                .expect("allowed")
                .root_id,
            "cases"
        );
        assert_eq!(
            fixture
                .policy
                .resolve_write(None, "test_data/demo.yaml")
                .expect("allowed")
                .root_id,
            "data"
        );
        assert_code(
            "E_NOT_AUTHORABLE",
            fixture.policy.resolve_write(None, "src/page.py"),
        );
        assert_code(
            "E_READONLY",
            fixture.policy.resolve_write(None, "scripts/adapter.py"),
        );
        assert!(!fixture.policy.writable("code"));
        assert!(!fixture.policy.writable("engine"));
    }

    #[test]
    fn nested_engine_is_never_writable_through_a_project_root() {
        let fixture = fixture();
        let engine = fixture.project.join("vendor").join("engine");
        std::fs::create_dir_all(&engine).expect("create engine");
        std::fs::write(engine.join("adapter.py"), "x\n").expect("write adapter");
        let policy = PathPolicy::build(
            &fixture.project,
            Some(&engine),
            &[
                ProjectRoot {
                    id: "all".into(),
                    kind: "testCase".into(),
                    path: ".".into(),
                },
                ProjectRoot {
                    id: "cases".into(),
                    kind: "testCase".into(),
                    path: "tests".into(),
                },
            ],
            &["testCase"],
        )
        .expect("build policy");

        assert_code(
            "E_READONLY",
            policy.resolve_write(None, "vendor/engine/adapter.py"),
        );
        assert_eq!(
            policy
                .resolve_write(None, "tests/test_a.py")
                .expect("allowed")
                .root_id,
            "cases"
        );
    }

    #[test]
    fn engine_as_the_project_root_stays_editable() {
        let fixture = fixture();
        let policy = PathPolicy::build(
            &fixture.project,
            Some(&fixture.project),
            &[ProjectRoot {
                id: "cases".into(),
                kind: "testCase".into(),
                path: "tests".into(),
            }],
            &["testCase"],
        )
        .expect("build policy");
        assert_eq!(
            policy
                .resolve_write(None, "tests/test_a.py")
                .expect("allowed")
                .root_id,
            "cases"
        );
    }

    #[test]
    fn deny_list_blocks_generated_directories() {
        let fixture = fixture();
        for path in [
            "tests/.git/config",
            "tests/__pycache__/x.pyc",
            "tests/output/x.json",
            "test_data/.venv/py",
        ] {
            assert_code("E_READONLY", fixture.policy.resolve_write(None, path));
        }
    }

    #[test]
    fn windows_name_normalization_cannot_bypass_the_deny_list() {
        let fixture = fixture();
        for path in [
            "tests/.git./config",
            "tests/.autotest./x",
            "tests/name.../x",
            "tests/name /x",
        ] {
            assert_code("E_INVALID_PATH", fixture.policy.resolve_write(None, path));
        }
    }

    #[test]
    fn alternate_data_streams_are_rejected() {
        let fixture = fixture();
        assert_code(
            "E_INVALID_PATH",
            fixture.policy.resolve(None, "tests/x.py:stream"),
        );
        assert_code(
            "E_INVALID_PATH",
            fixture.policy.resolve(None, "test_data/demo.yaml:1"),
        );
    }

    #[test]
    fn windows_device_names_are_rejected() {
        let fixture = fixture();
        for path in [
            "tests/aux.py",
            "tests/con",
            "tests/com1.txt",
            "test_data/nul.yaml",
        ] {
            assert_code("E_INVALID_PATH", fixture.policy.resolve(None, path));
        }
    }

    #[test]
    fn contains_reports_inside_and_outside() {
        let fixture = fixture();
        assert!(fixture
            .policy
            .contains(&fixture.project.join("tests").join("x.py")));
        assert!(fixture
            .policy
            .contains(&fixture.engine.join("scripts").join("adapter.py")));
        assert!(!fixture
            .policy
            .contains(&fixture.project.join("..").join("outside.py")));
    }

    #[test]
    fn reserved_engine_root_id_is_rejected() {
        let fixture = fixture();
        let result = PathPolicy::build(
            &fixture.project,
            Some(&fixture.engine),
            &[ProjectRoot {
                id: ENGINE_ROOT_ID.into(),
                kind: "code".into(),
                path: "src".into(),
            }],
            &[],
        );
        assert!(result.is_err());
    }

    #[test]
    fn ambiguity_is_reported() {
        let fixture = fixture();
        let policy = PathPolicy::build(
            &fixture.project,
            None,
            &[
                ProjectRoot {
                    id: "a".into(),
                    kind: "testCase".into(),
                    path: "tests".into(),
                },
                ProjectRoot {
                    id: "b".into(),
                    kind: "testCase".into(),
                    path: "tests".into(),
                },
            ],
            &["testCase"],
        )
        .expect("build policy");
        assert_code("E_INVALID_PATH", policy.resolve(None, "tests/x.py"));
    }

    #[test]
    fn a_missing_leaf_reports_exists_as_a_stat_concern_not_a_path_error() {
        // Resolution must not require the leaf to exist; `fs.stat` reports
        // `exists:false` afterwards.
        let fixture = fixture();
        let resolved = fixture
            .policy
            .resolve(None, "tests/does/not/exist.py")
            .expect("resolve missing file");
        assert_eq!(resolved.relative, "does/not/exist.py");
    }

    #[test]
    fn project_paths_are_posix_and_contain_no_verbatim_prefix() {
        let fixture = fixture();
        let resolved = fixture
            .policy
            .resolve(None, "tests/api/test_a.py")
            .expect("resolve");
        assert!(!resolved.path.to_string_lossy().starts_with("\\\\?\\"));
        assert!(!resolved.relative.contains('\\'));
    }
}
