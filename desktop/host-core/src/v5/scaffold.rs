//! V5 project scaffolding.
//!
//! Creates a minimal pytest project in an empty (or new) directory so the
//! workspace scanner, semantic analyzer and AI generation flow all have a
//! valid test scope to operate on. The host writes only the template files
//! below; it never runs project code or installs dependencies here.

use std::fs;
use std::path::{Component, Path, PathBuf};

use serde::{Deserialize, Serialize};

use crate::error::HostError;

pub const SCAFFOLD_ERROR: &str = "E_V5_SCAFFOLD";
pub const TEMPLATE_PYTEST_BASIC: &str = "pytest-basic";

const WINDOWS_RESERVED_NAMES: &[&str] = &[
    "con", "prn", "aux", "nul", "com1", "com2", "com3", "com4", "com5", "com6", "com7", "com8",
    "com9", "lpt1", "lpt2", "lpt3", "lpt4", "lpt5", "lpt6", "lpt7", "lpt8", "lpt9",
];

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProjectInitRequest {
    /// Existing directory that will contain the new project directory.
    pub parent_dir: String,
    /// New directory name (a single path segment).
    pub name: String,
    #[serde(default)]
    pub template: Option<String>,
    /// Optional Python interpreter recorded for the runtime bootstrap phase.
    #[serde(default)]
    pub python: Option<String>,
    #[serde(default)]
    pub git_init: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProjectInitOutcome {
    pub root: String,
    pub name: String,
    pub template: String,
    pub files: Vec<String>,
    #[serde(default)]
    pub git_initialized: bool,
    #[serde(default)]
    pub warnings: Vec<String>,
}

fn scaffold_error(message: impl Into<String>) -> HostError {
    HostError::new(SCAFFOLD_ERROR, message)
}

fn display_path(path: &Path) -> String {
    let text = path.to_string_lossy();
    text.strip_prefix(r"\\?\")
        .unwrap_or(&text)
        .replace('\\', "/")
}

fn validate_project_name(raw: &str) -> Result<String, HostError> {
    let name = raw.trim();
    if name.is_empty() {
        return Err(scaffold_error("项目名称不能为空。"));
    }
    if name == "." || name == ".." {
        return Err(scaffold_error("项目名称不能是 . 或 ..。"));
    }
    if name.chars().count() > 100 {
        return Err(scaffold_error("项目名称不能超过 100 个字符。"));
    }
    if name.ends_with('.') || name.ends_with(' ') {
        return Err(scaffold_error("项目名称不能以点或空格结尾。"));
    }
    if name.chars().any(|character| {
        character.is_control()
            || matches!(
                character,
                '/' | '\\' | ':' | '*' | '?' | '"' | '<' | '>' | '|'
            )
    }) {
        return Err(scaffold_error(
            "项目名称只能作为单个目录名，不能包含 / \\ : * ? \" < > | 或控制字符。",
        ));
    }
    let base = name
        .split('.')
        .next()
        .unwrap_or("")
        .to_ascii_lowercase();
    if WINDOWS_RESERVED_NAMES.contains(&base.as_str()) {
        return Err(scaffold_error(format!(
            "项目名称 {name} 是系统保留名称，请更换。"
        )));
    }
    Ok(name.to_string())
}

fn resolve_template(raw: Option<&str>) -> Result<&'static str, HostError> {
    match raw.map(str::trim).filter(|value| !value.is_empty()) {
        None | Some(TEMPLATE_PYTEST_BASIC) => Ok(TEMPLATE_PYTEST_BASIC),
        Some(other) => Err(scaffold_error(format!(
            "未知项目模板：{other}；当前支持 {TEMPLATE_PYTEST_BASIC}。"
        ))),
    }
}

/// Resolve and validate the target directory without creating anything.
pub fn target_path(request: &ProjectInitRequest) -> Result<PathBuf, HostError> {
    let name = validate_project_name(&request.name)?;
    let raw_parent = request.parent_dir.trim();
    if raw_parent.is_empty() {
        return Err(scaffold_error("请选择项目父目录。"));
    }
    let parent = Path::new(raw_parent);
    if !parent.exists() {
        return Err(scaffold_error(format!(
            "父目录不存在：{}",
            parent.display()
        )));
    }
    if !parent.is_dir() {
        return Err(scaffold_error(format!(
            "父路径不是目录：{}",
            parent.display()
        )));
    }
    let parent_canonical = crate::paths::simplify_path(parent.canonicalize().map_err(|error| {
        scaffold_error(format!(
            "父目录无法读取（{}）：{error}",
            parent.display()
        ))
    })?);
    let target = parent_canonical.join(&name);
    if target.exists() {
        let canonical = crate::paths::simplify_path(target.canonicalize().map_err(|error| {
            scaffold_error(format!("目标目录无法读取（{}）：{error}", target.display()))
        })?);
        if !canonical.starts_with(&parent_canonical) {
            return Err(scaffold_error(format!(
                "目标目录不在父目录内：{}",
                target.display()
            )));
        }
        return Ok(canonical);
    }
    Ok(target)
}

/// Create a minimal pytest project.
///
/// The target directory must not exist, or must exist as an empty directory.
/// Existing files are never overwritten.
pub fn init_project(request: &ProjectInitRequest) -> Result<ProjectInitOutcome, HostError> {
    let template = resolve_template(request.template.as_deref())?;
    let name = validate_project_name(&request.name)?;
    let target = target_path(request)?;
    let existed = target.exists();
    if existed {
        if !target.is_dir() {
            return Err(scaffold_error(format!(
                "目标路径已存在且不是目录：{}",
                target.display()
            )));
        }
        let mut entries = fs::read_dir(&target).map_err(|error| {
            scaffold_error(format!("目标目录无法读取（{}）：{error}", target.display()))
        })?;
        if entries.next().is_some() {
            return Err(scaffold_error(format!(
                "目标目录不是空目录：{}；请换一个项目名称或先清空该目录。",
                target.display()
            )));
        }
    } else {
        fs::create_dir(&target).map_err(|error| {
            scaffold_error(format!("无法创建项目目录 {}：{error}", target.display()))
        })?;
    }
    let root = crate::paths::simplify_path(target.canonicalize().map_err(|error| {
        scaffold_error(format!("项目目录无法读取（{}）：{error}", target.display()))
    })?);

    let files = project_files(&name);
    let mut created: Vec<PathBuf> = Vec::new();
    for (relative, content) in &files {
        match write_project_file(&root, relative, content) {
            Ok(path) => created.push(path),
            Err(error) => {
                for path in created.iter().rev() {
                    let _ = fs::remove_file(path);
                }
                return Err(error);
            }
        }
    }

    let mut warnings = Vec::new();
    let mut git_initialized = false;
    if request.git_init {
        let output = crate::git::run_git(&root, &["init", "-q"]);
        if output.code == 0 {
            git_initialized = true;
        } else {
            let detail = output
                .stderr
                .lines()
                .next()
                .or_else(|| output.stdout.lines().next())
                .unwrap_or("git init 执行失败");
            warnings.push(format!("项目已创建，但 git init 失败：{detail}"));
        }
    }

    let _ = request.python; // Reserved for the runtime bootstrap phase.
    Ok(ProjectInitOutcome {
        root: display_path(&root),
        name,
        template: template.to_string(),
        files: files.iter().map(|(relative, _)| (*relative).to_string()).collect(),
        git_initialized,
        warnings,
    })
}

fn write_project_file(root: &Path, relative: &str, content: &str) -> Result<PathBuf, HostError> {
    let rel = Path::new(relative);
    if rel.is_absolute()
        || rel
            .components()
            .any(|component| !matches!(component, Component::Normal(_)))
    {
        return Err(scaffold_error(format!("非法模板路径：{relative}")));
    }
    let target = root.join(rel);
    let parent = target
        .parent()
        .ok_or_else(|| scaffold_error(format!("模板路径没有父目录：{relative}")))?;
    fs::create_dir_all(parent).map_err(|error| {
        scaffold_error(format!(
            "无法创建目录 {}：{error}",
            parent.display()
        ))
    })?;
    let canonical_parent = crate::paths::simplify_path(parent.canonicalize().map_err(|error| {
        scaffold_error(format!(
            "无法解析目录 {}：{error}",
            parent.display()
        ))
    })?);
    if !canonical_parent.starts_with(root) {
        return Err(scaffold_error(format!(
            "模板路径逃出项目目录：{relative}"
        )));
    }
    crate::fs::atomic_write(&target, content.as_bytes()).map_err(|error| {
        scaffold_error(format!("无法写入模板文件 {relative}：{error}"))
    })?;
    Ok(target)
}

fn project_files(name: &str) -> Vec<(&'static str, String)> {
    let readme = format!(
        "# {name}\n\n\
由 AutoTest Desktop 创建的 pytest 测试项目。\n\n\
## 目录结构\n\n\
- `pytest.ini`：pytest 配置（`testpaths = tests`）\n\
- `tests/`：pytest 用例（`test_*.py`）\n\
- `test_data/test_cases/`：YAML 数据驱动数据文件\n\n\
## 运行\n\n\
在 AutoTest Desktop 中打开该工作区，解析运行环境后即可运行测试。\n\
`@pytest.mark.yaml_data` 由 AutoTest 宿主内置能力插件提供；通过宿主执行时无需在项目中复制插件或编写 conftest.py。\n"
    );
    vec![
        (
            "pytest.ini",
            "[pytest]\n\
testpaths = tests\n\
python_files = test_*.py\n\
python_classes = Test*\n\
python_functions = test_*\n\
addopts = -ra\n\
markers =\n\
    yaml_data: YAML 数据驱动（由 AutoTest 宿主内置插件提供）\n\
    smoke: 冒烟测试\n\
    regression: 回归测试\n\
    api: API 测试\n\
    ui: UI 测试\n\
    e2e: 端到端测试\n\
    slow: 慢速测试\n"
                .to_string(),
        ),
        ("requirements.txt", "pytest>=7.0\n".to_string()),
        ("README.md", readme),
        (
            ".gitignore",
            ".venv/\n__pycache__/\n*.py[cod]\n.pytest_cache/\noutput/\n"
                .to_string(),
        ),
        (
            "tests/test_smoke.py",
            "\"\"\"脚手架生成的基础冒烟用例。\"\"\"\n\n\ndef test_project_smoke() -> None:\n    assert True\n"
                .to_string(),
        ),
        (
            "tests/test_data_example.py",
            "\"\"\"YAML 数据驱动示例；yaml_data 由 AutoTest 宿主内置能力插件提供。\"\"\"\n\nimport pytest\n\n\n@pytest.mark.yaml_data(file=\"example.yaml\", group=\"smoke\")\ndef test_data_example(id: str, message: str) -> None:\n    assert id\n    assert message\n"
                .to_string(),
        ),
        (
            "test_data/test_cases/example.yaml",
            "smoke:\n  - id: example\n    message: hello autotest\n".to_string(),
        ),
    ]
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicU64, Ordering};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_dir(label: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!(
            "autotest-v5-scaffold-{label}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::SeqCst)
        ));
        fs::create_dir_all(&path).expect("temp dir");
        path
    }

    #[test]
    fn init_creates_a_minimal_pytest_project() {
        let parent = temp_dir("parent");
        let request = ProjectInitRequest {
            parent_dir: display_path(&parent),
            name: "demo-project".into(),
            template: None,
            python: None,
            git_init: false,
        };
        let outcome = init_project(&request).expect("init");
        let root = PathBuf::from(&outcome.root);
        assert_eq!(outcome.template, TEMPLATE_PYTEST_BASIC);
        assert!(root.join("pytest.ini").is_file());
        assert!(root.join("requirements.txt").is_file());
        assert!(root.join("README.md").is_file());
        assert!(root.join(".gitignore").is_file());
        assert!(root.join("tests/test_smoke.py").is_file());
        assert!(root.join("tests/test_data_example.py").is_file());
        assert!(root.join("test_data/test_cases/example.yaml").is_file());
        let ini = fs::read_to_string(root.join("pytest.ini")).expect("ini");
        assert!(ini.contains("testpaths = tests"));
        assert!(ini.contains("yaml_data"));
        let _ = fs::remove_dir_all(&parent);
    }

    #[test]
    fn init_rejects_non_empty_targets_and_bad_names() {
        let parent = temp_dir("reject");
        let existing = parent.join("taken");
        fs::create_dir_all(&existing).expect("existing");
        fs::write(existing.join("keep.txt"), "keep").expect("keep");
        let error = init_project(&ProjectInitRequest {
            parent_dir: display_path(&parent),
            name: "taken".into(),
            template: None,
            python: None,
            git_init: false,
        })
        .expect_err("non-empty");
        assert_eq!(error.code, SCAFFOLD_ERROR);
        assert!(error.message.contains("不是空目录"));
        assert_eq!(fs::read_to_string(existing.join("keep.txt")).unwrap(), "keep");

        for bad in ["", "..", "a/b", "a\\b", "con", "trail."] {
            let error = init_project(&ProjectInitRequest {
                parent_dir: display_path(&parent),
                name: bad.into(),
                template: None,
                python: None,
                git_init: false,
            })
            .expect_err("bad name");
            assert_eq!(error.code, SCAFFOLD_ERROR, "{bad}");
        }
        let error = init_project(&ProjectInitRequest {
            parent_dir: display_path(&parent.join("missing")),
            name: "demo".into(),
            template: None,
            python: None,
            git_init: false,
        })
        .expect_err("missing parent");
        assert_eq!(error.code, SCAFFOLD_ERROR);
        let error = init_project(&ProjectInitRequest {
            parent_dir: display_path(&parent),
            name: "demo".into(),
            template: Some("unknown".into()),
            python: None,
            git_init: false,
        })
        .expect_err("template");
        assert_eq!(error.code, SCAFFOLD_ERROR);
        let _ = fs::remove_dir_all(&parent);
    }

    #[test]
    fn init_accepts_an_existing_empty_directory() {
        let parent = temp_dir("empty");
        let empty = parent.join("empty-project");
        fs::create_dir_all(&empty).expect("empty");
        let outcome = init_project(&ProjectInitRequest {
            parent_dir: display_path(&parent),
            name: "empty-project".into(),
            template: Some(TEMPLATE_PYTEST_BASIC.into()),
            python: None,
            git_init: false,
        })
        .expect("init empty");
        assert!(PathBuf::from(&outcome.root).join("pytest.ini").is_file());
        let _ = fs::remove_dir_all(&parent);
    }
}
