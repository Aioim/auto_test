//! Minimal pytest project evidence scan.
//!
//! Used only when neither the app-data configuration nor the descriptor has
//! roots: walk a bounded tree for pytest evidence, derive a `testCase` root
//! (plus a conventional `testData` root). The bundled engine itself is implicit
//! and is never written into the project.

use std::collections::BTreeSet;
use std::path::Path;

use super::paths::ProjectRoot;

const MAX_DEPTH: usize = 4;
const MAX_ROOTS: usize = 3;

const SKIP_DIRS: [&str; 18] = [
    ".git",
    ".autotest",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    "node_modules",
    "build",
    "dist",
    "target",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "site-packages",
    "output",
    "reports",
    "logs",
];

const DATA_DIRS: [&str; 5] = ["test_data", "testdata", "test-data", "data", "fixtures"];

fn is_test_file(name: &str) -> bool {
    let lower = name.to_ascii_lowercase();
    lower == "conftest.py"
        || lower.starts_with("test_") && lower.ends_with(".py")
        || lower.ends_with("_test.py")
}

fn skip_dir(name: &str) -> bool {
    name.starts_with('.') || SKIP_DIRS.contains(&name) || name.ends_with(".egg-info")
}

fn walk(root: &Path, directory: &Path, depth: usize, found: &mut BTreeSet<String>) {
    if depth > MAX_DEPTH {
        return;
    }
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
        let name = item.file_name().to_string_lossy().into_owned();
        if file_type.is_dir() {
            if !skip_dir(&name) {
                walk(root, &path, depth + 1, found);
            }
            continue;
        }
        if !file_type.is_file() || !is_test_file(&name) {
            continue;
        }
        let relative = path
            .parent()
            .and_then(|parent| parent.strip_prefix(root).ok())
            .map(|parent| {
                parent
                    .components()
                    .map(|component| component.as_os_str().to_string_lossy())
                    .collect::<Vec<_>>()
                    .join("/")
            })
            .unwrap_or_default();
        found.insert(if relative.is_empty() {
            ".".to_string()
        } else {
            relative
        });
    }
}

fn root_id(path: &str, fallback: &str) -> String {
    if path == "." {
        return fallback.to_string();
    }
    let name = path.rsplit('/').next().unwrap_or(path).to_lowercase();
    let mut cleaned: String = name
        .chars()
        .map(|character| {
            if character.is_ascii_lowercase()
                || character.is_ascii_digit()
                || matches!(character, '.' | '_' | '-')
            {
                character
            } else {
                '-'
            }
        })
        .collect();
    cleaned = cleaned
        .trim_matches(|character| matches!(character, '-' | '.' | '_'))
        .to_string();
    if cleaned.is_empty() {
        return fallback.to_string();
    }
    if !cleaned
        .chars()
        .next()
        .map(char::is_alphabetic)
        .unwrap_or(false)
    {
        cleaned = format!("root-{cleaned}");
    }
    if cleaned == "engine" {
        cleaned = "engine-root".to_string();
    }
    cleaned.truncate(32);
    cleaned
}

/// Derived roots for a pytest-looking directory, or `None` when no evidence.
pub fn detect_pytest_roots(root: &Path) -> Option<Vec<ProjectRoot>> {
    if !root.is_dir() {
        return None;
    }
    let mut found = BTreeSet::new();
    walk(root, root, 0, &mut found);
    if found.is_empty() {
        return None;
    }

    // Fold split suites under their shallow parent and keep the first few
    // disjoint candidates, mirroring the sidecar's MAX_AUTO_ROOTS rule.
    let mut selected: Vec<String> = Vec::new();
    for path in &found {
        if path == "." {
            selected = vec![".".to_string()];
            break;
        }
        let shallow = path.split('/').next().unwrap_or(path).to_string();
        if !selected.contains(&shallow) {
            selected.push(shallow);
        }
        if selected.len() >= MAX_ROOTS {
            break;
        }
    }
    if selected.is_empty() {
        return None;
    }

    let mut used = BTreeSet::new();
    let mut roots = Vec::new();
    for path in &selected {
        let mut id = root_id(path, "cases");
        let mut suffix = 2;
        while used.contains(&id) {
            id = format!("{}-{suffix}", root_id(path, "cases"));
            id.truncate(32);
            suffix += 1;
        }
        used.insert(id.clone());
        roots.push(ProjectRoot {
            id,
            kind: "testCase".into(),
            path: path.clone(),
        });
    }
    for name in DATA_DIRS {
        if !root.join(name).is_dir() {
            continue;
        }
        if selected.iter().any(|path| path == name) {
            continue;
        }
        let mut id = root_id(name, "data");
        let mut suffix = 2;
        while used.contains(&id) {
            id = format!("data-{suffix}");
            suffix += 1;
        }
        used.insert(id.clone());
        roots.push(ProjectRoot {
            id,
            kind: "testData".into(),
            path: name.to_string(),
        });
        break;
    }
    Some(roots)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    fn temp_dir(label: &str) -> PathBuf {
        static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let path = std::env::temp_dir().join(format!(
            "autotest-autobind-{label}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, std::sync::atomic::Ordering::SeqCst)
        ));
        std::fs::create_dir_all(&path).expect("temp dir");
        path
    }

    #[test]
    fn derives_a_test_case_root_from_test_files() {
        let base = temp_dir("tests");
        std::fs::create_dir_all(base.join("tests").join("api")).expect("tests");
        std::fs::write(base.join("tests").join("api").join("test_users.py"), "").expect("test");
        std::fs::create_dir_all(base.join("test_data")).expect("data");
        let roots = detect_pytest_roots(&base).expect("pytest roots");
        assert!(roots
            .iter()
            .any(|root| root.kind == "testCase" && root.path == "tests"));
        assert!(roots
            .iter()
            .any(|root| root.kind == "testData" && root.path == "test_data"));
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn a_directory_without_pytest_evidence_is_not_bound() {
        let base = temp_dir("empty");
        std::fs::write(base.join("notes.txt"), "hello").expect("file");
        assert!(detect_pytest_roots(&base).is_none());
        let _ = std::fs::remove_dir_all(&base);
    }
}
