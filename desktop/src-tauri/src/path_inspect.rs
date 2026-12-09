//! 项目路径的自动识别。
//!
//! 项目配置只保存「路径」本身，语言引擎、测试框架与数据格式不让人工选择：
//! 保存路径后由这里扫描目录，把可验证的事实（文件扩展名、清单文件、测试配置）
//! 汇总成标签返回。识别结果是临时状态，不写回配置——目录内容会变，持久化一份
//! 过期结论比每次重新扫描更容易误导。
//!
//! 扫描是只读、有上限的：深度 6 层、最多 5000 个条目、跳过 node_modules /
//! .venv 等依赖目录，避免把整个仓库或用户主目录扫穿。

use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Component, Path, PathBuf};

use serde::Serialize;
use tauri::{AppHandle, Manager};

/// 单次扫描最多访问的目录条目（文件 + 目录）。
const MAX_ENTRIES: usize = 5_000;
/// 目录递归深度上限；测试目录通常不会更深。
const MAX_DEPTH: usize = 6;
/// 每个标签最多保留的证据路径条数。
const MAX_EVIDENCE: usize = 4;
/// 清单文件超过 128KB 时跳过读取：足够判断依赖，又不会把大文件读进内存。
const MAX_MANIFEST_BYTES: u64 = 128 * 1024;
/// 自动发现路径时的递归深度与条目上限；只做推荐，不需要扫完整棵树。
const DISCOVERY_MAX_DEPTH: usize = 6;
const DISCOVERY_MAX_ENTRIES: usize = 3_000;
const DISCOVERY_MAX_CODE: usize = 4;
const DISCOVERY_MAX_DATA: usize = 2;
const DISCOVERY_MAX_TEST: usize = 2;

/// 不计入扫描的目录：依赖、缓存、构建产物，内容不代表本项目。
const IGNORED_DIRS: &[&str] = &[
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "bower_components",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    ".nox",
    "dist",
    "build",
    "target",
    "out",
    "coverage",
    "htmlcov",
    ".next",
    ".nuxt",
    ".turbo",
    ".cache",
    ".idea",
    ".vscode",
    ".gradle",
    ".mvn",
    "vendor",
    "pods",
    ".webview2",
];

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct InspectError {
    pub code: String,
    pub message: String,
    pub detail: Option<String>,
}

impl InspectError {
    fn new(code: &str, message: impl Into<String>, detail: Option<String>) -> Self {
        Self {
            code: code.into(),
            message: message.into(),
            detail,
        }
    }
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DetectionTag {
    pub id: String,
    pub label: String,
    /// 命中的文件数；清单文件命中也记 1。
    pub file_count: usize,
    /// 相对被扫描目录的证据路径，最多 `MAX_EVIDENCE` 条。
    pub evidence: Vec<String>,
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PathInspection {
    /// ok / warning / error；warning 表示目录可读但没有识别到该类型的内容。
    pub status: &'static str,
    pub resolved_path: String,
    pub exists: bool,
    pub is_directory: bool,
    pub file_count: usize,
    pub truncated: bool,
    pub languages: Vec<DetectionTag>,
    pub frameworks: Vec<DetectionTag>,
    pub data_formats: Vec<DetectionTag>,
    pub warnings: Vec<String>,
    pub message: String,
}

/// 自动发现的一条候选路径；只作为新建项目 / 空项目的推荐，用户仍可修改。
#[derive(Debug, Serialize, Clone)]
#[serde(rename_all = "camelCase")]
pub struct DiscoveredPath {
    pub kind: &'static str,
    pub name: String,
    pub path: String,
    pub reason: String,
    pub file_count: usize,
}

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DiscoveryResult {
    pub resolved_root: String,
    pub scan_root: String,
    pub candidates: Vec<DiscoveredPath>,
    pub warnings: Vec<String>,
    pub truncated: bool,
}

/// 扫描项目路径并识别语言 / 测试框架 / 数据格式。
#[tauri::command]
pub async fn inspect_project_path(
    app: AppHandle,
    root_path: String,
    base_path: String,
    path: String,
    kind: String,
) -> Result<PathInspection, InspectError> {
    if !matches!(kind.as_str(), "code" | "testData" | "testCase") {
        return Err(InspectError::new("E_SCHEMA", "未知的路径类型", Some(kind)));
    }

    // 目录遍历是阻塞 IO，不能占住 async 运行时线程。
    let handle = app.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let base = resolve_base(&handle, &root_path);
        inspect_target_with_base(&base, &base_path, &path, &kind)
    })
    .await
    .map_err(|error| InspectError::new("E_IO", "自动检测线程异常退出", Some(error.to_string())))
}

/// 扫描项目根目录，推荐代码 / 测试数据 / 测试用例路径。
///
/// 新克隆的项目通常还没有任何路径配置；这里按常见目录名与文件构成给出候选，
/// 用户可以直接采用，也可以修改。结果不写回配置。
#[tauri::command]
pub async fn discover_project_paths(
    app: AppHandle,
    root_path: String,
    scan_path: String,
) -> Result<DiscoveryResult, InspectError> {
    let handle = app.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let project_root = resolve_base(&handle, &root_path);
        let scan_root = resolve_scan_root(&project_root, &scan_path);
        let mut result = discover_target(&scan_root)?;
        rebase_discovery(&mut result, &project_root, &scan_root);
        Ok(result)
    })
    .await
    .map_err(|error| InspectError::new("E_IO", "路径发现线程异常退出", Some(error.to_string())))?
}

