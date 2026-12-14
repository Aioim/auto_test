//! Project descriptor v2 (`.autotest/autotest.project.yaml`).
//!
//! The file is **generated from the project configuration**, not hand-written:
//! the configuration (engine id + roots) lives in the app-data store and every
//! save/open regenerates this descriptor inside `<project>/.autotest/`.
//!
//! Two consequences are deliberate:
//!
//! * the roots come from what the user configured, **not** from the engine's
//!   directory conventions — an engine's layout says nothing about where a
//!   project keeps its tests or data;
//! * `.autotest/` is excluded from scanning, from the write boundary and from
//!   Git, so a generated descriptor can never be mistaken for test data.
//!
//! A descriptor at the project root (the previous location) is never read; it is
//! reported as ignored so a stale file cannot silently keep applying.
//!
//! Mirrors the sidecar's `project/file.py`; the parser rejects the same inputs
//! with the same `E_*` tokens so switching hosts cannot change behaviour.

use std::path::{Path, PathBuf};

use serde_json::{json, Value};
use serde_yaml::Value as Yaml;

use super::error::HostError;
use super::fs::atomic_write;
use super::paths::canonicalize_lenient;

pub const PROJECT_DIR: &str = ".autotest";
pub const PROJECT_FILE: &str = "autotest.project.yaml";
/// Project-relative POSIX form, used by messages and by the UI.
pub const PROJECT_RELATIVE: &str = ".autotest/autotest.project.yaml";
pub const SCHEMA_VERSION: i64 = 2;
pub const ROOT_KINDS: [&str; 3] = ["code", "testCase", "testData"];

const BANNER: &str = "# 此文件由「项目配置」自动生成，请勿手工编辑：下次保存或打开项目会覆盖。\n\
     # 修改入口：桌面端「项目配置」页（引擎 + 根）→ 保存。\n";

/// A project descriptor is missing, malformed, or still v1.
#[derive(Debug, Clone)]
pub struct ProjectError {
    pub code: &'static str,
    pub message: String,
    pub path: Option<PathBuf>,
    pub field: Option<String>,
}

impl ProjectError {
    fn new(
        code: &'static str,
        message: impl Into<String>,
        path: Option<&Path>,
        field: Option<&str>,
    ) -> Self {
        Self {
            code,
            message: message.into(),
            path: path.map(Path::to_path_buf),
            field: field.map(str::to_string),
        }
    }

    pub fn invalid(message: impl Into<String>, path: Option<&Path>, field: Option<&str>) -> Self {
        Self::new("E_PROJECT_INVALID", message, path, field)
    }

    /// `{code, message, data:{code, stage, message, detail, field}}`
    pub fn to_host_error(&self) -> HostError {
        let mut data = serde_json::Map::new();
        data.insert("code".into(), json!(self.code));
        data.insert("stage".into(), json!("project-file"));
        data.insert("message".into(), json!(self.message));
        match &self.path {
            Some(path) => {
                data.insert("detail".into(), json!(path.to_string_lossy()));
            }
            None => {
                data.insert("detail".into(), Value::Null);
            }
        }
        if let Some(field) = &self.field {
            data.insert("field".into(), json!(field));
        }
        let mut error = HostError::new(self.code, self.message.clone());
        error.data = Some(Value::Object(data));
        error
    }
}

impl std::fmt::Display for ProjectError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(formatter, "{}: {}", self.code, self.message)
    }
}

impl std::error::Error for ProjectError {}

pub use super::paths::ProjectRoot;

impl ProjectRoot {
    pub fn describe(&self) -> Value {
        json!({ "id": self.id, "kind": self.kind, "path": self.path })
    }
}

/// A loaded descriptor.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProjectFileV2 {
    pub path: PathBuf,
    pub engine_id: Option<String>,
    pub roots: Vec<ProjectRoot>,
}

impl ProjectFileV2 {
    /// `<project>/.autotest` — where the generated file lives.
    pub fn directory(&self) -> &Path {
        self.path.parent().unwrap_or(Path::new("."))
    }

    /// The project directory (two levels above the generated file).
    pub fn root(&self) -> &Path {
        self.directory().parent().unwrap_or(Path::new("."))
    }

    pub fn describe(&self) -> Value {
        json!({
            "schemaVersion": SCHEMA_VERSION,
            "path": self.path.to_string_lossy(),
            "relative": PROJECT_RELATIVE,
            "engine": self.engine_id.as_ref().map(|id| json!({ "id": id })),
            "roots": self.roots.iter().map(ProjectRoot::describe).collect::<Vec<_>>(),
        })
    }
}

