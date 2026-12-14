//! Watcher invalidation plan: file changes → `analyze` work.
//!
//! The rules are deliberately conservative: an unrecognized file under a
//! `testCase` root triggers a full cases rebuild rather than being ignored
//! (missing a case is worse than an extra scan). While a run is active, changes
//! inside the results directory produce no tasks so a run cannot trigger itself.
//!
//! Mirrors the sidecar's `workspace/plan.py`.

use std::path::Path;

use super::fs::glob_match_chars;
use super::manifest::EngineManifest;
use super::project::ProjectRoot;

/// One file change, project-relative POSIX path.
#[derive(Debug, Clone)]
pub struct Change {
    pub uri: String,
    /// `created` / `changed` / `deleted`; the plan only needs the path.
    pub kind: String,
}

/// One unit of analyze work.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Task {
    /// `cases` or `data`.
    pub kind: &'static str,
    /// `all` or `files`.
    pub mode: &'static str,
    pub files: Vec<String>,
    pub reason: &'static str,
}

impl Task {
    pub fn to_value(&self) -> serde_json::Value {
        serde_json::json!({
            "kind": self.kind,
            "mode": self.mode,
            "files": self.files,
            "reason": self.reason,
        })
    }
}

/// Extensions worth polling: language profile ∪ watch declaration (lowercase).
pub fn watch_extensions(manifest: &EngineManifest) -> Vec<String> {
    let mut values: Vec<String> = Vec::new();
    for extension in manifest
        .language
        .extensions
        .iter()
        .chain(manifest.watch.extensions.iter())
    {
        let lowered = extension.to_lowercase();
        if !values.contains(&lowered) {
            values.push(lowered);
        }
    }
    values
}

/// `fnmatchcase` plus the common `**/` = "zero or more dirs" rule.
pub fn glob_match(path: &str, pattern: &str) -> bool {
    if fnmatch_case(path, pattern) {
        return true;
    }
    match pattern.strip_prefix("**/") {
        Some(rest) => fnmatch_case(path, rest),
        None => false,
    }
}

fn fnmatch_case(path: &str, pattern: &str) -> bool {
    let pattern: Vec<char> = pattern.chars().collect();
    let text: Vec<char> = path.chars().collect();
    glob_match_chars(&pattern, &text)
}