/// 项目根路径解析：`.` 表示当前工作区（开发态是仓库根），绝对路径原样使用，
/// 相对路径按工作区拼接。
fn resolve_base(app: &AppHandle, root_path: &str) -> PathBuf {
    let trimmed = root_path.trim();
    let raw = Path::new(trimmed);
    let base = if trimmed.is_empty() || raw == Path::new(".") {
        repo_root(app)
    } else if raw.is_absolute() {
        raw.to_path_buf()
    } else {
        repo_root(app).join(raw)
    };
    lexical_normalize(&base)
}

/// 工作区根目录：显式环境变量 → 开发态仓库根 → 打包资源目录 → 当前目录。
fn repo_root(app: &AppHandle) -> PathBuf {
    if let Ok(raw) = std::env::var("AUTOTEST_REPO_ROOT") {
        let path = PathBuf::from(raw);
        if path.is_dir() {
            return path;
        }
    }

    // 开发态：CARGO_MANIFEST_DIR = desktop/src-tauri，上两级是仓库根。
    #[cfg(debug_assertions)]
    {
        let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
        if let Some(repo) = manifest.parent().and_then(Path::parent) {
            if repo.is_dir() {
                return repo.to_path_buf();
            }
        }
    }

    if let Ok(resources) = app.path().resource_dir() {
        if resources.is_dir() {
            return resources;
        }
    }

    std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."))
}

/// 只做词法规范化：不要求目标存在，因此缺失路径也能给出可读的 resolvedPath。
fn lexical_normalize(path: &Path) -> PathBuf {
    let mut out = PathBuf::new();
    for component in path.components() {
        match component {
            Component::Prefix(prefix) => out.push(prefix.as_os_str()),
            Component::RootDir => out.push(std::path::MAIN_SEPARATOR.to_string()),
            Component::CurDir => {}
            Component::ParentDir => {
                out.pop();
            }
            Component::Normal(part) => out.push(part),
        }
    }
    out
}

fn display_path(path: &Path) -> String {
    path.to_string_lossy().replace('\\', "/")
}

fn error_inspection(
    target: &Path,
    exists: bool,
    is_directory: bool,
    message: &str,
) -> PathInspection {
    PathInspection {
        status: "error",
        resolved_path: display_path(target),
        exists,
        is_directory,
        file_count: 0,
        truncated: false,
        languages: Vec::new(),
        frameworks: Vec::new(),
        data_formats: Vec::new(),
        warnings: Vec::new(),
        message: message.to_owned(),
    }
}

fn inspect_target(base: &Path, raw_path: &str, kind: &str) -> PathInspection {
    inspect_target_with_base(base, "", raw_path, kind)
}

/// `base_path` 为空时相对路径按项目根解析；非空时按独立基准目录解析。
fn inspect_target_with_base(
    base: &Path,
    base_path: &str,
    raw_path: &str,
    kind: &str,
) -> PathInspection {
    let raw = Path::new(raw_path.trim());
    let joined = if raw.is_absolute() {
        raw.to_path_buf()
    } else if base_path.trim().is_empty() {
        base.join(raw)
    } else {
        let raw_base = Path::new(base_path.trim());
        let resolved_base = if raw_base.is_absolute() {
            raw_base.to_path_buf()
        } else {
            base.join(raw_base)
        };
        resolved_base.join(raw)
    };
    let target = lexical_normalize(&joined);

    let metadata = match fs::metadata(&target) {
        Ok(metadata) => metadata,
        Err(error) => {
            let message = if error.kind() == std::io::ErrorKind::NotFound {
                "路径不存在，无法自动识别".to_owned()
            } else {
                format!("无法访问路径：{error}")
            };
            return error_inspection(&target, false, false, &message);
        }
    };

    if !metadata.is_dir() {
        return error_inspection(&target, true, false, "路径不是目录；项目路径需要指向文件夹");
    }

    let scan = scan_tree(&target);

    let mut languages = Vec::new();
    let mut frameworks = Vec::new();
    let mut data_formats = Vec::new();

    for (id, label) in LANGUAGE_LABELS {
        if let Some(tag) = scan.languages.tag(id, label) {
            languages.push(tag);
        }
    }
    for (id, label) in FRAMEWORK_LABELS {
        if let Some(tag) = scan.frameworks.tag(id, label) {
            frameworks.push(tag);
        }
    }
    for (id, label) in DATA_FORMAT_LABELS {
        if let Some(tag) = scan.data_formats.tag(id, label) {
            data_formats.push(tag);
        }
    }

    sort_tags(&mut languages);
    sort_tags(&mut frameworks);
    sort_tags(&mut data_formats);

    let primary_empty = match kind {
        "code" => languages.is_empty(),
        "testData" => data_formats.is_empty(),
        _ => frameworks.is_empty(),
    };

    let mut warnings = scan.warnings;
    if scan.truncated {
        warnings.push(format!(
            "目录内容超过 {MAX_ENTRIES} 个条目，只扫描了前一部分"
        ));
    }
    if primary_empty {
        warnings.push(empty_hint(kind).to_owned());
    }

    let message = if primary_empty {
        empty_hint(kind).to_owned()
    } else {
        let labels: Vec<&str> = match kind {
            "code" => languages.iter().map(|tag| tag.label.as_str()).collect(),
            "testData" => data_formats.iter().map(|tag| tag.label.as_str()).collect(),
            _ => frameworks.iter().map(|tag| tag.label.as_str()).collect(),
        };
        format!("识别到 {}", labels.join("、"))
    };

    PathInspection {
        status: if primary_empty { "warning" } else { "ok" },
        resolved_path: display_path(&target),
        exists: true,
        is_directory: true,
        file_count: scan.file_count,
        truncated: scan.truncated,
        languages,
        frameworks,
        data_formats,
        warnings,
        message,
    }
}