/// `<project>/.autotest/autotest.project.yaml`.
pub fn project_file_path(project_root: &Path) -> PathBuf {
    project_root.join(PROJECT_DIR).join(PROJECT_FILE)
}

/// The pre-`.autotest` location; read nothing, only reported as ignored.
pub fn legacy_project_file_path(project_root: &Path) -> PathBuf {
    project_root.join(PROJECT_FILE)
}

/// Render the descriptor exactly like the sidecar does (banner + flow mappings).
pub fn render_project_file(roots: &[ProjectRoot], engine_id: Option<&str>) -> String {
    let mut lines = vec![BANNER.trim_end_matches('\n').to_string()];
    lines.push(format!("schemaVersion: {SCHEMA_VERSION}"));
    if let Some(engine_id) = engine_id {
        lines.push(format!("engine: {{ id: \"{engine_id}\" }}"));
    }
    if !roots.is_empty() {
        lines.push("roots:".to_string());
        for root in roots {
            lines.push(format!(
                "  - {{ id: \"{}\", kind: \"{}\", path: \"{}\" }}",
                root.id, root.kind, root.path
            ));
        }
    }
    lines.join("\n") + "\n"
}

/// Regenerate the descriptor; an identical file is left untouched.
///
/// Keeping the mtime stable matters: the workspace watcher treats a changed file
/// as news, and opening the same project twice must not rescan the tree.
pub fn write_project_file(
    project_root: &Path,
    roots: &[ProjectRoot],
    engine_id: Option<&str>,
) -> Result<PathBuf, HostError> {
    let target = project_file_path(project_root);
    let text = render_project_file(roots, engine_id);
    if let Ok(existing) = std::fs::read(&target) {
        if existing == text.as_bytes() {
            return Ok(target);
        }
    }
    if let Some(parent) = target.parent() {
        std::fs::create_dir_all(parent).map_err(|error| {
            HostError::io(format!("无法创建项目目录：{}（{error}）", parent.display()))
        })?;
    }
    atomic_write(&target, text.as_bytes()).map_err(|error| {
        HostError::io(format!("写入项目文件失败：{}（{error}）", target.display()))
    })?;
    Ok(target)
}

/// Load `<project>/.autotest/autotest.project.yaml`; `None` when it is absent.
pub fn load_project_file(project_root: &Path) -> Result<Option<ProjectFileV2>, ProjectError> {
    let path = project_file_path(project_root);
    if !path.is_file() {
        return Ok(None);
    }
    let text = std::fs::read_to_string(&path).map_err(|error| {
        ProjectError::invalid(format!("项目文件读取失败：{error}"), Some(&path), None)
    })?;
    parse_project_file(&text, &path).map(Some)
}

/// Parse a descriptor from text; `path` is only used for messages.
pub fn parse_project_file(text: &str, path: &Path) -> Result<ProjectFileV2, ProjectError> {
    let raw: Yaml = serde_yaml::from_str(text).map_err(|error| {
        ProjectError::invalid(
            format!("项目文件不是合法的 YAML：{error}"),
            Some(path),
            None,
        )
    })?;
    let Yaml::Mapping(mapping) = raw else {
        if raw.is_null() {
            return Err(ProjectError::invalid("项目文件为空", Some(path), None));
        }
        return Err(ProjectError::invalid(
            "项目文件必须是映射",
            Some(path),
            None,
        ));
    };

    for key in mapping.keys() {
        let key = yaml_key(key);
        if !matches!(key.as_deref(), Some("schemaVersion" | "engine" | "roots")) {
            let key = key.unwrap_or_else(|| "?".to_string());
            return Err(ProjectError::invalid(
                format!("项目文件包含未知字段：{key}"),
                Some(path),
                Some(&key),
            ));
        }
    }

    let schema = mapping.get(&yaml_key_value("schemaVersion"));
    match schema.and_then(Yaml::as_i64) {
        Some(1) => {
            return Err(ProjectError::new(
                "E_SCHEMA_V2_REQUIRED",
                "项目文件仍是 v1，请用 v2 格式重建",
                Some(path),
                Some("schemaVersion"),
            ));
        }
        Some(SCHEMA_VERSION) => {}
        _ => {
            return Err(ProjectError::invalid(
                format!("项目文件 schemaVersion 必须为 {SCHEMA_VERSION}"),
                Some(path),
                Some("schemaVersion"),
            ));
        }
    }

    let engine_id = parse_engine(mapping.get(&yaml_key_value("engine")), path)?;
    let roots = normalize_roots(mapping.get(&yaml_key_value("roots")), path, "roots")?;

    Ok(ProjectFileV2 {
        path: path.to_path_buf(),
        engine_id,
        roots,
    })
}

