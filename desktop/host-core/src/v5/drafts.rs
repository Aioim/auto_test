//! Unsaved V5 editor drafts under the workspace state directory.
//!
//! A draft is separate from a saved file and from byte undo snapshots. It is
//! keyed by workspace + scope + canonical relative path and never written into
//! the project.

use std::fs;
use std::path::PathBuf;

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::error::HostError;
use crate::time::now_iso8601;
use super::fileops;
use super::model::Workspace;
use super::state::V5State;

pub const DRAFT_SCHEMA_VERSION: u32 = 1;
pub const MAX_DRAFT_BYTES: usize = 2 * 1024 * 1024;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DraftRecord {
    pub schema_version: u32,
    pub workspace_id: String,
    pub scope_id: String,
    pub path: String,
    pub text: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub base_version: Option<String>,
    pub updated_at: String,
}

pub fn save_draft(
    state: &V5State,
    workspace: &Workspace,
    scope_id: &str,
    path: &str,
    text: &str,
    base_version: Option<&str>,
) -> Result<DraftRecord, HostError> {
    if text.len() > MAX_DRAFT_BYTES {
        return Err(HostError::new(
            "E_V5_DRAFT_TOO_LARGE",
            format!(
                "草稿超过 V5 文本上限（{} 字节）：{path}",
                MAX_DRAFT_BYTES
            ),
        ));
    }
    let (relative, writable, reason) = fileops::write_state(workspace, scope_id, path)?;
    if !writable {
        return Err(HostError::new(
            "E_V5_FILE_READ_ONLY",
            reason.unwrap_or_else(|| "该文件当前只读，不能保存草稿。".to_string()),
        ));
    }
    let record = DraftRecord {
        schema_version: DRAFT_SCHEMA_VERSION,
        workspace_id: workspace.id.clone(),
        scope_id: scope_id.to_string(),
        path: relative.clone(),
        text: text.to_string(),
        base_version: base_version.map(str::to_string),
        updated_at: now_iso8601(),
    };
    let target = draft_path(state, &workspace.id, scope_id, &relative);
    state.write_json(&target, &record)?;
    Ok(record)
}

pub fn get_draft(
    state: &V5State,
    workspace: &Workspace,
    scope_id: &str,
    path: &str,
) -> Result<Option<DraftRecord>, HostError> {
    let (relative, _writable, _reason) = fileops::write_state(workspace, scope_id, path)?;
    let target = draft_path(state, &workspace.id, scope_id, &relative);
    if !target.exists() {
        return Ok(None);
    }
    let record: DraftRecord = state.read_json(&target)?;
    if record.schema_version != DRAFT_SCHEMA_VERSION {
        return Err(HostError::new(
            "E_V5_STATE",
            format!(
                "草稿 schemaVersion 为 {}，当前只支持 {}。",
                record.schema_version, DRAFT_SCHEMA_VERSION
            ),
        ));
    }
    Ok(Some(record))
}

pub fn clear_draft(
    state: &V5State,
    workspace: &Workspace,
    scope_id: &str,
    path: &str,
) -> Result<bool, HostError> {
    let (relative, _writable, _reason) = fileops::write_state(workspace, scope_id, path)?;
    let target = draft_path(state, &workspace.id, scope_id, &relative);
    let existed = target.is_file();
    if existed {
        fs::remove_file(&target).map_err(|error| {
            HostError::new(
                "E_V5_DRAFT_IO",
                format!("删除草稿失败：{error}"),
            )
        })?;
    }
    Ok(existed)
}

fn draft_path(
    state: &V5State,
    workspace_id: &str,
    scope_id: &str,
    relative: &str,
) -> PathBuf {
    let mut hasher = Sha256::new();
    hasher.update(scope_id.as_bytes());
    hasher.update([0]);
    hasher.update(relative.as_bytes());
    let digest = format!("{:x}", hasher.finalize());
    state
        .workspace_dir(workspace_id)
        .join("drafts")
        .join(format!("{}.json", &digest[..32]))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::v5::model::{
        Component, GitKind, ItemStatus, Role, TestScope, Workspace, SCANNER_VERSION,
    };
    use std::path::Path;
    use std::sync::atomic::{AtomicU64, Ordering};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_dir(label: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!(
            "autotest-v5-drafts-{label}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::SeqCst)
        ));
        fs::create_dir_all(&path).expect("temp dir");
        path
    }

    fn write(root: &Path, relative: &str, text: &str) {
        let path = root.join(relative);
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent).expect("parent");
        }
        fs::write(path, text).expect("write");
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
            git_kind: GitKind::None,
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
                vcs: Default::default(),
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
                    data_roots: vec!["data".into()],
                    code_roots: vec!["src".into()],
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
    fn draft_round_trip_is_state_only_and_requires_writable_root() {
        let root = temp_dir("project");
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        state.ensure().expect("state");
        let workspace = fixture(&root);
        write(&root, "tests/test_a.py", "def test_a():\n    pass\n");
        write(&root, "src/app.py", "print('business')\n");

        let saved = save_draft(
            &state,
            &workspace,
            "scope-test",
            "tests/test_a.py",
            "def test_a():\n    assert True\n",
            Some("v1"),
        )
        .expect("save");
        assert_eq!(saved.path, "tests/test_a.py");
        assert_eq!(saved.base_version.as_deref(), Some("v1"));
        let loaded = get_draft(&state, &workspace, "scope-test", "tests/test_a.py")
            .expect("get")
            .expect("draft");
        assert_eq!(loaded.text, "def test_a():\n    assert True\n");

        let denied = save_draft(
            &state,
            &workspace,
            "scope-test",
            "src/app.py",
            "changed\n",
            None,
        )
        .expect_err("read only");
        assert_eq!(denied.code, "E_V5_FILE_READ_ONLY");

        let too_large = save_draft(
            &state,
            &workspace,
            "scope-test",
            "tests/test_a.py",
            &"x".repeat(MAX_DRAFT_BYTES + 1),
            None,
        )
        .expect_err("large");
        assert_eq!(too_large.code, "E_V5_DRAFT_TOO_LARGE");

        assert!(clear_draft(&state, &workspace, "scope-test", "tests/test_a.py")
            .expect("clear"));
        assert!(!clear_draft(&state, &workspace, "scope-test", "tests/test_a.py")
            .expect("clear again"));
        assert!(get_draft(&state, &workspace, "scope-test", "tests/test_a.py")
            .expect("get")
            .is_none());
        assert!(!root.join("drafts").exists());
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }
}