fn empty_hint(kind: &str) -> &'static str {
    match kind {
        "code" => "未发现可识别的源码文件（Python / TypeScript / JavaScript / Java / Go）",
        "testData" => "未发现可识别的数据文件（YAML / JSON / CSV / Excel / SQL）",
        _ => "未发现测试框架标记（pytest / Playwright / Jest / Vitest / JUnit / Go testing）",
    }
}

fn sort_tags(tags: &mut [DetectionTag]) {
    tags.sort_by(|left, right| {
        right
            .file_count
            .cmp(&left.file_count)
            .then_with(|| left.label.cmp(&right.label))
    });
}

// 标签顺序固定，前端按这个顺序展示；未知标签不会出现。
const LANGUAGE_LABELS: &[(&str, &str)] = &[
    ("python", "Python"),
    ("typescript", "TypeScript"),
    ("javascript", "JavaScript"),
    ("java", "Java"),
    ("go", "Go"),
];

const FRAMEWORK_LABELS: &[(&str, &str)] = &[
    ("pytest", "pytest"),
    ("playwright", "Playwright"),
    ("jest", "Jest"),
    ("vitest", "Vitest"),
    ("junit", "JUnit"),
    ("go-test", "Go testing"),
    ("test-files", "测试文件"),
];

const DATA_FORMAT_LABELS: &[(&str, &str)] = &[
    ("yaml", "YAML"),
    ("json", "JSON"),
    ("csv", "CSV"),
    ("excel", "Excel"),
    ("sql", "SQL"),
];

#[derive(Default)]
struct TagAccum {
    count: usize,
    evidence: Vec<String>,
}

impl TagAccum {
    fn record(&mut self, evidence: &str, count: usize) {
        self.count += count;
        if self.evidence.len() < MAX_EVIDENCE && !self.evidence.iter().any(|item| item == evidence)
        {
            self.evidence.push(evidence.to_owned());
        }
    }
}

#[derive(Default)]
struct Tally {
    tags: BTreeMap<&'static str, TagAccum>,
}

impl Tally {
    /// 命中若干文件：计数累加。
    fn hit(&mut self, id: &'static str, evidence: &str) {
        self.tags.entry(id).or_default().record(evidence, 1);
    }

    /// 只凭清单文件确认存在：至少记 1，但不重复累加。
    fn ensure(&mut self, id: &'static str, evidence: &str) {
        let tag = self.tags.entry(id).or_default();
        if tag.count == 0 {
            tag.count = 1;
        }
        tag.record(evidence, 0);
    }

    fn tag(&self, id: &str, label: &str) -> Option<DetectionTag> {
        self.tags.get(id).map(|tag| DetectionTag {
            id: id.to_owned(),
            label: label.to_owned(),
            file_count: tag.count,
            evidence: tag.evidence.clone(),
        })
    }

    fn is_empty(&self) -> bool {
        self.tags.is_empty()
    }

    fn has(&self, id: &str) -> bool {
        self.tags.contains_key(id)
    }
}

struct ScanResult {
    languages: Tally,
    frameworks: Tally,
    data_formats: Tally,
    file_count: usize,
    truncated: bool,
    warnings: Vec<String>,
}

struct Manifest {
    name: String,
    relative: String,
    path: PathBuf,
}

