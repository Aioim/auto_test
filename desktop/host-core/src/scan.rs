//! Read-only directory scan for the「添加项目」dialog.
//!
//! Mirrors the sidecar's `services/scan.py`: the dialog runs **before** a project
//! exists, so it reads directory entries only — it never writes and never
//! decides the configuration. Suggestions are evidence-backed candidates the
//! user still has to accept:
//!
//! * a directory becomes a candidate because of the files inside it (test
//!   patterns, data extensions, repo markers), and the reason is returned with
//!   the suggestion so the UI can show why;
//! * bounded: depth, directory count and entry budget are capped, and the usual
//!   dependency/build caches are skipped, so a monorepo cannot stall the dialog;
//! * patterns come from the bound engine when one is selected
//!   (`language.testPatterns` / `language.dataPatterns`), otherwise from a
//!   generic multi-language fallback list — nothing is hard-coded to `tests/`;
//! * Page Object directories are the exception the user explicitly asked for:
//!   `page` / `pages` are returned as the separate `pages` suggestion kind, and
//!   the dialog decides whether to save them as `code` roots;
//! * an engine package may live *inside* the project (a checked-out engine repo,
//!   a vendored `engine/`, a CI copy). Its directory is recognised by
//!   `autotest.engine.yaml`, reported as `engines` and never counted as project
//!   content: the engine's own tests and fixtures are not the project's roots.
//!
//! Engine pattern selection and the local-engine trust decoration are the
//! project layer's job (`project.scan` in the sidecar): this module only echoes
//! `engineId` and never checks trust.

use std::collections::{BTreeMap, VecDeque};
use std::path::{Path, PathBuf};

use serde_json::{json, Map, Value};

use super::error::HostError;
use super::manifest::{load_manifest, EngineManifest, MANIFEST_FILE};
use super::paths::canonicalize_lenient;
use super::plan::glob_match;

pub const MAX_DEPTH: usize = 3;
pub const MAX_DIRS: usize = 400;
pub const MAX_ENTRIES: usize = 8000;

pub const GENERIC_TEST_PATTERNS: [&str; 16] = [
    "test_*.py",
    "*_test.py",
    "tests.py",
    "test_*.ts",
    "test_*.tsx",
    "test_*.js",
    "test_*.jsx",
    "*.spec.ts",
    "*.spec.tsx",
    "*.spec.js",
    "*.spec.jsx",
    "*_test.go",
    "Test*.java",
    "*Test.java",
    "test_*.rb",
    "*_spec.rb",
];

pub const GENERIC_DATA_PATTERNS: [&str; 4] = ["*.yaml", "*.yml", "*.json", "*.csv"];

/// Conventional Page Object directories. The add-project dialog treats them as
/// code roots (page objects are source the tests import), but shows them
/// separately so they are easy to verify.
pub const PAGE_DIR_NAMES: [&str; 2] = ["page", "pages"];

/// JSON/YAML files that are project metadata, never test data.
pub const DATA_IGNORE: [&str; 13] = [
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "composer.json",
    "composer.lock",
    "tsconfig.json",
    "jsconfig.json",
    "Cargo.lock",
    "poetry.lock",
    "Pipfile.lock",
    // 引擎/项目清单是元数据：引擎项目里它不会被当成测试数据。
    MANIFEST_FILE,
    "autotest.project.yaml",
];

pub const REPO_MARKERS: [&str; 10] = [
    "pyproject.toml",
    "package.json",
    "Cargo.toml",
    "go.mod",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "composer.json",
    "Gemfile",
    "requirements.txt",
];

pub const TEST_MARKERS: [&str; 8] = [
    "conftest.py",
    "pytest.ini",
    "tox.ini",
    "noxfile.py",
    "jest.config.js",
    "jest.config.ts",
    "vitest.config.ts",
    "playwright.config.ts",
];

/// Files that only exist in a pytest project.
pub const PYTEST_MARKERS: [&str; 2] = ["pytest.ini", "conftest.py"];
/// Shared config files that may declare a pytest section.
pub const PYTEST_CONFIG_FILES: [&str; 3] = ["pyproject.toml", "setup.cfg", "tox.ini"];
/// Bounded read for the pytest-section probe (characters, like Python).
const PYTEST_SECTION_CHARS: usize = 64_000;

/// Dependency/build caches, VCS metadata and run output: never project content.
pub const SKIP_DIR_NAMES: [&str; 26] = [
    "node_modules",
    "bower_components",
    "site-packages",
    "dist",
    "build",
    "out",
    "target",
    "bin",
    "obj",
    "coverage",
    "htmlcov",
    "vendor",
    "Pods",
    "__pycache__",
    "venv",
    "env",
    "backups",
    "logs",
    "tmp",
    "temp",
    // 运行产物：allure / junit 的结果目录不是测试数据。
    "output",
    "results",
    "reports",
    "artifacts",
    "allure-results",
    "junit",
];

/// Directory name prefixes produced by tools/tests; keeps engine checkouts clean.
pub const SKIP_DIR_PREFIXES: [&str; 4] = ["pytest-of-", "pip-", "aclprobe-", "tmp-"];

fn skip_dir(name: &str) -> bool {
    name.starts_with('.')
        || SKIP_DIR_NAMES.contains(&name)
        || SKIP_DIR_PREFIXES
            .iter()
            .any(|prefix| name.starts_with(prefix))
}

fn relative_child(relative: &str, name: &str) -> String {
    if relative == "." {
        name.to_string()
    } else {
        format!("{relative}/{name}")
    }
}

fn evidence_label(relative: &str, name: &str) -> String {
    if relative == "." {
        name.to_string()
    } else {
        format!("{relative}/{name}")
    }
}

fn matches(name: &str, patterns: &[String]) -> bool {
    patterns.iter().any(|pattern| glob_match(name, pattern))
}

fn is_page_dir(relative: &str) -> bool {
    relative
        .rsplit('/')
        .next()
        .map(|name| PAGE_DIR_NAMES.contains(&name.to_ascii_lowercase().as_str()))
        .unwrap_or(false)
}

/// One described directory (Python's per-directory record).
#[derive(Debug, Clone, Default)]
pub struct DirRecord {
    /// Project-relative POSIX path; `.` for the root.
    pub path: String,
    pub files: usize,
    pub test_files: usize,
    pub data_files: usize,
    /// Repo markers (`pyproject.toml`, …), first-seen order.
    pub markers: Vec<String>,
    /// Test markers (`conftest.py`, …), first-seen order.
    pub test_markers: Vec<String>,
    pub git: bool,
    pub sample_test: Option<String>,
    pub sample_data: Option<String>,
}

/// Engine package facts for one directory (`engines` entries).
type EngineInfo = Map<String, Value>;