fn parse_engine(value: Option<&Yaml>, path: &Path) -> Result<Option<String>, ProjectError> {
    let Some(value) = value else {
        return Ok(None);
    };
    if value.is_null() {
        return Ok(None);
    }
    let Yaml::Mapping(mapping) = value else {
        return Err(ProjectError::invalid(
            "engine 必须是对象",
            Some(path),
            Some("engine"),
        ));
    };
    for key in mapping.keys() {
        if yaml_key(key).as_deref() != Some("id") {
            let key = yaml_key(key).unwrap_or_else(|| "?".to_string());
            return Err(ProjectError::invalid(
                format!("engine 包含未知字段：{key}"),
                Some(path),
                Some(&format!("engine.{key}")),
            ));
        }
    }
    normalize_engine_id(mapping.get(&yaml_key_value("id")), path)
}

/// Validate a bare engine id (project file form or IPC payload).
pub fn normalize_engine_id(
    value: Option<&Yaml>,
    path: &Path,
) -> Result<Option<String>, ProjectError> {
    let Some(value) = value else {
        return Ok(None);
    };
    if value.is_null() {
        return Ok(None);
    }
    let Some(text) = value.as_str() else {
        return Err(ProjectError::invalid(
            "engine.id 非法",
            Some(path),
            Some("engine.id"),
        ));
    };
    let text = text.trim();
    if text.is_empty() {
        return Ok(None);
    }
    if !is_valid_id(text) {
        return Err(ProjectError::invalid(
            "engine.id 非法",
            Some(path),
            Some("engine.id"),
        ));
    }
    Ok(Some(text.to_string()))
}

/// Validate a raw roots list (project file or IPC payload).
fn normalize_roots(
    value: Option<&Yaml>,
    path: &Path,
    field: &str,
) -> Result<Vec<ProjectRoot>, ProjectError> {
    let Some(value) = value else {
        return Ok(Vec::new());
    };
    if value.is_null() {
        return Ok(Vec::new());
    }
    let Yaml::Sequence(items) = value else {
        return Err(ProjectError::invalid(
            format!("{field} 必须是数组"),
            Some(path),
            Some(field),
        ));
    };

    let mut roots = Vec::with_capacity(items.len());
    let mut seen = std::collections::HashSet::new();
    for (index, item) in items.iter().enumerate() {
        let item_field = format!("{field}[{index}]");
        let Yaml::Mapping(mapping) = item else {
            return Err(ProjectError::invalid(
                format!("{item_field} 必须是对象"),
                Some(path),
                Some(&item_field),
            ));
        };
        for key in mapping.keys() {
            if !matches!(yaml_key(key).as_deref(), Some("id" | "kind" | "path")) {
                let key = yaml_key(key).unwrap_or_else(|| "?".to_string());
                return Err(ProjectError::invalid(
                    format!("{item_field} 包含未知字段：{key}"),
                    Some(path),
                    Some(&format!("{item_field}.{key}")),
                ));
            }
        }

        let root_id = mapping
            .get(&yaml_key_value("id"))
            .and_then(Yaml::as_str)
            .map(str::to_string)
            .filter(|id| is_valid_root_id(id))
            .ok_or_else(|| {
                ProjectError::invalid(
                    format!("{item_field}.id 非法"),
                    Some(path),
                    Some(&format!("{item_field}.id")),
                )
            })?;
        if !seen.insert(root_id.clone()) {
            return Err(ProjectError::invalid(
                format!("根 id 重复：{root_id}"),
                Some(path),
                Some(&format!("{item_field}.id")),
            ));
        }

        let kind = mapping
            .get(&yaml_key_value("kind"))
            .and_then(Yaml::as_str)
            .unwrap_or_default()
            .to_string();
        if !ROOT_KINDS.contains(&kind.as_str()) {
            return Err(ProjectError::invalid(
                format!("{item_field}.kind 非法：{kind:?}"),
                Some(path),
                Some(&format!("{item_field}.kind")),
            ));
        }

        let root_path = normalize_root_path(
            mapping.get(&yaml_key_value("path")).and_then(Yaml::as_str),
            &format!("{item_field}.path"),
            path,
        )?;
        roots.push(ProjectRoot {
            id: root_id,
            kind,
            path: root_path,
        });
    }
    Ok(roots)
}