fn scan_tree(root: &Path) -> ScanResult {
    let mut result = ScanResult {
        languages: Tally::default(),
        frameworks: Tally::default(),
        data_formats: Tally::default(),
        file_count: 0,
        truncated: false,
        warnings: Vec::new(),
    };
    let mut manifests: Vec<Manifest> = Vec::new();
    let mut js_test_files = 0usize;
    let mut js_test_evidence: Option<String> = None;
    let mut entries = 0usize;
    let mut stack: Vec<(PathBuf, usize)> = vec![(root.to_path_buf(), 0)];

    'walk: while let Some((dir, depth)) = stack.pop() {
        let read_dir = match fs::read_dir(&dir) {
            Ok(read_dir) => read_dir,
            Err(error) => {
                result.warnings.push(format!(
                    "无法读取 {}：{error}",
                    display_relative(root, &dir)
                ));
                continue;
            }
        };

        let mut children: Vec<_> = read_dir.filter_map(Result::ok).collect();
        children.sort_by_key(|entry| entry.file_name());

        for entry in children {
            entries += 1;
            if entries > MAX_ENTRIES {
                result.truncated = true;
                break 'walk;
            }

            let file_type = match entry.file_type() {
                Ok(file_type) => file_type,
                Err(_) => continue,
            };
            let name = entry.file_name().to_string_lossy().to_string();
            let lower = name.to_ascii_lowercase();
            let path = entry.path();
            let relative = display_relative(root, &path);

            if file_type.is_dir() {
                // 不跟随符号链接目录，避免环；忽略依赖与缓存目录。
                if !file_type.is_symlink()
                    && depth < MAX_DEPTH
                    && !IGNORED_DIRS.contains(&lower.as_str())
                    && !lower.starts_with('.')
                {
                    stack.push((path, depth + 1));
                }
                continue;
            }

            if !file_type.is_file() {
                continue;
            }

            result.file_count += 1;
            let extension = path
                .extension()
                .and_then(|value| value.to_str())
                .unwrap_or("")
                .to_ascii_lowercase();

            match extension.as_str() {
                "py" => {
                    result.languages.hit("python", &relative);
                    if lower.starts_with("test_") || lower.ends_with("_test.py") {
                        result.frameworks.hit("pytest", &relative);
                    }
                }
                "ts" | "tsx" | "mts" | "cts" => {
                    result.languages.hit("typescript", &relative);
                    if lower.ends_with(".test.ts")
                        || lower.ends_with(".test.tsx")
                        || lower.ends_with(".spec.ts")
                        || lower.ends_with(".spec.tsx")
                    {
                        js_test_files += 1;
                        js_test_evidence.get_or_insert_with(|| relative.clone());
                    }
                }
                "js" | "jsx" | "mjs" | "cjs" => {
                    result.languages.hit("javascript", &relative);
                    if lower.ends_with(".test.js")
                        || lower.ends_with(".test.jsx")
                        || lower.ends_with(".spec.js")
                        || lower.ends_with(".spec.jsx")
                    {
                        js_test_files += 1;
                        js_test_evidence.get_or_insert_with(|| relative.clone());
                    }
                }
                "java" => {
                    result.languages.hit("java", &relative);
                    if lower.ends_with("test.java") {
                        result.frameworks.hit("junit", &relative);
                    }
                }
                "go" => {
                    result.languages.hit("go", &relative);
                    if lower.ends_with("_test.go") {
                        result.frameworks.hit("go-test", &relative);
                    }
                }
                "yaml" | "yml" => result.data_formats.hit("yaml", &relative),
                "json" => result.data_formats.hit("json", &relative),
                "csv" | "tsv" => result.data_formats.hit("csv", &relative),
                "xlsx" | "xls" | "xlsm" | "xlsb" => result.data_formats.hit("excel", &relative),
                "sql" => result.data_formats.hit("sql", &relative),
                _ => {}
            }

            if is_manifest(&lower) {
                manifests.push(Manifest {
                    name: lower.clone(),
                    relative: relative.clone(),
                    path,
                });
            }
            if lower == "conftest.py" || lower == "pytest.ini" || lower == "tox.ini" {
                result.frameworks.ensure("pytest", &relative);
            }
            if lower.starts_with("playwright.config.") {
                result.frameworks.ensure("playwright", &relative);
            }
            if lower.starts_with("jest.config.") {
                result.frameworks.ensure("jest", &relative);
            }
            if lower.starts_with("vitest.config.") {
                result.frameworks.ensure("vitest", &relative);
            }
        }
    }

    apply_manifests(&mut result, &manifests);

    // 只有测试文件、没有任何框架标记时，给出一个诚实的兜底标签，
    // 避免把“有测试但没有配置”误报成“没有测试”。
    if result.frameworks.is_empty() && js_test_files > 0 {
        result.frameworks.ensure(
            "test-files",
            js_test_evidence.as_deref().unwrap_or("*.test.* / *.spec.*"),
        );
    }

    result
}

fn is_manifest(name: &str) -> bool {
    matches!(
        name,
        "pyproject.toml"
            | "setup.py"
            | "setup.cfg"
            | "requirements.txt"
            | "pipfile"
            | "package.json"
            | "tsconfig.json"
            | "pom.xml"
            | "build.gradle"
            | "build.gradle.kts"
            | "go.mod"
    )
}

fn apply_manifests(result: &mut ScanResult, manifests: &[Manifest]) {
    let names: BTreeSet<&str> = manifests.iter().map(|item| item.name.as_str()).collect();

    for manifest in manifests {
        let content = if needs_content(&manifest.name) {
            read_manifest(&manifest.path)
        } else {
            String::new()
        };

        match manifest.name.as_str() {
            "pyproject.toml" | "setup.py" | "setup.cfg" | "requirements.txt" | "pipfile" => {
                result.languages.ensure("python", &manifest.relative);
                if content.contains("pytest") {
                    result.frameworks.ensure("pytest", &manifest.relative);
                }
            }
            "tsconfig.json" => {
                result.languages.ensure("typescript", &manifest.relative);
            }
            "package.json" => {
                if content.contains("@playwright/test") || content.contains("\"playwright\"") {
                    result.frameworks.ensure("playwright", &manifest.relative);
                }
                if content.contains("\"jest\"") {
                    result.frameworks.ensure("jest", &manifest.relative);
                }
                if content.contains("\"vitest\"") {
                    result.frameworks.ensure("vitest", &manifest.relative);
                }
                if names.contains("tsconfig.json") || result.languages.has("typescript") {
                    result.languages.ensure("typescript", &manifest.relative);
                } else {
                    result.languages.ensure("javascript", &manifest.relative);
                }
            }
            "pom.xml" | "build.gradle" | "build.gradle.kts" => {
                result.languages.ensure("java", &manifest.relative);
                if content.to_ascii_lowercase().contains("junit") {
                    result.frameworks.ensure("junit", &manifest.relative);
                }
            }
            "go.mod" => result.languages.ensure("go", &manifest.relative),
            _ => {}
        }
    }
}

fn needs_content(name: &str) -> bool {
    matches!(
        name,
        "pyproject.toml"
            | "setup.py"
            | "setup.cfg"
            | "package.json"
            | "pom.xml"
            | "build.gradle"
            | "build.gradle.kts"
    )
}

fn read_manifest(path: &Path) -> String {
    let metadata = match fs::metadata(path) {
        Ok(metadata) => metadata,
        Err(_) => return String::new(),
    };
    if metadata.len() > MAX_MANIFEST_BYTES {
        return String::new();
    }
    fs::read_to_string(path).unwrap_or_default()
}

/// 证据路径统一用 `/`，并且只显示相对扫描根的一小段。
fn display_relative(root: &Path, path: &Path) -> String {
    let relative = path.strip_prefix(root).unwrap_or(path);
    display_path(relative)
}

const CODE_DIR_NAMES: &[&str] = &["src", "source", "lib", "app", "cmd", "internal", "pkg"];

const TEST_DIR_NAMES: &[&str] = &[
    "tests",
    "test",
    "spec",
    "specs",
    "e2e",
    "unit",
    "integration",
    "__tests__",
    "testcases",
    "test_cases",
];