/// Describe `directory` as an engine package root, if it is one.
///
/// The marker is the manifest itself: an engine directory is recognised by
/// `autotest.engine.yaml` and not by its name (`engine` / `vendor` / `ci` are
/// all equally possible). A broken manifest still marks an engine: reporting it
/// with `error` is better than counting its files as project content.
fn engine_info(directory: &Path) -> Option<EngineInfo> {
    if !directory.join(MANIFEST_FILE).is_file() {
        return None;
    }
    let mut info = Map::new();
    info.insert("id".into(), Value::Null);
    info.insert("name".into(), Value::Null);
    info.insert("version".into(), Value::Null);
    info.insert("kind".into(), Value::Null);
    match load_manifest(directory) {
        Ok(manifest) => {
            info.insert("id".into(), json!(manifest.id));
            info.insert("name".into(), json!(manifest.name));
            info.insert("version".into(), json!(manifest.version));
            info.insert("kind".into(), json!(manifest.kind));
        }
        Err(_) => {
            info.insert("error".into(), json!("引擎清单无法读取"));
        }
    }
    Some(info)
}

fn engine_entry(relative: &str, info: EngineInfo) -> Value {
    let mut entry = Map::new();
    entry.insert("path".into(), json!(relative));
    entry.extend(info);
    Value::Object(entry)
}

/// Child directory names of `directory`, sorted (Python's `_child_dirs`).
fn child_dirs(directory: &Path) -> Vec<String> {
    let Ok(entries) = std::fs::read_dir(directory) else {
        return Vec::new();
    };
    let mut names = Vec::new();
    for entry in entries.flatten() {
        match entry.file_type() {
            Ok(file_type) if file_type.is_dir() => {
                names.push(entry.file_name().to_string_lossy().into_owned());
            }
            _ => continue,
        }
    }
    names.sort();
    names
}

/// Count the files in one directory (not recursive) and keep one sample.
///
/// Returns the record plus its child directory names (Python pops `children`
/// out of the record before storing it).
fn describe_dir(
    path: &Path,
    relative: &str,
    test_patterns: &[String],
    data_patterns: &[String],
) -> (DirRecord, Vec<String>) {
    let mut record = DirRecord {
        path: relative.to_string(),
        ..DirRecord::default()
    };
    let mut children: Vec<String> = Vec::new();
    let Ok(entries) = std::fs::read_dir(path) else {
        return (record, children);
    };

    for entry in entries.flatten() {
        let Ok(file_type) = entry.file_type() else {
            continue;
        };
        let name = entry.file_name().to_string_lossy().into_owned();
        if file_type.is_dir() {
            if name == ".git" {
                record.git = true;
                continue;
            }
            children.push(name);
            continue;
        }
        record.files += 1;
        if name == ".git" {
            record.git = true;
            continue;
        }
        if name.starts_with('.') {
            // .env / .pre-commit-config.yaml / .oxlintrc.json 是工具配置，
            // 不是用例也不是测试数据。
            continue;
        }
        if REPO_MARKERS.contains(&name.as_str()) && !record.markers.contains(&name) {
            record.markers.push(name.clone());
        }
        if TEST_MARKERS.contains(&name.as_str()) && !record.test_markers.contains(&name) {
            record.test_markers.push(name.clone());
        }
        if matches(&name, test_patterns) {
            record.test_files += 1;
            if record.sample_test.is_none() {
                record.sample_test = Some(name);
            }
        } else if matches(&name, data_patterns)
            && !(DATA_IGNORE.contains(&name.as_str())
                || REPO_MARKERS.contains(&name.as_str())
                || name.starts_with("tsconfig."))
        {
            record.data_files += 1;
            if record.sample_data.is_none() {
                record.sample_data = Some(name);
            }
        }
    }

    (record, children)
}

/// True when `text` has a `[pytest]`-style section header at any line start.
///
/// Equivalent to Python's `^\s*\[(?:tool\.pytest|tool:pytest|pytest)\b`
/// with `re.MULTILINE`: the opening bracket may be preceded only by whitespace
/// since a line start, and the section name must end on a word boundary.
fn has_pytest_section_text(chars: &[char]) -> bool {
    const PREFIXES: [&str; 3] = ["tool.pytest", "tool:pytest", "pytest"];
    for (index, character) in chars.iter().enumerate() {
        if *character != '[' || !only_whitespace_since_line_start(chars, index) {
            continue;
        }
        let rest = &chars[index + 1..];
        for prefix in PREFIXES {
            if !starts_with_chars(rest, prefix) {
                continue;
            }
            let after = prefix.len();
            if after == rest.len() || !is_word_char(rest[after]) {
                return true;
            }
        }
    }
    false
}

fn only_whitespace_since_line_start(chars: &[char], index: usize) -> bool {
    let mut cursor = index;
    loop {
        if cursor == 0 {
            return true;
        }
        let previous = chars[cursor - 1];
        if previous == '\n' {
            return true;
        }
        if !previous.is_whitespace() {
            return false;
        }
        cursor -= 1;
    }
}

fn starts_with_chars(chars: &[char], prefix: &str) -> bool {
    if chars.len() < prefix.len() {
        return false;
    }
    prefix
        .chars()
        .zip(chars.iter())
        .all(|(expected, actual)| expected == *actual)
}

/// Python's `\w` (word characters) for the `\b` boundary.
fn is_word_char(character: char) -> bool {
    character.is_alphanumeric() || character == '_'
}

/// Whether a config file declares a pytest section (bounded read).
fn has_pytest_section(path: &Path) -> bool {
    let Ok(bytes) = std::fs::read(path) else {
        return false;
    };
    let limit = (PYTEST_SECTION_CHARS * 4 + 4).min(bytes.len());
    let text = String::from_utf8_lossy(&bytes[..limit]);
    let chars: Vec<char> = text.chars().take(PYTEST_SECTION_CHARS).collect();
    has_pytest_section_text(&chars)
}

