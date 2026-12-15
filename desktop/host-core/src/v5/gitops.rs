//! V5 Git facts for a workspace/component scope.
//!
//! This reuses the tested read-only Git invocations from the host crate, but
//! chooses the repository from the V5 component VCS root instead of an engine
//! project configuration.

use std::path::{Path, PathBuf};

use serde_json::Value;

use crate::error::HostError;
use super::fileops;
use super::model::{GitKind, Workspace};

fn simplify(path: PathBuf) -> PathBuf {
    let text = path.to_string_lossy();
    if let Some(rest) = text.strip_prefix(r"\\?\") {
        return PathBuf::from(rest);
    }
    path
}

fn repo_path(workspace: &Workspace, scope_id: Option<&str>) -> PathBuf {
    if let Some(scope_id) = scope_id {
        if let Some((component, _scope)) = workspace.find_scope(scope_id) {
            if component.vcs.kind != GitKind::None {
                return simplify(Path::new(&workspace.root).join(&component.vcs.root));
            }
        }
    }
    if let Some(git_root) = &workspace.git_root {
        return simplify(PathBuf::from(git_root));
    }
    simplify(PathBuf::from(&workspace.root))
}

pub fn status(workspace: &Workspace, scope_id: Option<&str>) -> Value {
    crate::git::status(&repo_path(workspace, scope_id))
}

pub fn diff(
    workspace: &Workspace,
    scope_id: &str,
    path: &str,
) -> Result<Value, HostError> {
    let (absolute, _relative) = fileops::resolve_read(workspace, scope_id, path)?;
    let repo = repo_path(workspace, Some(scope_id));
    let directory = absolute.parent().unwrap_or(&repo);
    let status = crate::git::status(directory);
    if !status
        .get("available")
        .and_then(Value::as_bool)
        .unwrap_or(false)
    {
        return Ok(crate::git::diff(&repo, None));
    }
    let root = status
        .get("root")
        .and_then(Value::as_str)
        .map(PathBuf::from)
        .map(simplify)
        .unwrap_or_else(|| repo.clone());
    let absolute = simplify(absolute.canonicalize().unwrap_or(absolute));
    let relative = absolute
        .strip_prefix(&root)
        .map(|path| path.to_string_lossy().replace('\\', "/"))
        .ok();
    Ok(crate::git::diff(&root, relative.as_deref()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::v5::model::{
        Component, GitKind, ItemStatus, Role, TestScope, VcsInfo, Workspace, SCANNER_VERSION,
    };
    use std::fs;
    use std::process::Command;
    use std::sync::atomic::{AtomicU64, Ordering};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_dir(label: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!(
            "autotest-v5-git-{label}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::SeqCst)
        ));
        fs::create_dir_all(&path).expect("temp dir");
        path
    }

    fn git(root: &Path, args: &[&str]) -> bool {
        Command::new("git")
            .current_dir(root)
            .args(args)
            .output()
            .map(|output| output.status.success())
            .unwrap_or(false)
    }

    fn fixture(root: &Path) -> Workspace {
        let root_display = root.to_string_lossy().replace('\\', "/");
        Workspace {
            schema_version: 1,
            id: "ws-test".into(),
            name: "test".into(),
            root: root_display.clone(),
            scan_root: root_display,
            git_root: None,
            git_kind: GitKind::Directory,
            added_at: "a".into(),
            scanned_at: "b".into(),
            scanner_version: SCANNER_VERSION.into(),
            status: ItemStatus::Present,
            stale: false,
            env_root: ".".into(),
            components: vec![Component {
                id: "cmp-test".into(),
                name: "project".into(),
                path: ".".into(),
                role: Role::Business,
                sides: Vec::new(),
                languages: vec!["Python".into()],
                stacks: vec!["pytest".into()],
                manifests: Vec::new(),
                vcs: VcsInfo {
                    root: ".".into(),
                    kind: GitKind::Directory,
                },
                test_scopes: vec![TestScope {
                    id: "scope-test".into(),
                    component_id: "cmp-test".into(),
                    status: ItemStatus::Present,
                    name: "pytest".into(),
                    runner: "pytest".into(),
                    root: ".".into(),
                    config_path: Some("pytest.ini".into()),
                    config_kind: Some("ini".into()),
                    config_files: vec!["pytest.ini".into()],
                    test_paths: vec!["tests".into()],
                    test_file_count: 1,
                    supported: true,
                    unsupported_reason: None,
                    data_roots: Vec::new(),
                    code_roots: Vec::new(),
                    external_paths: Vec::new(),
                    variants: Vec::new(),
                    command: None,
                    allow_code_edits: false,
                    override_source: false,
                }],
                confidence: 1.0,
                evidence: Vec::new(),
                status: ItemStatus::Present,
                override_source: false,
                package_name: None,
                version: None,
            }],
            warnings: Vec::new(),
            stats: Default::default(),
        }
    }

    #[test]
    fn status_and_file_diff_use_the_component_repository() {
        let root = temp_dir("repo");
        if !git(&root, &["init", "-q"]) {
            let _ = fs::remove_dir_all(&root);
            return;
        }
        fs::create_dir_all(root.join("tests")).expect("tests dir");
        fs::write(
            root.join("tests/test_a.py"),
            "def test_a():\n    assert True\n",
        )
        .expect("test file");
        let _ = git(&root, &["add", "."]);
        let _ = git(
            &root,
            &[
                "-c",
                "user.name=AutoTest",
                "-c",
                "user.email=autotest@example.invalid",
                "commit",
                "-q",
                "-m",
                "initial",
            ],
        );
        fs::write(
            root.join("tests/test_a.py"),
            "def test_a():\n    assert 2 == 2\n",
        )
        .expect("test file update");
        let workspace = fixture(&root);
        let status = status(&workspace, Some("scope-test"));
        assert_eq!(status["available"], true, "{status}");
        assert_eq!(status["dirty"], true, "{status}");
        let diff = diff(&workspace, "scope-test", "tests/test_a.py").expect("diff");
        assert_eq!(diff["available"], true, "{diff}");
        let patch = diff["patch"].as_str().unwrap_or("");
        assert!(patch.contains("tests/test_a.py"), "{patch}");
        assert!(patch.contains("assert 2 == 2"), "{patch}");
        let _ = fs::remove_dir_all(&root);
    }
}