const DATA_DIR_NAMES: &[&str] = &[
    "test_data",
    "testdata",
    "test-data",
    "data",
    "fixtures",
    "fixture",
    "datasets",
];

/// 一个目录（含子孙文件）的累计统计。
#[derive(Default, Clone)]
struct DirAccum {
    depth: usize,
    source: BTreeMap<&'static str, usize>,
    tests: usize,
    data: BTreeMap<&'static str, usize>,
    has_test_config: bool,
}

impl DirAccum {
    fn source_total(&self) -> usize {
        self.source.values().sum()
    }

    fn non_test_source(&self) -> usize {
        self.source_total().saturating_sub(self.tests)
    }

    fn data_total(&self) -> usize {
        self.data.values().sum()
    }

    fn add(&mut self, class: &FileClass) {
        if let Some(language) = class.language {
            *self.source.entry(language).or_default() += 1;
        }
        if class.is_test {
            self.tests += 1;
        }
        if let Some(format) = class.data {
            *self.data.entry(format).or_default() += 1;
        }
        if class.test_config {
            self.has_test_config = true;
        }
    }
}

struct FileClass {
    language: Option<&'static str>,
    data: Option<&'static str>,
    is_test: bool,
    test_config: bool,
}

fn is_ignored_dir(name: &str) -> bool {
    name.starts_with('.') || IGNORED_DIRS.contains(&name)
}

fn dir_name(path: &str) -> &str {
    path.rsplit('/').next().unwrap_or(path)
}

fn is_test_dir_name(name: &str) -> bool {
    TEST_DIR_NAMES.contains(&name)
        || name.starts_with("test")
        || name.ends_with("test")
        || name.contains("_test")
        || name.contains("-test")
}

fn classify_file(name: &str, relative: &str) -> FileClass {
    let ext = name.rsplit_once('.').map(|(_, ext)| ext).unwrap_or("");
    let parts: Vec<&str> = relative.split('/').collect();
    let in_test_dir = parts[..parts.len().saturating_sub(1)]
        .iter()
        .any(|part| TEST_DIR_NAMES.contains(part));

    let test_config = matches!(name, "conftest.py" | "pytest.ini" | "tox.ini")
        || name.starts_with("playwright.config.")
        || name.starts_with("jest.config.")
        || name.starts_with("vitest.config.");

    let is_test_name = name.starts_with("test_")
        || name.ends_with("_test.py")
        || name.ends_with(".test.ts")
        || name.ends_with(".test.tsx")
        || name.ends_with(".test.js")
        || name.ends_with(".test.jsx")
        || name.ends_with(".spec.ts")
        || name.ends_with(".spec.tsx")
        || name.ends_with(".spec.js")
        || name.ends_with(".spec.jsx")
        || name.ends_with("test.java")
        || name.ends_with("_test.go");

    let language = match ext {
        "py" => Some("python"),
        "ts" | "tsx" | "mts" | "cts" => Some("typescript"),
        "js" | "jsx" | "mjs" | "cjs" => Some("javascript"),
        "java" => Some("java"),
        "go" => Some("go"),
        _ => None,
    };

    // 配置类 JSON 不计入测试数据，避免每个前端项目都“发现”一堆 JSON。
    let data = match ext {
        "yaml" | "yml" if name != "pnpm-lock.yaml" => Some("yaml"),
        "json"
            if !matches!(
                name,
                "package.json"
                    | "package-lock.json"
                    | "tsconfig.json"
                    | "jsconfig.json"
                    | "composer.json"
            ) =>
        {
            Some("json")
        }
        "csv" | "tsv" => Some("csv"),
        "xlsx" | "xls" | "xlsm" | "xlsb" => Some("excel"),
        "sql" => Some("sql"),
        _ => None,
    };

    let is_test = language.is_some() && (is_test_name || in_test_dir || test_config);

    FileClass {
        language,
        data,
        is_test,
        test_config,
    }
}

fn resolve_scan_root(project_root: &Path, scan_path: &str) -> PathBuf {
    let trimmed = scan_path.trim();
    if trimmed.is_empty() || trimmed == "." {
        return project_root.to_path_buf();
    }
    let raw = Path::new(trimmed);
    let joined = if raw.is_absolute() {
        raw.to_path_buf()
    } else {
        project_root.join(raw)
    };
    lexical_normalize(&joined)
}

/// 发现结果默认相对扫描根；这里改写成用户可保存的路径。
///
/// - 扫描根就是项目根：保持相对路径；
/// - 扫描根在项目根内：拼上扫描根相对项目的前缀；
/// - 扫描根在项目外：返回绝对路径（绝对路径本来就不依赖项目根）。
fn rebase_discovery(result: &mut DiscoveryResult, project_root: &Path, scan_root: &Path) {
    result.scan_root = display_path(scan_root);
    if scan_root == project_root {
        return;
    }

    if let Ok(relative_scan) = scan_root.strip_prefix(project_root) {
        let prefix = display_path(relative_scan);
        for candidate in &mut result.candidates {
            candidate.path = if candidate.path == "." {
                prefix.clone()
            } else {
                format!("{prefix}/{}", candidate.path)
            };
        }
        return;
    }

    for candidate in &mut result.candidates {
        let absolute = if candidate.path == "." {
            scan_root.to_path_buf()
        } else {
            scan_root.join(&candidate.path)
        };
        candidate.path = display_path(&absolute);
    }
}