/// Validate one project-relative POSIX path and return its canonical form.
pub fn normalize_root_path(
    value: Option<&str>,
    field: &str,
    path: &Path,
) -> Result<String, ProjectError> {
    let Some(text) = value else {
        return Err(ProjectError::invalid(
            format!("{field} 必须是非空字符串"),
            Some(path),
            Some(field),
        ));
    };
    let text = text.trim();
    if text.is_empty() {
        return Err(ProjectError::invalid(
            format!("{field} 必须是非空字符串"),
            Some(path),
            Some(field),
        ));
    }
    if text.contains('\\') {
        return Err(ProjectError::invalid(
            format!("{field} 必须使用 POSIX 分隔符 /"),
            Some(path),
            Some(field),
        ));
    }
    if text.starts_with('/') || is_drive(text) {
        return Err(ProjectError::invalid(
            format!("{field} 必须是项目相对路径"),
            Some(path),
            Some(field),
        ));
    }
    let parts: Vec<&str> = text
        .split('/')
        .filter(|part| !part.is_empty() && *part != ".")
        .collect();
    if parts.iter().any(|part| *part == "..") {
        return Err(ProjectError::invalid(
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

/// Validate caller-supplied roots with the same rules as the descriptor parser.
pub fn validate_roots(roots: &[ProjectRoot]) -> Result<Vec<ProjectRoot>, ProjectError> {
    let path = std::path::Path::new("autotest.project.yaml");
    let mut seen = std::collections::HashSet::new();
    let mut normalized = Vec::with_capacity(roots.len());
    for (index, root) in roots.iter().enumerate() {
        if !is_valid_root_id(&root.id) {
            return Err(ProjectError::invalid(
                format!("roots[{index}].id 非法"),
                Some(path),
                Some(&format!("roots[{index}].id")),
            ));
        }
        if !seen.insert(root.id.clone()) {
            return Err(ProjectError::invalid(
                format!("根 id 重复：{}", root.id),
                Some(path),
                Some(&format!("roots[{index}].id")),
            ));
        }
        if !ROOT_KINDS.contains(&root.kind.as_str()) {
            return Err(ProjectError::invalid(
                format!("roots[{index}].kind 非法：{:?}", root.kind),
                Some(path),
                Some(&format!("roots[{index}].kind")),
            ));
        }
        let normalized_path = normalize_root_path(
            Some(&root.path),
            &format!("roots[{index}].path"),
            path,
        )?;
        normalized.push(ProjectRoot {
            id: root.id.clone(),
            kind: root.kind.clone(),
            path: normalized_path,
        });
    }
    Ok(normalized)
}

/// `project.paths`: check user-typed project-relative paths.
pub fn check_project_paths(root: &Path, values: &[Value]) -> Result<Value, HostError> {
    let base = canonicalize_lenient(root).map_err(|error| {
        HostError::new(
            "E_PROJECT_NOT_FOUND",
            format!("项目路径不存在或不可访问：{}（{error}）", root.display()),
        )
    })?;
    if !base.is_dir() {
        return Err(HostError::new(
            "E_PROJECT_NOT_FOUND",
            format!("项目路径不是目录：{}", base.display()),
        ));
    }
    let mut results = Vec::new();
    for (index, value) in values.iter().enumerate() {
        let Some(text) = value.as_str() else {
            results.push(json!({
                "path": "",
                "exists": false,
                "isDir": false,
                "error": "路径必须是字符串",
            }));
            continue;
        };
        let text = text.trim();
        if text.is_empty() {
            continue;
        }
        let relative = match normalize_root_path(
            Some(text),
            &format!("paths[{index}]"),
            Path::new("autotest.project.yaml"),
        ) {
            Ok(relative) => relative,
            Err(error) => {
                let prefix = format!("paths[{index}] ");
                let message = error
                    .message
                    .strip_prefix(&prefix)
                    .unwrap_or(&error.message)
                    .to_string();
                results.push(json!({
                    "path": text,
                    "exists": false,
                    "isDir": false,
                    "error": message,
                }));
                continue;
            }
        };
        let Ok(target) = canonicalize_lenient(&base.join(&relative)) else {
            results.push(json!({
                "path": relative,
                "exists": false,
                "isDir": false,
                "error": "越出项目根",
            }));
            continue;
        };
        if !target.starts_with(&base) {
            results.push(json!({
                "path": relative,
                "exists": false,
                "isDir": false,
                "error": "越出项目根",
            }));
            continue;
        }
        let exists = target.exists();
        results.push(json!({
            "path": relative,
            "exists": exists,
            "isDir": exists && target.is_dir(),
            "error": Value::Null,
        }));
    }
    Ok(json!({
        "schemaVersion": 2,
        "root": base.to_string_lossy(),
        "results": results,
    }))
}

fn is_drive(text: &str) -> bool {
    let bytes = text.as_bytes();
    bytes.len() >= 2 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':'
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

/// `^[a-z][a-z0-9._-]{0,31}$`
fn is_valid_root_id(text: &str) -> bool {
    let mut chars = text.chars();
    let Some(first) = chars.next() else {
        return false;
    };
    if !first.is_ascii_lowercase() {
        return false;
    }
    let rest: String = chars.collect();
    rest.len() <= 31
        && rest.chars().all(|character| {
            character.is_ascii_lowercase()
                || character.is_ascii_digit()
                || matches!(character, '.' | '_' | '-')
        })
}

fn yaml_key(value: &Yaml) -> Option<String> {
    value.as_str().map(str::to_string)
}

fn yaml_key_value(key: &str) -> Yaml {
    Yaml::String(key.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir(label: &str) -> PathBuf {
        static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let path = std::env::temp_dir().join(format!(
            "autotest-host-project-{label}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, std::sync::atomic::Ordering::SeqCst)
        ));
        std::fs::create_dir_all(&path).expect("create temp dir");
        path
    }

    fn error_code(result: Result<ProjectFileV2, ProjectError>) -> String {
        match result {
            Ok(file) => panic!("expected an error, got {:?}", file.roots),
            Err(error) => error.code.to_string(),
        }
    }

    #[test]
    fn parses_the_repository_project_file() {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("..")
            .join("..")
            .join("engine")
            .join(".autotest")
            .join("autotest.project.yaml");
        if !path.is_file() {
            eprintln!("skip: sample project file missing");
            return;
        }
        let text = std::fs::read_to_string(&path).expect("read sample");
        let file = parse_project_file(&text, &path).expect("parse sample");
        assert_eq!(file.engine_id.as_deref(), Some("builtin-pytest"));
        assert_eq!(file.roots.len(), 3);
        assert_eq!(file.roots[0].id, "tests");
        assert_eq!(file.roots[0].kind, "testCase");
        assert_eq!(file.roots[0].path, "tests");
        let engine_root = path.parent().and_then(Path::parent).expect("engine dir");
        assert_eq!(
            file.root().canonicalize().expect("canonical root"),
            engine_root.canonicalize().expect("canonical engine")
        );
    }

    #[test]
    fn renders_and_parses_back() {
        let roots = vec![
            ProjectRoot {
                id: "tests".into(),
                kind: "testCase".into(),
                path: "tests".into(),
            },
            ProjectRoot {
                id: "code".into(),
                kind: "code".into(),
                path: ".".into(),
            },
        ];
        let text = render_project_file(&roots, Some("builtin-pytest"));
        assert!(text.starts_with("# 此文件由「项目配置」自动生成"));
        assert!(text.contains("engine: { id: \"builtin-pytest\" }"));
        assert!(text.contains("  - { id: \"tests\", kind: \"testCase\", path: \"tests\" }"));

        let parsed =
            parse_project_file(&text, Path::new("autotest.project.yaml")).expect("round trip");
        assert_eq!(parsed.engine_id.as_deref(), Some("builtin-pytest"));
        assert_eq!(parsed.roots, roots);
    }

    #[test]
    fn rejects_unknown_fields_at_every_level() {
        assert_eq!(
            error_code(parse_project_file(
                "schemaVersion: 2\nowner: me\n",
                Path::new("p.yaml")
            )),
            "E_PROJECT_INVALID"
        );
        assert_eq!(
            error_code(parse_project_file(
                "schemaVersion: 2\nengine: { id: builtin-pytest, extra: 1 }\n",
                Path::new("p.yaml")
            )),
            "E_PROJECT_INVALID"
        );
        assert_eq!(
            error_code(parse_project_file(
                "schemaVersion: 2\nroots:\n  - { id: tests, kind: testCase, path: tests, extra: 1 }\n",
                Path::new("p.yaml")
            )),
            "E_PROJECT_INVALID"
        );
    }

    #[test]
    fn rejects_v1_and_wrong_schema() {
        assert_eq!(
            error_code(parse_project_file(
                "schemaVersion: 1\n",
                Path::new("p.yaml")
            )),
            "E_SCHEMA_V2_REQUIRED"
        );
        assert_eq!(
            error_code(parse_project_file(
                "schemaVersion: \"2\"\n",
                Path::new("p.yaml")
            )),
            "E_PROJECT_INVALID"
        );
        assert_eq!(
            error_code(parse_project_file("", Path::new("p.yaml"))),
            "E_PROJECT_INVALID"
        );
        assert_eq!(
            error_code(parse_project_file("- a\n", Path::new("p.yaml"))),
            "E_PROJECT_INVALID"
        );
    }

    #[test]
    fn rejects_bad_roots() {
        for body in [
            "schemaVersion: 2\nroots:\n  - { id: Tests, kind: testCase, path: tests }\n",
            "schemaVersion: 2\nroots:\n  - { id: tests, kind: nope, path: tests }\n",
            "schemaVersion: 2\nroots:\n  - { id: tests, kind: testCase, path: ../x }\n",
            "schemaVersion: 2\nroots:\n  - { id: tests, kind: testCase, path: C:/x }\n",
            "schemaVersion: 2\nroots:\n  - { id: tests, kind: testCase, path: tests }\n  - { id: tests, kind: code, path: src }\n",
        ] {
            assert_eq!(
                error_code(parse_project_file(body, Path::new("p.yaml"))),
                "E_PROJECT_INVALID",
                "{body}"
            );
        }
    }

    #[test]
    fn normalizes_root_paths() {
        let path = Path::new("p.yaml");
        assert_eq!(
            normalize_root_path(Some("./tests/api"), "roots[0].path", path).expect("ok"),
            "tests/api"
        );
        assert_eq!(
            normalize_root_path(Some("."), "roots[0].path", path).expect("ok"),
            "."
        );
        assert_eq!(
            normalize_root_path(Some("a\\b"), "roots[0].path", path)
                .expect_err("backslash")
                .code,
            "E_PROJECT_INVALID"
        );
    }

    #[test]
    fn writes_and_keeps_an_identical_file_untouched() {
        let directory = temp_dir("write");
        let target = write_project_file(
            &directory,
            &[ProjectRoot {
                id: "tests".into(),
                kind: "testCase".into(),
                path: "tests".into(),
            }],
            Some("builtin-pytest"),
        )
        .expect("write");
        assert!(target.is_file());
        let modified = std::fs::metadata(&target)
            .and_then(|metadata| metadata.modified())
            .expect("mtime");

        // Same content: the file must not be rewritten (the watcher would see it).
        std::thread::sleep(std::time::Duration::from_millis(20));
        write_project_file(
            &directory,
            &[ProjectRoot {
                id: "tests".into(),
                kind: "testCase".into(),
                path: "tests".into(),
            }],
            Some("builtin-pytest"),
        )
        .expect("rewrite");
        let modified_after = std::fs::metadata(&target)
            .and_then(|metadata| metadata.modified())
            .expect("mtime");
        assert_eq!(modified, modified_after);

        let loaded = load_project_file(&directory)
            .expect("load")
            .expect("present");
        assert_eq!(loaded.engine_id.as_deref(), Some("builtin-pytest"));
        assert_eq!(loaded.roots.len(), 1);
        assert_eq!(loaded.root(), directory.as_path());

        let _ = std::fs::remove_dir_all(&directory);
    }

    #[test]
    fn a_missing_file_loads_as_none() {
        let directory = temp_dir("missing");
        assert!(load_project_file(&directory).expect("load").is_none());
        let _ = std::fs::remove_dir_all(&directory);
    }

    #[test]
    fn legacy_path_is_not_read() {
        let directory = temp_dir("legacy");
        std::fs::write(
            directory.join(PROJECT_FILE),
            "schemaVersion: 2\nroots:\n  - { id: tests, kind: testCase, path: tests }\n",
        )
        .expect("write legacy");
        assert!(load_project_file(&directory).expect("load").is_none());
        assert!(legacy_project_file_path(&directory).is_file());
        let _ = std::fs::remove_dir_all(&directory);
    }
}