/// The analyze work for one debounced batch of changes.
pub fn plan_changes(
    changes: &[Change],
    manifest: Option<&EngineManifest>,
    roots: &[ProjectRoot],
    project_root: Option<&Path>,
    results_dir: Option<&str>,
    running: bool,
    invalidate_all: bool,
) -> Vec<Task> {
    let Some(manifest) = manifest else {
        return Vec::new();
    };
    let cases = manifest.has("cases");
    let data = manifest.has("data");
    if !cases && !data {
        return Vec::new();
    }
    let kinds: Vec<&'static str> = [("cases", cases), ("data", data)]
        .into_iter()
        .filter(|(_kind, enabled)| *enabled)
        .map(|(kind, _enabled)| kind)
        .collect();

    if invalidate_all {
        return kinds
            .into_iter()
            .map(|kind| Task {
                kind,
                mode: "all",
                files: Vec::new(),
                reason: "namespace",
            })
            .collect();
    }

    let extensions = watch_extensions(manifest);
    let mut data_extensions: Vec<String> = manifest
        .language
        .extensions
        .iter()
        .map(|extension| extension.to_lowercase())
        .collect();
    if let Some(analysis) = manifest.analysis.as_ref() {
        for extension in &analysis.extensions {
            let lowered = extension.to_lowercase();
            if !data_extensions.contains(&lowered) {
                data_extensions.push(lowered);
            }
        }
    }
    let results_relative = results_dir
        .map(str::to_string)
        .or_else(|| {
            manifest
                .execution
                .results
                .as_ref()
                .map(|results| results.dir.clone())
        })
        .map(|value| normalize_relative(&value, project_root));

    let mut all_kinds: Vec<&'static str> = Vec::new();
    let mut files: Vec<(&'static str, Vec<String>)> =
        kinds.iter().map(|kind| (*kind, Vec::new())).collect();

    for change in changes {
        let uri = normalize_uri(&change.uri);
        if uri.is_empty() || ignored(&uri, &manifest.watch.ignore) {
            continue;
        }
        if running {
            if let Some(results_relative) = results_relative.as_deref() {
                if under(&uri, results_relative) {
                    continue;
                }
            }
        }
        if let Some(analysis) = manifest.analysis.as_ref() {
            if analysis
                .global_inputs
                .iter()
                .any(|pattern| glob_match(&uri, pattern))
            {
                for kind in &kinds {
                    if !all_kinds.contains(kind) {
                        all_kinds.push(*kind);
                    }
                }
                continue;
            }
        }
        let Some(root_kind) = root_kind(&uri, roots) else {
            continue;
        };
        match root_kind.as_str() {
            "testData" => {
                if data {
                    push_file(&mut files, "data", &uri);
                }
            }
            "code" => {
                if cases && !all_kinds.contains(&"cases") {
                    all_kinds.push("cases");
                }
            }
            _ => {
                if !cases {
                    continue;
                }
                let matches_test = manifest
                    .language
                    .test_patterns
                    .iter()
                    .any(|pattern| glob_match(&uri, pattern));
                let suffix = extension_of(&uri);
                if matches_test || data_extensions.contains(&suffix) || extensions.contains(&suffix)
                {
                    push_file(&mut files, "cases", &uri);
                } else if !all_kinds.contains(&"cases") {
                    all_kinds.push("cases");
                }
            }
        }
    }

    let mut tasks = Vec::new();
    for kind in kinds {
        if all_kinds.contains(&kind) {
            tasks.push(Task {
                kind,
                mode: "all",
                files: Vec::new(),
                reason: "root",
            });
            continue;
        }
        if let Some((_kind, paths)) = files.iter().find(|(item, _paths)| *item == kind) {
            if !paths.is_empty() {
                let mut paths = paths.clone();
                paths.sort();
                paths.dedup();
                tasks.push(Task {
                    kind,
                    mode: "files",
                    files: paths,
                    reason: "file",
                });
            }
        }
    }
    tasks
}

fn push_file(files: &mut [(&'static str, Vec<String>)], kind: &str, uri: &str) {
    if let Some((_kind, paths)) = files.iter_mut().find(|(item, _paths)| *item == kind) {
        if !paths.iter().any(|path| path == uri) {
            paths.push(uri.to_string());
        }
    }
}

fn normalize_uri(uri: &str) -> String {
    let mut value = uri.replace('\\', "/");
    while let Some(rest) = value.strip_prefix("./") {
        value = rest.to_string();
    }
    value.trim_start_matches('/').to_string()
}

fn normalize_relative(value: &str, project_root: Option<&Path>) -> String {
    let path = Path::new(value);
    if let (true, Some(root)) = (path.is_absolute(), project_root) {
        if let Ok(relative) = path.strip_prefix(root) {
            return relative.to_string_lossy().replace('\\', "/");
        }
    }
    value.replace('\\', "/").trim_matches('/').to_string()
}

fn extension_of(uri: &str) -> String {
    Path::new(uri)
        .extension()
        .map(|extension| format!(".{}", extension.to_string_lossy().to_lowercase()))
        .unwrap_or_default()
}

fn under(uri: &str, prefix: &str) -> bool {
    let prefix = prefix.trim_matches('/');
    uri == prefix || (!prefix.is_empty() && uri.starts_with(&format!("{prefix}/")))
}

fn ignored(uri: &str, patterns: &[String]) -> bool {
    patterns.iter().any(|pattern| glob_match(uri, pattern))
}

fn root_kind(uri: &str, roots: &[ProjectRoot]) -> Option<String> {
    let mut best: Option<(usize, String)> = None;
    for root in roots {
        let prefix = root.path.replace('\\', "/");
        let prefix = prefix.trim_matches('/');
        let (matched, length) = if prefix.is_empty() || prefix == "." {
            (true, 0)
        } else {
            (under(uri, prefix), prefix.chars().count())
        };
        if !matched {
            continue;
        }
        if best
            .as_ref()
            .map(|(best_len, _)| length > *best_len)
            .unwrap_or(true)
        {
            best = Some((length, root.kind.clone()));
        }
    }
    best.map(|(_length, kind)| kind)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::manifest::parse_manifest_text;
    use std::path::PathBuf;

    fn manifest() -> EngineManifest {
        let text = r#"schemaVersion: 2
id: "plan-demo"
kind: "installed"
protocol: "2.1"
language:
  id: "python"
  extensions: [".py"]
  testPatterns: ["**/test_*.py"]
  dataPatterns: ["**/*.yaml"]
runtime:
  kind: "python"
analysis:
  adapter:
    command: ["{python}"]
  provides: ["cases", "data"]
  schema: 1
  extensions: [".yaml"]
  globalInputs: ["conftest.py", "**/group-meta.yaml"]
authoring:
  roots:
    - rootKind: "testCase"
execution:
  mode: "command"
  argv: ["{python}", "-m", "pytest"]
  results:
    format: "junit"
    dir: ".autotest/results"
watch:
  extensions: [".yaml"]
  ignore: ["**/.venv/**", "**/.git/**"]
"#;
        parse_manifest_text(text, &PathBuf::from("autotest.engine.yaml")).expect("manifest")
    }

    fn roots() -> Vec<ProjectRoot> {
        vec![
            ProjectRoot {
                id: "tests".into(),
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
        ]
    }

    fn plan(changes: &[(&str, &str)], running: bool, invalidate_all: bool) -> Vec<Task> {
        let change_list: Vec<Change> = changes
            .iter()
            .map(|(uri, kind)| Change {
                uri: (*uri).to_string(),
                kind: (*kind).to_string(),
            })
            .collect();
        plan_changes(
            &change_list,
            Some(&manifest()),
            &roots(),
            None,
            None,
            running,
            invalidate_all,
        )
    }

    #[test]
    fn a_test_file_rebuilds_only_cases() {
        let tasks = plan(&[("tests/test_a.py", "changed")], false, false);
        assert_eq!(tasks.len(), 1);
        assert_eq!(tasks[0].kind, "cases");
        assert_eq!(tasks[0].mode, "files");
        assert_eq!(tasks[0].files, vec!["tests/test_a.py"]);
    }

    #[test]
    fn a_data_file_rebuilds_only_data() {
        let tasks = plan(&[("test_data/demo.yaml", "changed")], false, false);
        assert_eq!(tasks.len(), 1);
        assert_eq!(tasks[0].kind, "data");
        assert_eq!(tasks[0].mode, "files");
    }

    #[test]
    fn an_unknown_file_under_tests_forces_a_full_cases_rebuild() {
        let tasks = plan(&[("tests/notes.txt", "changed")], false, false);
        assert_eq!(tasks.len(), 1);
        assert_eq!(tasks[0].kind, "cases");
        assert_eq!(tasks[0].mode, "all");
    }

    #[test]
    fn code_changes_and_global_inputs_force_case_rebuilds() {
        let code = plan(&[("src/page.py", "changed")], false, false);
        assert_eq!(code[0].mode, "all");

        let global = plan(&[("conftest.py", "changed")], false, false);
        let kinds: Vec<&str> = global.iter().map(|task| task.kind).collect();
        assert_eq!(kinds, vec!["cases", "data"]);
        assert!(global.iter().all(|task| task.mode == "all"));

        let nested = plan(&[("tests/group-meta.yaml", "changed")], false, false);
        assert!(nested.iter().any(|task| task.mode == "all"));
    }

    #[test]
    fn ignored_and_unreachable_paths_produce_no_tasks() {
        assert!(plan(&[("tests/.venv/lib/x.py", "changed")], false, false).is_empty());
        assert!(plan(&[("README.md", "changed")], false, false).is_empty());
    }

    #[test]
    fn results_output_is_ignored_while_a_run_is_active() {
        let running = plan(&[(".autotest/results/junit.xml", "changed")], true, false);
        assert!(running.is_empty());
    }

    #[test]
    fn a_truncated_scan_invalidates_everything() {
        let tasks = plan(&[], false, true);
        let kinds: Vec<&str> = tasks.iter().map(|task| task.kind).collect();
        assert_eq!(kinds, vec!["cases", "data"]);
        assert!(tasks
            .iter()
            .all(|task| task.mode == "all" && task.reason == "namespace"));
    }

    #[test]
    fn files_are_sorted_and_deduplicated() {
        let tasks = plan(
            &[
                ("tests/test_b.py", "changed"),
                ("tests/test_a.py", "changed"),
                ("tests/test_a.py", "changed"),
            ],
            false,
            false,
        );
        assert_eq!(tasks[0].files, vec!["tests/test_a.py", "tests/test_b.py"]);
    }

    #[test]
    fn without_an_engine_nothing_is_planned() {
        let tasks = plan_changes(&[], None, &roots(), None, None, false, false);
        assert!(tasks.is_empty());
    }
}