fn discover_target(root: &Path) -> Result<DiscoveryResult, InspectError> {
    let metadata = fs::metadata(root).map_err(|error| {
        InspectError::new(
            "E_NO_PROJECT",
            "项目根路径不存在或无法访问",
            Some(format!("{}: {error}", display_path(root))),
        )
    })?;
    if !metadata.is_dir() {
        return Err(InspectError::new(
            "E_NO_PROJECT",
            "项目根路径不是目录",
            Some(display_path(root)),
        ));
    }

    let mut dirs: BTreeMap<String, DirAccum> = BTreeMap::new();
    let mut root_accum = DirAccum::default();
    let mut stack: Vec<(PathBuf, usize)> = vec![(root.to_path_buf(), 0)];
    let mut entries = 0usize;
    let mut truncated = false;
    let mut warnings: Vec<String> = Vec::new();

    'walk: while let Some((dir, depth)) = stack.pop() {
        let read_dir = match fs::read_dir(&dir) {
            Ok(read_dir) => read_dir,
            Err(error) => {
                warnings.push(format!(
                    "无法读取 {}：{error}",
                    display_relative(root, &dir)
                ));
                continue;
            }
        };
        let mut children: Vec<_> = read_dir.filter_map(Result::ok).collect();
        children.sort_by_key(|entry| entry.file_name());

        for entry in children {
            entries += 1;
            if entries > DISCOVERY_MAX_ENTRIES {
                truncated = true;
                break 'walk;
            }

            let file_type = match entry.file_type() {
                Ok(file_type) => file_type,
                Err(_) => continue,
            };
            let name = entry.file_name().to_string_lossy().to_string();
            let lower = name.to_ascii_lowercase();
            let path = entry.path();

            if file_type.is_dir() {
                if !file_type.is_symlink() && depth < DISCOVERY_MAX_DEPTH && !is_ignored_dir(&lower)
                {
                    stack.push((path, depth + 1));
                }
                continue;
            }
            if !file_type.is_file() || lower.starts_with('.') {
                continue;
            }

            let relative = display_relative(root, &path);
            let class = classify_file(&lower, &relative);
            root_accum.add(&class);

            let parts: Vec<&str> = relative.split('/').collect();
            if parts.len() < 2 {
                // 根目录下的文件没有可推荐的子目录；用 "." 作为根目录候选兜底。
                continue;
            }

            for end in (1..parts.len()).rev() {
                let dir_rel = parts[..end].join("/");
                let accum = dirs.entry(dir_rel).or_default();
                accum.depth = end;
                accum.add(&class);
            }
        }
    }

    let mut all: Vec<(String, DirAccum)> = dirs.into_iter().collect();
    all.sort_by(|left, right| {
        left.1
            .depth
            .cmp(&right.1.depth)
            .then_with(|| left.0.cmp(&right.0))
    });

    let mut candidates: Vec<DiscoveredPath> = Vec::new();
    let mut selected: BTreeMap<&'static str, Vec<String>> = BTreeMap::new();

    for (kind, max) in [
        ("code", DISCOVERY_MAX_CODE),
        ("testData", DISCOVERY_MAX_DATA),
        ("testCase", DISCOVERY_MAX_TEST),
    ] {
        let mut picked: Vec<String> = Vec::new();

        for (path, accum) in &all {
            if picked.len() >= max {
                break;
            }
            let name = dir_name(path);
            let matched = match kind {
                "code" => CODE_DIR_NAMES.contains(&name) && accum.non_test_source() > 0,
                "testData" => DATA_DIR_NAMES.contains(&name) && accum.data_total() > 0,
                _ => {
                    let is_test_dir = is_test_dir_name(name) && !DATA_DIR_NAMES.contains(&name);
                    is_test_dir
                        && (accum.tests > 0 || accum.has_test_config || accum.source_total() > 0)
                }
            };
            if !matched || conflicts_with(path, &picked) {
                continue;
            }
            // 同一条目录不跨类型重复推荐。
            if selected
                .values()
                .any(|items| items.iter().any(|item| item == path))
            {
                continue;
            }

            picked.push(path.clone());
            candidates.push(to_discovered(kind, path, accum));
        }

        // 没有常见的 src/lib 目录时，用顶层源码目录兜底（例如 engine/、server/）。
        if kind == "code" && picked.is_empty() {
            for (path, accum) in &all {
                if picked.len() >= 2 {
                    break;
                }
                let name = dir_name(path);
                if accum.depth != 1
                    || accum.non_test_source() < 3
                    || TEST_DIR_NAMES.contains(&name)
                    || DATA_DIR_NAMES.contains(&name)
                {
                    continue;
                }
                picked.push(path.clone());
                candidates.push(to_discovered(kind, path, accum));
            }
        }

        // 极简 / 扁平仓库：源码或测试文件直接在根目录下，用 "." 指向项目根。
        if picked.is_empty()
            && ((kind == "code" && root_accum.non_test_source() > 0)
                || (kind == "testData" && root_accum.data_total() > 0)
                || (kind == "testCase" && (root_accum.tests > 0 || root_accum.has_test_config)))
        {
            picked.push(".".to_owned());
            candidates.push(to_discovered(kind, ".", &root_accum));
        }

        selected.insert(kind, picked);
    }

    if truncated {
        warnings.push(format!(
            "项目目录较大，只扫描了前 {DISCOVERY_MAX_ENTRIES} 个条目"
        ));
    }
    if candidates.is_empty() {
        warnings.push("未发现常见路径，请手动添加".to_owned());
    }

    Ok(DiscoveryResult {
        resolved_root: display_path(root),
        scan_root: display_path(root),
        candidates,
        warnings,
        truncated,
    })
}

fn conflicts_with(path: &str, picked: &[String]) -> bool {
    picked.iter().any(|item| {
        item == path
            || path.starts_with(&format!("{item}/"))
            || item.starts_with(&format!("{path}/"))
    })
}