/// Describe how strongly `records` look like a pytest project.
///
/// Two confidence levels only:
///
/// * `high`   -- a pytest-only marker (`pytest.ini`, `conftest.py`) or a
///   `[tool.pytest]` / `[tool:pytest]` / `[pytest]` block in a shared config
///   file;
/// * `medium` -- pytest-style test files, with no configuration yet.
pub fn detect_pytest(root: &Path, records: &[DirRecord]) -> Value {
    let mut high: Vec<String> = Vec::new();
    let mut test_dirs: Vec<String> = Vec::new();
    let mut test_files = 0usize;
    for record in records {
        let relative = if record.path.is_empty() {
            "."
        } else {
            record.path.as_str()
        };
        let mut markers: Vec<&str> = record
            .test_markers
            .iter()
            .map(String::as_str)
            .filter(|name| PYTEST_MARKERS.contains(name))
            .collect();
        markers.sort_unstable();
        markers.dedup();
        for name in markers {
            high.push(evidence_label(relative, name));
        }
        for name in PYTEST_CONFIG_FILES {
            if record.markers.iter().any(|marker| marker == name)
                && has_pytest_section(&root.join(relative).join(name))
            {
                high.push(evidence_label(relative, name));
            }
        }
        if record.test_files > 0 {
            test_dirs.push(relative.to_string());
            test_files += record.test_files;
        }
    }
    let (confidence, evidence) = if !high.is_empty() {
        let mut seen = std::collections::HashSet::new();
        let deduped: Vec<String> = high
            .into_iter()
            .filter(|item| seen.insert(item.clone()))
            .collect();
        ("high", deduped)
    } else if test_files > 0 {
        ("medium", vec![format!("{test_files} 个 pytest 用例文件")])
    } else {
        ("none", Vec::new())
    };
    let evidence: Vec<&String> = evidence.iter().take(6).collect();
    let test_dirs: Vec<&String> = test_dirs.iter().take(8).collect();
    json!({
        "detected": confidence != "none",
        "confidence": confidence,
        "evidence": evidence,
        "testFiles": test_files,
        "testDirs": test_dirs,
    })
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Kind {
    TestCase,
    TestData,
    Page,
    Code,
}

fn reason_for(record: &DirRecord, kind: Kind) -> String {
    match kind {
        Kind::Code => {
            let mut parts: Vec<String> = Vec::new();
            if record.git {
                parts.push("git 仓库".to_string());
            }
            parts.extend(record.markers.iter().take(2).cloned());
            let text = parts.join(" · ");
            if text.is_empty() {
                "代码目录".to_string()
            } else {
                text
            }
        }
        Kind::Page => {
            if record.files > 0 {
                format!("Page 对象目录（{} 个文件）", record.files)
            } else {
                "Page 对象目录".to_string()
            }
        }
        Kind::TestCase | Kind::TestData => {
            let (count, label, sample) = match kind {
                Kind::TestCase => (record.test_files, "个用例文件", &record.sample_test),
                _ => (record.data_files, "个数据文件", &record.sample_data),
            };
            let mut text = format!("{count} {label}");
            if let Some(sample) = sample {
                text.push_str(&format!("（{sample}）"));
            }
            if kind == Kind::TestCase {
                if let Some(marker) = record.test_markers.first() {
                    text.push_str(&format!(" · {marker}"));
                }
            }
            text
        }
    }
}

/// Rank candidates and add the shallow ancestors people usually configure.
///
/// A project with `tests/api`, `tests/unit` and `tests/e2e` is normally
/// configured as one `tests` root, so ancestors up to depth 2 are offered with
/// the summed count. Leaves stay in the list: teams that split roots per suite
/// can still pick them.
fn candidates(records: &[DirRecord], kind: Kind, limit: usize) -> Vec<Value> {
    let mut own: BTreeMap<String, usize> = BTreeMap::new();
    let mut reasons: BTreeMap<String, String> = BTreeMap::new();
    for record in records {
        let count = match kind {
            Kind::TestCase => record.test_files,
            Kind::TestData => record.data_files,
            Kind::Page => {
                if !is_page_dir(&record.path) {
                    continue;
                }
                record.files
            }
            Kind::Code => {
                if !record.git && record.markers.is_empty() {
                    continue;
                }
                // 仓库根可能只有子目录、没有文件：仍然算一个候选。
                if record.files == 0 {
                    1
                } else {
                    record.files
                }
            }
        };
        // 空的 Page 目录也要能选到（页面对象可能还没写文件）；用例/数据/代码
        // 仍以真实文件作为证据。
        if count == 0 && kind != Kind::Page {
            continue;
        }
        own.insert(record.path.clone(), count);
        reasons.insert(record.path.clone(), reason_for(record, kind));
    }

    let mut entries: BTreeMap<String, (usize, String)> = own
        .iter()
        .map(|(path, count)| {
            (
                path.clone(),
                (*count, reasons.get(path).cloned().unwrap_or_default()),
            )
        })
        .collect();

    if matches!(kind, Kind::TestCase | Kind::TestData) {
        let label = if kind == Kind::TestCase {
            "用例文件"
        } else {
            "数据文件"
        };
        let mut descendant_total: BTreeMap<String, usize> = BTreeMap::new();
        let mut descendant_count: BTreeMap<String, usize> = BTreeMap::new();
        for (path, count) in &own {
            if path == "." {
                continue;
            }
            let segments: Vec<&str> = path.split('/').collect();
            for depth in 1..segments.len() {
                let ancestor = segments[..depth].join("/");
                *descendant_total.entry(ancestor.clone()).or_insert(0) += count;
                *descendant_count.entry(ancestor.clone()).or_insert(0) += 1;
            }
        }

        for (ancestor, total) in descendant_total {
            let kids = descendant_count.get(&ancestor).copied().unwrap_or(0);
            if let Some(own_count) = own.get(&ancestor) {
                // 目录自己也有文件：把子树的数量并进来，理由里写清“自己 N + 子目录”。
                let reason = format!(
                    "{} · 含 {kids} 个子目录",
                    reasons.get(&ancestor).cloned().unwrap_or_default()
                );
                entries.insert(ancestor, (own_count + total, reason));
            } else if kids >= 2 {
                // 只有一个子目录时，父目录只是多套了一层，反而让选择变多。
                entries.insert(
                    ancestor,
                    (total, format!("含 {kids} 个子目录共 {total} 个{label}")),
                );
            }
        }
    }

    let mut ordered: Vec<(String, (usize, String))> = entries.into_iter().collect();
    ordered.sort_by(|left, right| {
        right
            .1
             .0
            .cmp(&left.1 .0)
            .then_with(|| left.0.chars().count().cmp(&right.0.chars().count()))
            .then_with(|| left.0.cmp(&right.0))
    });
    ordered
        .into_iter()
        .take(limit)
        .map(|(path, (count, reason))| json!({ "path": path, "files": count, "reason": reason }))
        .collect()
}

/// Scan `root` (depth ≤ 3) and return per-kind suggestions.
///
/// `test_patterns` / `data_patterns` are the bound engine's
/// `language.testPatterns` / `language.dataPatterns` when one is selected, and
/// [`GENERIC_TEST_PATTERNS`] / [`GENERIC_DATA_PATTERNS`] otherwise. `engine_id`
/// is echoed only: trust and engine resolution belong to the project layer.
///
/// Python's `scan_tree` never emits `warnings` (the `project.scan` wrapper adds
/// them when engine resolution fails), so this output has no `warnings` key.
pub fn scan_tree(
    root: &Path,
    test_patterns: &[String],
    data_patterns: &[String],
    engine_id: Option<&str>,
) -> Value {
    let mut records: Vec<DirRecord> = Vec::new();
    let mut engines: Vec<Value> = Vec::new();
    // 项目根本身是引擎包（引擎仓库）时，里面再出现的清单是分析器/子包，
    // 不是另一个可绑定引擎：只跳过，不列进 engines。
    let root_is_engine = engine_info(root).is_some();
    let mut queue: VecDeque<(PathBuf, String, usize)> = VecDeque::new();
    queue.push_back((root.to_path_buf(), ".".to_string(), 0));
    let mut entries_seen = 0usize;
    let mut truncated = false;

    while let Some((current, relative, depth)) = queue.pop_front() {
        if let Some(info) = engine_info(&current) {
            if relative == "." {
                engines.push(engine_entry(".", info));
            } else {
                // 项目里的引擎包（engine/、vendor/engine、CI 副本…）不是项目
                // 内容：它的 tests/ 和 test_data/ 属于引擎自己，不能当候选。
                if !root_is_engine {
                    engines.push(engine_entry(&relative, info));
                }
                continue;
            }
        }
        let (record, children) = describe_dir(&current, &relative, test_patterns, data_patterns);
        entries_seen += record.files + children.len();
        records.push(record);
        if entries_seen > MAX_ENTRIES || records.len() >= MAX_DIRS {
            truncated = true;
            break;
        }
        if depth >= MAX_DEPTH {
            continue;
        }
        let mut children = children;
        children.sort();
        for name in children {
            if skip_dir(&name) {
                continue;
            }
            queue.push_back((
                current.join(&name),
                relative_child(&relative, &name),
                depth + 1,
            ));
        }
    }

    let suggestions = json!({
        "testCase": candidates(&records, Kind::TestCase, 8),
        "testData": candidates(&records, Kind::TestData, 8),
        "pages": candidates(&records, Kind::Page, 8),
        "code": candidates(&records, Kind::Code, 8),
    });
    engines.sort_by(|left, right| {
        let left_path = left.get("path").and_then(Value::as_str).unwrap_or_default();
        let right_path = right
            .get("path")
            .and_then(Value::as_str)
            .unwrap_or_default();
        (left_path != ".")
            .cmp(&(right_path != "."))
            .then_with(|| left_path.cmp(right_path))
    });
    json!({
        "schemaVersion": 2,
        "path": root.to_string_lossy(),
        "engineId": engine_id,
        "scanned": records.len(),
        "truncated": truncated,
        "suggestions": suggestions,
        "engines": engines,
        // Framework evidence for the opener (and for the dialog's explanation).
        "pytest": detect_pytest(root, &records),
    })
}

/// Locate an engine package inside `root` by its manifest id.
///
/// A project may ship its own engine (`engine/` next to the app code, a
/// vendored copy, a CI checkout). Binding it must not require a global registry
/// entry, so the project opener falls back to this bounded, read-only search.
/// Engine internals are not searched further.
pub fn find_project_engine(root: &Path, engine_id: &str) -> Option<Value> {
    let absolute = if root.is_absolute() {
        root.to_path_buf()
    } else {
        std::env::current_dir()
            .map(|directory| directory.join(root))
            .unwrap_or_else(|_| root.to_path_buf())
    };
    let base = canonicalize_lenient(&absolute).unwrap_or(absolute);
    let mut queue: VecDeque<(PathBuf, String, usize)> = VecDeque::new();
    queue.push_back((base, ".".to_string(), 0));
    let mut visited = 0usize;
    while let Some((current, relative, depth)) = queue.pop_front() {
        visited += 1;
        if visited > MAX_DIRS {
            return None;
        }
        if let Some(info) = engine_info(&current) {
            if info.get("id").and_then(Value::as_str) == Some(engine_id) {
                let mut entry = Map::new();
                entry.insert("path".into(), json!(relative));
                entry.insert("directory".into(), json!(current.to_string_lossy()));
                entry.extend(info);
                return Some(Value::Object(entry));
            }
            if relative != "." {
                continue;
            }
        }
        if depth >= MAX_DEPTH {
            continue;
        }
        for name in child_dirs(&current) {
            if skip_dir(&name) {
                continue;
            }
            queue.push_back((
                current.join(&name),
                relative_child(&relative, &name),
                depth + 1,
            ));
        }
    }
    None
}

/// `project.scan`: resolve the engine's pattern set, scan, and decorate
/// project-local engines with their trust state.
pub fn scan_project(
    root: &Path,
    engine_id: Option<&str>,
    app_data: &Path,
) -> Result<Value, HostError> {
    let mut warnings: Vec<String> = Vec::new();
    let mut manifest: Option<EngineManifest> = None;
    if let Some(engine_id) = engine_id.filter(|value| !value.trim().is_empty()) {
        let local = root.join(crate::manifest::MANIFEST_FILE);
        if local.is_file() {
            match crate::manifest::load_manifest(&local) {
                Ok(loaded) if loaded.id == engine_id => manifest = Some(loaded),
                Ok(loaded) => warnings.push(format!(
                    "引擎清单 id={} 与项目声明 {engine_id} 不一致",
                    loaded.id
                )),
                Err(error) => warnings.push(format!("引擎清单无法加载：{}", error.message)),
            }
        }
        if manifest.is_none() {
            match crate::registry::Registry::new(app_data).load_engine(engine_id) {
                Ok(loaded) => manifest = Some(loaded),
                Err(_) => {
                    if let Some(found) = find_project_engine(root, engine_id) {
                        if let Some(directory) = found.get("directory").and_then(Value::as_str) {
                            match crate::manifest::load_manifest(Path::new(directory)) {
                                Ok(loaded) if loaded.id == engine_id => {
                                    warnings.push(format!(
                                        "引擎来自项目目录内的 {}（不是注册表安装）",
                                        found
                                            .get("path")
                                            .and_then(Value::as_str)
                                            .unwrap_or_default()
                                    ));
                                    manifest = Some(loaded);
                                }
                                Ok(loaded) => warnings.push(format!(
                                    "引擎清单 id={} 与项目声明 {engine_id} 不一致",
                                    loaded.id
                                )),
                                Err(error) => warnings
                                    .push(format!("项目内的引擎清单无法加载：{}", error.message)),
                            }
                        }
                    }
                }
            }
        }
    }

    let test_patterns: Vec<String> = manifest
        .as_ref()
        .map(|manifest| manifest.language.test_patterns.clone())
        .filter(|patterns| !patterns.is_empty())
        .unwrap_or_else(|| {
            GENERIC_TEST_PATTERNS
                .iter()
                .map(|p| p.to_string())
                .collect()
        });
    let data_patterns: Vec<String> = manifest
        .as_ref()
        .map(|manifest| manifest.language.data_patterns.clone())
        .filter(|patterns| !patterns.is_empty())
        .unwrap_or_else(|| {
            GENERIC_DATA_PATTERNS
                .iter()
                .map(|p| p.to_string())
                .collect()
        });
    let mut result = scan_tree(
        root,
        &test_patterns,
        &data_patterns,
        manifest.as_ref().map(|manifest| manifest.id.as_str()),
    );

    if let Some(engines) = result.get_mut("engines").and_then(Value::as_array_mut) {
        let trust = crate::trust::EngineTrust::new(app_data);
        for engine in engines.iter_mut() {
            let Some(id) = engine.get("id").and_then(Value::as_str) else {
                continue;
            };
            let Some(path) = engine.get("path").and_then(Value::as_str) else {
                continue;
            };
            if engine.get("error").is_some() {
                continue;
            }
            let Ok(loaded) = crate::manifest::load_manifest(&root.join(path)) else {
                continue;
            };
            let scope = if loaded.kind == "project" {
                crate::trust::TrustScope::Project
            } else {
                crate::trust::TrustScope::Installed
            };
            let _ = id;
            engine["trusted"] = serde_json::json!(trust.check(&loaded, scope).ok);
        }
    }
    if !warnings.is_empty() {
        result["warnings"] = serde_json::json!(warnings);
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicU64, Ordering};

    const ENGINE_WITH_PATTERNS: &str = r#"schemaVersion: 2
id: "custom-patterns"
name: "Custom patterns"
version: "1.0.0"
kind: "project"
protocol: "2.1"
language:
  id: "python"
  extensions: [".py"]
  testPatterns: ["**/check_*.py"]
  dataPatterns: ["**/*.yml"]
runtime: { kind: "python" }
authoring:
  roots:
    - { rootKind: "testCase" }
    - { rootKind: "testData" }
  validate: { level: "syntax" }
"#;

    struct TempDir {
        path: PathBuf,
    }

    impl TempDir {
        fn new(label: &str) -> Self {
            static COUNTER: AtomicU64 = AtomicU64::new(0);
            let path = std::env::temp_dir().join(format!(
                "autotest-host-scan-{label}-{}-{}",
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

    fn write_file(root: &Path, relative: &str, text: &str) {
        let target = root.join(relative);
        if let Some(parent) = target.parent() {
            std::fs::create_dir_all(parent).expect("create parent");
        }
        std::fs::write(target, text).expect("write fixture");
    }

    fn patterns(values: &[&str]) -> Vec<String> {
        values.iter().map(|value| value.to_string()).collect()
    }

    fn scan(root: &Path) -> Value {
        scan_tree(
            root,
            &patterns(&GENERIC_TEST_PATTERNS),
            &patterns(&GENERIC_DATA_PATTERNS),
            None,
        )
    }

    fn paths(suggestions: &Value, kind: &str) -> Vec<String> {
        suggestions[kind]
            .as_array()
            .expect("suggestions array")
            .iter()
            .map(|item| item["path"].as_str().unwrap_or_default().to_string())
            .collect()
    }

    fn reason(suggestions: &Value, kind: &str, path: &str) -> String {
        suggestions[kind]
            .as_array()
            .expect("suggestions array")
            .iter()
            .find(|item| item["path"] == path)
            .and_then(|item| item["reason"].as_str())
            .unwrap_or_default()
            .to_string()
    }

    /// Replace machine-specific absolute paths so Python-generated JSON (which
    /// uses `<root>`) can be compared with the real scan output.
    fn normalize_root(value: &mut Value, root: &str) {
        match value {
            Value::String(text) => {
                if text.contains(root) {
                    *text = text.replace(root, "<root>");
                }
            }
            Value::Array(items) => {
                for item in items {
                    normalize_root(item, root);
                }
            }
            Value::Object(map) => {
                for item in map.values_mut() {
                    normalize_root(item, root);
                }
            }
            _ => {}
        }
    }

    fn build_small(root: &Path) {
        write_file(root, "conftest.py", "");
        write_file(
            root,
            "tests/api/test_users.py",
            "def test_users():\n    assert True\n",
        );
        write_file(root, "test_data/users.csv", "id,name\n1,admin\n");
    }

    fn build_tree(root: &Path) {
        let files = [
            (
                "tests/test_login.py",
                "def test_login():\n    assert True\n",
            ),
            (
                "tests/api/test_users.py",
                "def test_users():\n    assert True\n",
            ),
            ("tests/conftest.py", ""),
            ("tests/api/helpers.py", ""),
            ("test_data/cases/login.yaml", "user: admin\n"),
            ("services/api/pyproject.toml", "[project]\nname = 'api'\n"),
            ("services/api/src/app.py", ""),
            ("packages/sdk/package.json", "{\"name\": \"sdk\"}\n"),
            (
                "packages/sdk/test_sdk.py",
                "def test_sdk():\n    assert True\n",
            ),
            ("node_modules/dep/test_junk.py", ""),
            (".git/HEAD", "ref: refs/heads/main\n"),
        ];
        for (relative, text) in files {
            write_file(root, relative, text);
        }
    }

    #[test]
    fn the_small_fixture_matches_the_python_scan_json() {
        let temp = TempDir::new("small");
        let root = temp.path().join("small");
        build_small(&root);

        let mut actual = scan(&root);
        normalize_root(&mut actual, &root.to_string_lossy());

        // Reference generated with desktop/sidecar/autotest_core/services/scan.py
        // (`scan_tree(root)`) on this Windows checkout; `path` normalized.
        let expected = json!({
            "schemaVersion": 2,
            "path": "<root>",
            "engineId": null,
            "scanned": 4,
            "truncated": false,
            "suggestions": {
                "testCase": [
                    { "path": "tests/api", "files": 1, "reason": "1 个用例文件（test_users.py）" }
                ],
                "testData": [
                    { "path": "test_data", "files": 1, "reason": "1 个数据文件（users.csv）" }
                ],
                "pages": [],
                "code": []
            },
            "engines": [],
            "pytest": {
                "detected": true,
                "confidence": "high",
                "evidence": ["conftest.py"],
                "testFiles": 1,
                "testDirs": ["tests/api"]
            }
        });
        assert_eq!(actual, expected);
    }

    #[test]
    fn the_build_tree_fixture_matches_the_python_scan_json() {
        let temp = TempDir::new("build-tree");
        let root = temp.path().join("build_tree");
        build_tree(&root);

        let mut actual = scan(&root);
        normalize_root(&mut actual, &root.to_string_lossy());

        let expected = json!({
            "schemaVersion": 2,
            "path": "<root>",
            "engineId": null,
            "scanned": 10,
            "truncated": false,
            "suggestions": {
                "testCase": [
                    { "path": "tests", "files": 2, "reason": "1 个用例文件（test_login.py） · conftest.py · 含 1 个子目录" },
                    { "path": "tests/api", "files": 1, "reason": "1 个用例文件（test_users.py）" },
                    { "path": "packages/sdk", "files": 1, "reason": "1 个用例文件（test_sdk.py）" }
                ],
                "testData": [
                    { "path": "test_data/cases", "files": 1, "reason": "1 个数据文件（login.yaml）" }
                ],
                "pages": [],
                "code": [
                    { "path": "packages/sdk", "files": 2, "reason": "package.json" },
                    { "path": ".", "files": 1, "reason": "git 仓库" },
                    { "path": "services/api", "files": 1, "reason": "pyproject.toml" }
                ]
            },
            "engines": [],
            "pytest": {
                "detected": true,
                "confidence": "high",
                "evidence": ["tests/conftest.py"],
                "testFiles": 3,
                "testDirs": ["tests", "packages/sdk", "tests/api"]
            }
        });
        assert_eq!(actual, expected);
    }

    #[test]
    fn scan_suggests_roots_with_evidence() {
        let temp = TempDir::new("evidence");
        let root = temp.path().join("workspace");
        build_tree(&root);

        let result = scan(&root);

        assert!(result["scanned"].as_u64().unwrap_or(0) > 0);
        assert_eq!(result["engineId"], Value::Null);
        // tests/ has test_login.py + conftest.py; tests/api has test_users.py.
        assert_eq!(
            paths(&result["suggestions"], "testCase")
                .into_iter()
                .take(2)
                .collect::<Vec<_>>(),
            vec!["tests".to_string(), "tests/api".to_string()]
        );
        // 只有一个子目录时不再套一层父目录。
        assert_eq!(
            paths(&result["suggestions"], "testData"),
            vec!["test_data/cases".to_string()]
        );
        let code = paths(&result["suggestions"], "code");
        assert!(code.contains(&".".to_string()));
        assert!(code.contains(&"services/api".to_string()));
        assert!(code.contains(&"packages/sdk".to_string()));
        // Evidence is explained, not just ranked.
        assert!(reason(&result["suggestions"], "testCase", "tests").contains("1 个用例文件"));
        assert!(reason(&result["suggestions"], "testCase", "tests").contains("conftest.py"));
    }

    #[test]
    fn scan_finds_page_object_directories() {
        let temp = TempDir::new("pages");
        let root = temp.path().join("workspace");
        write_file(&root, "pages/base_page.py", "class BasePage: pass\n");
        write_file(
            &root,
            "pages/components/login_page.py",
            "class LoginPage: pass\n",
        );
        write_file(&root, "tests/test_login.py", "");
        write_file(&root, "test_data/login.yaml", "user: admin\n");

        let result = scan(&root);

        assert_eq!(
            paths(&result["suggestions"], "pages"),
            vec!["pages".to_string()]
        );
        let reason = reason(&result["suggestions"], "pages", "pages");
        assert!(reason.contains("Page") && reason.contains("1 个文件"));
    }

    #[test]
    fn scan_offers_the_shallow_ancestor_of_split_suites() {
        let temp = TempDir::new("split");
        let root = temp.path().join("workspace");
        for relative in ["qa/api/test_a.py", "qa/api/test_b.py", "qa/e2e/test_c.py"] {
            write_file(&root, relative, "");
        }
        // 只有一个子目录的父目录不额外出现。
        write_file(&root, "solo/nested/test_d.py", "");

        let result = scan(&root);
        let test_cases = paths(&result["suggestions"], "testCase");

        assert_eq!(test_cases.first().map(String::as_str), Some("qa"));
        let top = reason(&result["suggestions"], "testCase", "qa");
        assert!(top.contains("含 2 个子目录"));
        assert!(top.contains("3 个用例文件"));
        assert!(!test_cases.contains(&"solo".to_string()));
        // 两个用例文件同在一个目录时，样本文件由目录枚举顺序决定；这里只校验数量。
        let api = result["suggestions"]["testCase"]
            .as_array()
            .expect("testCase")
            .iter()
            .find(|item| item["path"] == "qa/api")
            .expect("qa/api")
            .clone();
        assert_eq!(api["files"], json!(2));
        assert!(api["reason"]
            .as_str()
            .unwrap_or("")
            .contains("2 个用例文件"));
    }

    #[test]
    fn scan_skips_run_output_directories() {
        let temp = TempDir::new("output");
        let root = temp.path().join("workspace");
        write_file(&root, "output/allure-results/result.json", "{}");
        write_file(&root, "output/results/junit.json", "{}");
        write_file(&root, "test_data/cases/a.yaml", "a: 1\n");

        let result = scan(&root);

        assert_eq!(
            paths(&result["suggestions"], "testData"),
            vec!["test_data/cases".to_string()]
        );
    }

    #[test]
    fn scan_ignores_hidden_configuration_files() {
        let temp = TempDir::new("hidden");
        let root = temp.path().join("workspace");
        write_file(&root, ".pre-commit-config.yaml", "");
        write_file(&root, ".env", "");
        write_file(&root, "test_data/a.yaml", "a: 1\n");

        let result = scan(&root);

        assert_eq!(
            paths(&result["suggestions"], "testData"),
            vec!["test_data".to_string()]
        );
    }

    #[test]
    fn scan_skips_dependency_and_cache_dirs() {
        let temp = TempDir::new("deps");
        let root = temp.path().join("workspace");
        build_tree(&root);

        let result = scan(&root);

        for kind in ["testCase", "testData", "code"] {
            for path in paths(&result["suggestions"], kind) {
                assert!(!path.contains("node_modules"));
                for segment in path.split('/') {
                    // "." is the project root itself; other hidden dirs are skipped.
                    assert!(segment == "." || !segment.starts_with('.'));
                }
            }
        }
    }

    #[test]
    fn scan_uses_the_selected_engine_patterns() {
        let temp = TempDir::new("patterns");
        let root = temp.path().join("workspace");
        build_tree(&root);
        write_file(
            &root,
            "suite/check_login.py",
            "def check_login():\n    assert True\n",
        );
        write_file(&root, "suite/other.py", "");
        write_file(&root, "data/login.yml", "a: 1\n");

        let result = scan_tree(
            &root,
            &patterns(&["**/check_*.py"]),
            &patterns(&["**/*.yml"]),
            Some("custom-patterns"),
        );

        assert_eq!(result["engineId"], json!("custom-patterns"));
        // Generic patterns would have found tests/, but the engine's patterns win.
        assert_eq!(
            paths(&result["suggestions"], "testCase").first(),
            Some(&"suite".to_string())
        );
        assert_eq!(
            paths(&result["suggestions"], "testData").first(),
            Some(&"data".to_string())
        );
        assert!(!paths(&result["suggestions"], "testCase").contains(&"tests".to_string()));
        // 自定义用例模式下 conftest.py 仍是 pytest 证据，但它不再是用例文件。
        assert_eq!(result["pytest"]["confidence"], json!("high"));
        assert_eq!(result["pytest"]["testFiles"], json!(1));
    }

    #[test]
    fn generic_patterns_are_multi_language() {
        assert!(GENERIC_TEST_PATTERNS.contains(&"test_*.py"));
        assert!(GENERIC_TEST_PATTERNS.contains(&"*.spec.ts"));
        assert!(GENERIC_TEST_PATTERNS.contains(&"*_test.go"));
        assert_eq!(
            GENERIC_DATA_PATTERNS,
            ["*.yaml", "*.yml", "*.json", "*.csv"]
        );
    }

    #[test]
    fn scan_skips_and_reports_engines_inside_the_project() {
        let temp = TempDir::new("nested-engine");
        let root = temp.path().join("workspace");
        write_file(&root, "tests/test_app.py", "");
        write_file(&root, "test_data/app.yaml", "a: 1\n");
        write_file(&root, "engine/autotest.engine.yaml", ENGINE_WITH_PATTERNS);
        write_file(&root, "engine/tests/test_engine.py", "");
        write_file(&root, "engine/test_data/engine.yaml", "b: 2\n");

        let result = scan(&root);

        let engines = result["engines"].as_array().expect("engines");
        assert_eq!(engines.len(), 1);
        assert_eq!(engines[0]["path"], json!("engine"));
        assert_eq!(engines[0]["id"], json!("custom-patterns"));
        for kind in ["testCase", "testData", "code"] {
            for path in paths(&result["suggestions"], kind) {
                assert!(!path.starts_with("engine"), "{kind}: {path}");
            }
        }
        assert_eq!(
            paths(&result["suggestions"], "testCase"),
            vec!["tests".to_string()]
        );
    }

    #[test]
    fn scan_keeps_the_root_when_the_project_itself_is_an_engine() {
        let temp = TempDir::new("engine-root");
        let root = temp.path().join("engine-project");
        write_file(&root, "autotest.engine.yaml", ENGINE_WITH_PATTERNS);
        write_file(&root, "tests/test_login.py", "");
        write_file(&root, "data/login.yml", "a: 1\n");
        // 引擎仓库里自带的分析器清单：跳过内容，但不当成另一个可绑定引擎。
        write_file(
            &root,
            "analyzer/autotest.engine.yaml",
            &ENGINE_WITH_PATTERNS.replace("\"custom-patterns\"", "\"python-ast\""),
        );
        write_file(&root, "analyzer/tests/test_analyzer.py", "");

        let result = scan(&root);

        let engines = result["engines"].as_array().expect("engines");
        assert_eq!(engines.len(), 1);
        assert_eq!(engines[0]["path"], json!("."));
        assert_eq!(
            paths(&result["suggestions"], "testCase").first(),
            Some(&"tests".to_string())
        );
        assert!(paths(&result["suggestions"], "testData").contains(&"data".to_string()));
        // 引擎清单本身是元数据，不能因为它是 .yaml 就变成「测试数据」。
        assert!(!paths(&result["suggestions"], "testData").contains(&".".to_string()));
        assert!(!paths(&result["suggestions"], "testCase")
            .iter()
            .any(|path| path.starts_with("analyzer")));
    }

    #[test]
    fn a_broken_manifest_marks_an_engine_without_counting_it() {
        let temp = TempDir::new("broken-engine");
        let root = temp.path().join("workspace");
        write_file(&root, "tests/test_app.py", "");
        write_file(&root, "engine/autotest.engine.yaml", "not: [valid");
        write_file(&root, "engine/tests/test_engine.py", "");

        let result = scan(&root);

        let engines = result["engines"].as_array().expect("engines");
        assert_eq!(engines.len(), 1);
        assert_eq!(engines[0]["path"], json!("engine"));
        assert_eq!(engines[0]["id"], Value::Null);
        assert_eq!(engines[0]["error"], json!("引擎清单无法读取"));
        assert_eq!(
            paths(&result["suggestions"], "testCase"),
            vec!["tests".to_string()]
        );
    }

    #[test]
    fn pytest_detection_prefers_a_pytest_config_marker() {
        let temp = TempDir::new("pytest-marker");
        let root = temp.path().join("proj");
        write_file(&root, "pytest.ini", "[pytest]\naddopts = -q\n");
        write_file(
            &root,
            "tests/test_user.py",
            "def test_create_user():\n    assert True\n",
        );
        write_file(&root, "test_data/cases/login.yaml", "user: admin\n");

        let result = scan(&root);
        let detected = &result["pytest"];

        assert_eq!(detected["detected"], json!(true));
        assert_eq!(detected["confidence"], json!("high"));
        assert!(detected["evidence"]
            .as_array()
            .expect("evidence")
            .contains(&json!("pytest.ini")));
        assert!(detected["testDirs"]
            .as_array()
            .expect("testDirs")
            .contains(&json!("tests")));
    }

    #[test]
    fn pytest_detection_reads_a_pyproject_section() {
        let temp = TempDir::new("pytest-pyproject");
        let root = temp.path().join("proj");
        write_file(
            &root,
            "pyproject.toml",
            "[project]\nname = 'x'\n\n[tool.pytest.ini_options]\naddopts = '-q'\n",
        );
        write_file(&root, "tests/test_a.py", "");

        let result = scan(&root);

        assert_eq!(result["pytest"]["confidence"], json!("high"));
        assert_eq!(result["pytest"]["evidence"], json!(["pyproject.toml"]));
    }

    #[test]
    fn pytest_config_files_without_a_repo_marker_stay_medium() {
        // Python parity: only `pyproject.toml` is both a repo marker and a pytest
        // config file, so a `[pytest]` block in tox.ini/setup.cfg is not "high".
        for (label, file, text) in [
            ("tox", "tox.ini", "[pytest]\naddopts = -q\n"),
            ("setup-cfg", "setup.cfg", "[tool:pytest]\naddopts = -q\n"),
        ] {
            let temp = TempDir::new(label);
            let root = temp.path().join("proj");
            write_file(&root, file, text);
            write_file(&root, "tests/test_a.py", "");

            let result = scan(&root);

            assert_eq!(result["pytest"]["confidence"], json!("medium"), "{file}");
            assert_eq!(
                result["pytest"]["evidence"],
                json!(["1 个 pytest 用例文件"]),
                "{file}"
            );
        }
    }

    #[test]
    fn pytest_section_false_positives_stay_medium() {
        for (label, text) in [
            ("no-section", "[project]\nname = 'x'\n"),
            ("wrong-section", "[tool.pytestfoo]\nx = 1\n"),
        ] {
            let temp = TempDir::new(label);
            let root = temp.path().join("proj");
            write_file(&root, "pyproject.toml", text);
            write_file(&root, "tests/test_a.py", "");

            let result = scan(&root);

            assert_eq!(result["pytest"]["confidence"], json!("medium"), "{label}");
        }
    }

    #[test]
    fn detection_falls_back_to_test_files() {
        let temp = TempDir::new("pytest-medium");
        let root = temp.path().join("proj");
        write_file(&root, "tests/test_a.py", "");

        let result = detect_pytest(
            &root,
            &[DirRecord {
                path: "tests".to_string(),
                test_files: 1,
                files: 1,
                ..DirRecord::default()
            }],
        );

        assert_eq!(result["detected"], json!(true));
        assert_eq!(result["confidence"], json!("medium"));
        assert_eq!(result["evidence"], json!(["1 个 pytest 用例文件"]));
    }

    #[test]
    fn detect_pytest_direct_records_match_python() {
        let temp = TempDir::new("detect-direct");
        let root = temp.path().to_path_buf();
        let records = [
            DirRecord::default(),
            DirRecord {
                path: "tests".to_string(),
                files: 3,
                test_files: 2,
                test_markers: vec!["conftest.py".to_string(), "tox.ini".to_string()],
                markers: vec!["tox.ini".to_string()],
                ..DirRecord::default()
            },
            DirRecord {
                path: "tests/api".to_string(),
                files: 2,
                test_files: 1,
                test_markers: vec!["pytest.ini".to_string()],
                ..DirRecord::default()
            },
        ];

        let result = detect_pytest(&root, &records);

        assert_eq!(
            result,
            json!({
                "detected": true,
                "confidence": "high",
                "evidence": ["tests/conftest.py", "tests/api/pytest.ini"],
                "testFiles": 3,
                "testDirs": ["tests", "tests/api"]
            })
        );
    }

    #[test]
    fn detection_ignores_a_plain_python_directory() {
        let temp = TempDir::new("plain");
        let root = temp.path().join("plain");
        write_file(&root, "main.py", "print('hi')\n");
        write_file(&root, "tests/.keep", "");

        assert_eq!(scan(&root)["pytest"]["detected"], json!(false));
        assert_eq!(scan(&root)["pytest"]["confidence"], json!("none"));
        assert_eq!(scan(&root)["pytest"]["evidence"], json!([]));
    }

    #[test]
    fn metadata_files_are_never_test_data() {
        let temp = TempDir::new("data-ignore");
        let root = temp.path().join("workspace");
        for name in [
            "package.json",
            "package-lock.json",
            "pnpm-lock.yaml",
            "tsconfig.json",
            "Cargo.lock",
            "autotest.engine.yaml",
            "autotest.project.yaml",
            "pyproject.toml",
        ] {
            let text = if name.ends_with(".json") {
                "{}\n"
            } else {
                "a: 1\n"
            };
            write_file(&root, name, text);
        }
        write_file(&root, "test_data/keep.csv", "a,b\n1,2\n");

        let result = scan(&root);

        assert_eq!(
            paths(&result["suggestions"], "testData"),
            vec!["test_data".to_string()]
        );
        let code = result["suggestions"]["code"]
            .as_array()
            .expect("code")
            .iter()
            .find(|item| item["path"] == ".")
            .expect("root code candidate");
        assert_eq!(code["files"], json!(8));
        let code_reason = code["reason"].as_str().unwrap_or_default();
        assert!(code_reason.contains("package.json"));
        assert!(code_reason.contains("pyproject.toml"));
        // 引擎清单存在但坏了：报告 error，不把引擎内容当项目内容。
        assert_eq!(result["engines"][0]["error"], json!("引擎清单无法读取"));
    }

    #[test]
    fn pytest_section_probe_matches_the_python_regex() {
        let temp = TempDir::new("section");
        let cases = [
            ("ini", "[pytest]\naddopts = -q\n", true),
            ("tool-dot", "\n  [tool.pytest.ini_options]\nx = 1\n", true),
            ("tool-colon", "[tool:pytest]\n", true),
            ("suffix", "[pytest.ini_options]\n", true),
            ("not-line-start", "x = 1 [pytest]\n", false),
            ("not-word-boundary", "[pytestfoo]\n", false),
            ("comment", "# [pytest]\n", false),
            ("short", "no section here\n", false),
        ];
        for (label, text, expected) in cases {
            let path = temp.path().join(format!("{label}.ini"));
            std::fs::write(&path, text).expect("write config");
            assert_eq!(has_pytest_section(&path), expected, "{label}");
        }
        // Bounded read: a section after the 64k-character window is not seen.
        let path = temp.path().join("long.ini");
        let mut text = String::from("x = 1\n");
        text.push_str(&"a".repeat(70_000));
        text.push_str("\n[pytest]\n");
        std::fs::write(&path, text).expect("write long config");
        assert!(!has_pytest_section(&path));
        // Invalid UTF-8 is replaced, not an error.
        let path = temp.path().join("invalid.ini");
        std::fs::write(&path, b"\xff\xfe\n[pytest]\n").expect("write invalid utf-8");
        assert!(has_pytest_section(&path));
    }

    #[test]
    fn scan_is_bounded_by_depth() {
        let temp = TempDir::new("depth");
        let root = temp.path().join("workspace");
        write_file(&root, "test_top.py", "");
        write_file(&root, "a/b/c/test_deep.py", "");
        write_file(&root, "a/b/c/d/test_deeper.py", "");

        let result = scan(&root);
        let test_cases = paths(&result["suggestions"], "testCase");

        assert_eq!(result["scanned"], json!(4));
        assert!(test_cases.contains(&".".to_string()));
        assert!(test_cases.contains(&"a/b/c".to_string()));
        assert!(!test_cases.contains(&"a/b/c/d".to_string()));
        assert!(!test_cases.iter().any(|path| path.contains("/d")));
    }

    #[test]
    fn scan_truncates_at_max_dirs() {
        let temp = TempDir::new("truncation");
        let root = temp.path().join("workspace");
        std::fs::create_dir_all(&root).expect("root");
        for index in 0..(MAX_DIRS + 5) {
            std::fs::create_dir_all(root.join(format!("d{index:03}"))).expect("child dir");
        }

        let result = scan(&root);

        assert_eq!(result["scanned"], json!(MAX_DIRS));
        assert_eq!(result["truncated"], json!(true));
        assert_eq!(result["suggestions"]["testCase"], json!([]));
    }

    #[test]
    fn scan_truncates_at_max_entries() {
        let temp = TempDir::new("entry-budget");
        let root = temp.path().join("workspace");
        std::fs::create_dir_all(&root).expect("root");
        for index in 0..=MAX_ENTRIES {
            std::fs::File::create(root.join(format!("f{index:05}.txt"))).expect("file");
        }

        let result = scan(&root);

        // One directory is described; the budget is checked after it.
        assert_eq!(result["scanned"], json!(1));
        assert_eq!(result["truncated"], json!(true));
        assert_eq!(result["suggestions"]["testCase"], json!([]));
    }

    #[test]
    fn scan_tolerates_a_missing_or_non_directory_root() {
        let temp = TempDir::new("robust");
        let missing = temp.path().join("nope");
        let mut result = scan(&missing);
        normalize_root(&mut result, &missing.to_string_lossy());
        assert_eq!(result["scanned"], json!(1));
        assert_eq!(result["truncated"], json!(false));
        assert_eq!(result["suggestions"]["testCase"], json!([]));
        assert_eq!(result["pytest"]["detected"], json!(false));

        let file = temp.path().join("not-a-dir.txt");
        std::fs::write(&file, "x").expect("file");
        let result = scan(&file);
        assert_eq!(result["scanned"], json!(1));
        assert_eq!(result["suggestions"]["code"], json!([]));
    }

    #[test]
    fn find_project_engine_finds_a_vendored_engine() {
        let temp = TempDir::new("find-vendored");
        let root = temp.path().join("workspace");
        write_file(&root, "tests/test_app.py", "");
        write_file(
            &root,
            "tools/engine/autotest.engine.yaml",
            &ENGINE_WITH_PATTERNS.replace("\"custom-patterns\"", "\"vendored\""),
        );
        write_file(
            &root,
            "tools/engine/nested/autotest.engine.yaml",
            &ENGINE_WITH_PATTERNS.replace("\"custom-patterns\"", "\"inner\""),
        );

        let found = find_project_engine(&root, "vendored").expect("vendored engine");
        assert_eq!(found["path"], json!("tools/engine"));
        assert_eq!(found["id"], json!("vendored"));
        assert_eq!(found["name"], json!("Custom patterns"));
        assert_eq!(found["version"], json!("1.0.0"));
        assert_eq!(found["kind"], json!("project"));
        let directory = found["directory"].as_str().expect("directory");
        let expected = canonicalize_lenient(&root.join("tools").join("engine")).expect("canonical");
        assert_eq!(directory, expected.to_string_lossy());

        // Engine internals are not searched further.
        assert!(find_project_engine(&root, "inner").is_none());
        assert!(find_project_engine(&root, "missing").is_none());
    }

    #[test]
    fn find_project_engine_matches_the_project_root() {
        let temp = TempDir::new("find-root");
        let root = temp.path().join("self-engine");
        write_file(&root, "autotest.engine.yaml", ENGINE_WITH_PATTERNS);
        write_file(&root, "tests/test_a.py", "");

        let found = find_project_engine(&root, "custom-patterns").expect("root engine");
        assert_eq!(found["path"], json!("."));
        assert_eq!(found["id"], json!("custom-patterns"));
        let directory = found["directory"].as_str().expect("directory");
        let expected = canonicalize_lenient(&root).expect("canonical");
        assert_eq!(directory, expected.to_string_lossy());
    }

    #[test]
    fn find_project_engine_is_bounded_and_ignores_broken_manifests() {
        let temp = TempDir::new("find-bounds");
        let root = temp.path().join("workspace");
        write_file(
            &root,
            "a/b/c/autotest.engine.yaml",
            &ENGINE_WITH_PATTERNS.replace("\"custom-patterns\"", "\"shallow\""),
        );
        write_file(
            &root,
            "a/b/c/d/autotest.engine.yaml",
            &ENGINE_WITH_PATTERNS.replace("\"custom-patterns\"", "\"too-deep\""),
        );

        assert!(find_project_engine(&root, "shallow").is_some());
        assert!(find_project_engine(&root, "too-deep").is_none());

        let broken = temp.path().join("broken");
        write_file(&broken, "engine/autotest.engine.yaml", "not: [valid");
        assert!(find_project_engine(&broken, "anything").is_none());
    }
}