fn to_discovered(kind: &'static str, path: &str, accum: &DirAccum) -> DiscoveredPath {
    let prefix = match kind {
        "code" => "源码",
        "testData" => "测试数据",
        _ => "测试用例",
    };
    let display = if path == "." { "项目根目录" } else { path };
    let mut name = format!("{prefix} · {display}");
    name = name.chars().take(60).collect();

    DiscoveredPath {
        kind,
        name,
        path: path.to_owned(),
        reason: discovered_reason(kind, accum),
        file_count: match kind {
            "code" => accum.non_test_source(),
            "testData" => accum.data_total(),
            _ => accum.tests.max(if accum.has_test_config { 1 } else { 0 }),
        },
    }
}

fn discovered_reason(kind: &str, accum: &DirAccum) -> String {
    match kind {
        "code" => {
            let (label, count) = top_source(accum).unwrap_or(("源码", accum.non_test_source()));
            format!("包含 {count} 个 {label} 源码文件")
        }
        "testData" => {
            let (label, count) = top_data(accum).unwrap_or(("数据", accum.data_total()));
            format!("包含 {count} 个 {label} 数据文件")
        }
        _ => {
            let count = accum.tests.max(if accum.has_test_config { 1 } else { 0 });
            if accum.has_test_config {
                format!("包含 {count} 个测试文件，并发现测试框架配置")
            } else {
                format!("包含 {count} 个测试文件")
            }
        }
    }
}

fn top_source(accum: &DirAccum) -> Option<(&'static str, usize)> {
    accum
        .source
        .iter()
        .max_by_key(|(_, count)| **count)
        .map(|(id, count)| (language_label(id), *count))
}

fn top_data(accum: &DirAccum) -> Option<(&'static str, usize)> {
    accum
        .data
        .iter()
        .max_by_key(|(_, count)| **count)
        .map(|(id, count)| (data_label(id), *count))
}

fn language_label(id: &str) -> &'static str {
    LANGUAGE_LABELS
        .iter()
        .find(|(key, _)| *key == id)
        .map(|(_, label)| *label)
        .unwrap_or("源码")
}

fn data_label(id: &str) -> &'static str {
    DATA_FORMAT_LABELS
        .iter()
        .find(|(key, _)| *key == id)
        .map(|(_, label)| *label)
        .unwrap_or("数据")
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn temp_dir(name: &str) -> PathBuf {
        let stamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|duration| duration.as_nanos())
            .unwrap_or(0);
        // The OS temp directory can be locked down (this repository's test
        // environment denies writes there); keep test scratch space inside
        // the crate target directory instead.
        let base = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join("path-inspect-tests");
        fs::create_dir_all(&base).expect("创建测试根目录");
        let dir = base.join(format!("{name}-{}-{stamp}", std::process::id()));
        fs::create_dir_all(&dir).expect("创建临时目录");
        dir
    }

    fn write(dir: &Path, relative: &str, body: &str) {
        let path = dir.join(relative);
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent).expect("创建父目录");
        }
        fs::write(path, body).expect("写入测试文件");
    }

    fn tag_ids(tags: &[DetectionTag]) -> Vec<&str> {
        tags.iter().map(|tag| tag.id.as_str()).collect()
    }

    #[test]
    fn detects_python_pytest_and_yaml() {
        let dir = temp_dir("python");
        write(&dir, "src/app.py", "print('hi')");
        write(&dir, "tests/test_app.py", "def test_ok(): pass");
        write(&dir, "pyproject.toml", "[tool.pytest.ini_options]");
        write(&dir, "data/cases.yaml", "cases: []");

        let inspection = inspect_target(&dir, ".", "code");
        assert_eq!(inspection.status, "ok");
        assert_eq!(tag_ids(&inspection.languages), ["python"]);
        assert_eq!(tag_ids(&inspection.frameworks), ["pytest"]);
        assert_eq!(tag_ids(&inspection.data_formats), ["yaml"]);
        assert!(inspection.file_count >= 4);

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn detects_typescript_playwright() {
        let dir = temp_dir("ts");
        write(
            &dir,
            "package.json",
            r#"{"devDependencies":{"@playwright/test":"1"}}"#,
        );
        write(&dir, "tsconfig.json", "{}");
        write(
            &dir,
            "tests/login.spec.ts",
            "import { test } from '@playwright/test'",
        );

        let inspection = inspect_target(&dir, ".", "testCase");
        assert_eq!(inspection.status, "ok");
        assert_eq!(tag_ids(&inspection.languages), ["typescript"]);
        assert_eq!(tag_ids(&inspection.frameworks), ["playwright"]);
        assert_eq!(inspection.frameworks[0].file_count, 1);

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn test_files_without_framework_config_still_report_something() {
        let dir = temp_dir("test-files");
        write(&dir, "package.json", r#"{"name":"demo"}"#);
        write(&dir, "tests/login.spec.ts", "test('login', () => {})");

        let inspection = inspect_target(&dir, ".", "testCase");
        assert_eq!(inspection.status, "ok");
        assert_eq!(tag_ids(&inspection.frameworks), ["test-files"]);
        assert_eq!(inspection.frameworks[0].evidence, ["tests/login.spec.ts"]);

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn discovers_source_tests_and_data() {
        let dir = temp_dir("discover");
        write(&dir, "engine/src/app.py", "print('hi')");
        write(&dir, "engine/tests/unit/test_app.py", "def test_ok(): pass");
        write(&dir, "engine/test_data/cases.yaml", "cases: []");
        write(&dir, "desktop/src/main.ts", "export {}");
        write(
            &dir,
            "backend/src/main/java/com/example/App.java",
            "class App {}",
        );
        write(&dir, "node_modules/pkg/index.js", "module.exports = 1");

        let result = discover_target(&dir).expect("根目录可用");
        let paths = |kind: &str| {
            result
                .candidates
                .iter()
                .filter(|item| item.kind == kind)
                .map(|item| item.path.as_str())
                .collect::<Vec<_>>()
        };

        assert_eq!(paths("code"), ["backend/src", "desktop/src", "engine/src"]);
        assert_eq!(paths("testCase"), ["engine/tests"]);
        assert_eq!(paths("testData"), ["engine/test_data"]);
        assert!(result
            .candidates
            .iter()
            .all(|item| !item.path.contains("node_modules")));

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn discovery_supports_flat_repository_root() {
        let dir = temp_dir("discover-flat");
        write(&dir, "app.py", "print('hi')");
        write(&dir, "test_app.py", "def test_ok(): pass");
        write(&dir, "cases.yaml", "cases: []");

        let result = discover_target(&dir).expect("根目录可用");
        for kind in ["code", "testData", "testCase"] {
            assert!(
                result
                    .candidates
                    .iter()
                    .any(|item| item.kind == kind && item.path == "."),
                "缺少 {kind} 的根目录候选"
            );
        }

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn discovery_reports_empty_and_missing_roots() {
        let dir = temp_dir("discover-empty");
        let result = discover_target(&dir).expect("空目录可用");
        assert!(result.candidates.is_empty());
        assert!(result
            .warnings
            .iter()
            .any(|warning| warning.contains("未发现")));

        let missing = discover_target(&dir.join("missing")).expect_err("缺失根目录应失败");
        assert_eq!(missing.code, "E_NO_PROJECT");

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn discovery_does_not_duplicate_nested_test_dirs() {
        let dir = temp_dir("discover-nested");
        write(&dir, "tests/unit/test_a.py", "def test_a(): pass");
        write(&dir, "tests/e2e/test_b.py", "def test_b(): pass");

        let result = discover_target(&dir).expect("根目录可用");
        let tests: Vec<&str> = result
            .candidates
            .iter()
            .filter(|item| item.kind == "testCase")
            .map(|item| item.path.as_str())
            .collect();
        assert_eq!(tests, ["tests"]);

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn serialized_fields_match_frontend_camel_case() {
        let dir = temp_dir("serialize");
        write(&dir, "app.py", "print('hi')");

        let json =
            serde_json::to_value(inspect_target(&dir, ".", "code")).expect("识别结果应可序列化");
        assert_eq!(json["status"], "ok");
        assert!(json.get("resolvedPath").is_some());
        assert!(json.get("isDirectory").is_some());
        assert!(json.get("fileCount").is_some());
        assert!(json.get("dataFormats").is_some());
        assert!(json.get("languages").is_some());

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn inspect_uses_explicit_base_directory() {
        let root = temp_dir("base-root");
        let base = temp_dir("base-external");
        write(&base, "src/app.py", "print('hi')");

        let inspection = inspect_target_with_base(&root, &display_path(&base), "src", "code");
        assert_eq!(inspection.status, "ok");
        assert_eq!(tag_ids(&inspection.languages), ["python"]);

        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn discovery_rebases_external_scan_paths() {
        let project = temp_dir("discover-project");
        let external = temp_dir("discover-external");
        write(&external, "src/app.py", "print('hi')");

        let mut result = discover_target(&external).expect("外部目录可用");
        rebase_discovery(&mut result, &project, &external);
        let code = result
            .candidates
            .iter()
            .find(|item| item.kind == "code")
            .expect("应有代码候选");
        assert!(
            code.path.starts_with(&display_path(&external)),
            "外部候选应保存为绝对路径：{}",
            code.path
        );

        let _ = fs::remove_dir_all(&project);
        let _ = fs::remove_dir_all(&external);
    }

    #[test]
    fn missing_path_is_a_visible_error() {
        let dir = temp_dir("missing");
        let inspection = inspect_target(&dir, "does/not/exist", "code");
        assert_eq!(inspection.status, "error");
        assert!(!inspection.exists);
        assert!(inspection.message.contains("不存在"));

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn file_target_is_rejected() {
        let dir = temp_dir("file");
        write(&dir, "README.md", "hi");
        let inspection = inspect_target(&dir, "README.md", "code");
        assert_eq!(inspection.status, "error");
        assert!(inspection.exists);
        assert!(!inspection.is_directory);

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn dependency_dirs_are_ignored() {
        let dir = temp_dir("ignored");
        write(&dir, "src/app.py", "print('hi')");
        write(&dir, "node_modules/left-pad/index.js", "module.exports = 1");
        write(&dir, "node_modules/left-pad/package.json", "{}");

        let inspection = inspect_target(&dir, ".", "code");
        assert_eq!(tag_ids(&inspection.languages), ["python"]);
        assert_eq!(inspection.file_count, 1);

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn empty_directory_warns_instead_of_ok() {
        let dir = temp_dir("empty");
        let inspection = inspect_target(&dir, ".", "testData");
        assert_eq!(inspection.status, "warning");
        assert!(inspection.message.contains("未发现"));
        assert!(!inspection.warnings.is_empty());

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn truncated_scan_is_reported() {
        let dir = temp_dir("truncated");
        for index in 0..(MAX_ENTRIES + 5) {
            write(&dir, &format!("files/{index}.py"), "");
        }
        let inspection = inspect_target(&dir, ".", "code");
        assert!(inspection.truncated);
        assert!(inspection
            .warnings
            .iter()
            .any(|warning| warning.contains("条目")));

        let _ = fs::remove_dir_all(&dir);
    }
}
