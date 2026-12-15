//! V5 machine-local state directory.
//!
//! V5 uses one new state root and never reads the old `projects.json`,
//! `.autotest` project files, engine registry or trust store. Metadata writes
//! are atomic (temp file + rename) and cross-process guarded by a lock file.

use std::fs;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use serde::de::DeserializeOwned;
use serde::Serialize;
use sha2::{Digest, Sha256};

use crate::home::expand_user;
use crate::error::HostError;
use super::filelock::FileLock;
use super::model::{Workspace, WorkspacesIndex, SCHEMA_VERSION};

pub const STATE_SCHEMA_ERROR: &str = "E_V5_STATE";
pub const OVERRIDE_ERROR: &str = "E_V5_OVERRIDE";

#[derive(Debug, Clone)]
pub struct V5State {
    root: PathBuf,
}

impl V5State {
    pub fn new(root: impl Into<PathBuf>) -> Self {
        let root = expand_user(&root.into().to_string_lossy());
        Self { root }
    }

    /// Resolve the V5 state directory.
    ///
    /// `AUTOTEST_STATE_DIR` is the only environment override. Old
    /// `AUTOTEST_APP_DATA` and `%APPDATA%/autotest-core` are deliberately not
    /// consulted.
    pub fn default_dir() -> PathBuf {
        if let Ok(raw) = std::env::var("AUTOTEST_STATE_DIR") {
            if !raw.trim().is_empty() {
                return expand_user(&raw);
            }
        }
        #[cfg(windows)]
        {
            let base = std::env::var_os("LOCALAPPDATA")
                .map(PathBuf::from)
                .or_else(|| {
                    std::env::var_os("USERPROFILE")
                        .map(PathBuf::from)
                        .map(|home| home.join("AppData").join("Local"))
                })
                .unwrap_or_else(|| PathBuf::from("."));
            base.join("autotest")
        }
        #[cfg(target_os = "macos")]
        {
            std::env::var_os("HOME")
                .map(PathBuf::from)
                .unwrap_or_else(|| PathBuf::from("."))
                .join("Library")
                .join("Application Support")
                .join("autotest")
        }
        #[cfg(all(unix, not(target_os = "macos")))]
        {
            if let Some(base) = std::env::var_os("XDG_STATE_HOME").map(PathBuf::from) {
                return base.join("autotest");
            }
            std::env::var_os("HOME")
                .map(PathBuf::from)
                .unwrap_or_else(|| PathBuf::from("."))
                .join(".local")
                .join("state")
                .join("autotest")
        }
    }

    pub fn from_explicit(root: Option<&Path>) -> Self {
        match root {
            Some(root) => Self::new(root),
            None => Self::new(Self::default_dir()),
        }
    }

    pub fn root(&self) -> &Path {
        &self.root
    }

    pub fn ensure(&self) -> Result<(), HostError> {
        fs::create_dir_all(self.root.join("workspaces")).map_err(io_state)?;
        fs::create_dir_all(self.root.join("locks")).map_err(io_state)?;
        fs::create_dir_all(self.root.join("adapters")).map_err(io_state)?;
        Ok(())
    }

    pub fn index_path(&self) -> PathBuf {
        self.root.join("workspaces.json")
    }

    pub fn workspace_dir(&self, id: &str) -> PathBuf {
        self.root.join("workspaces").join(id)
    }

    pub fn model_path(&self, id: &str) -> PathBuf {
        self.workspace_dir(id).join("model.json")
    }

    pub fn runtime_path(&self, id: &str) -> PathBuf {
        self.workspace_dir(id).join("runtime.json")
    }

    pub fn scope_dir(&self, workspace_id: &str, scope_id: &str) -> PathBuf {
        self.workspace_dir(workspace_id).join("scopes").join(scope_id)
    }

    pub fn resolved_path(&self, workspace_id: &str, scope_id: &str) -> PathBuf {
        self.scope_dir(workspace_id, scope_id).join("resolved.json")
    }

    pub fn load_index(&self) -> Result<WorkspacesIndex, HostError> {
        if !self.index_path().exists() {
            return Ok(WorkspacesIndex::default());
        }
        let index: WorkspacesIndex = self.read_json(&self.index_path())?;
        if index.schema_version != SCHEMA_VERSION {
            return Err(HostError::new(
                STATE_SCHEMA_ERROR,
                format!(
                    "workspaces.json 的 schemaVersion 是 {}，当前只支持 {}；V5 不迁移旧状态。",
                    index.schema_version, SCHEMA_VERSION
                ),
            ));
        }
        Ok(index)
    }

    pub fn save_index(&self, index: &WorkspacesIndex) -> Result<(), HostError> {
        self.ensure()?;
        self.write_json(&self.index_path(), index)
    }

    pub fn load_model(&self, id: &str) -> Result<Workspace, HostError> {
        validate_id(id)?;
        let path = self.model_path(id);
        if !path.exists() {
            return Err(HostError::new(
                "E_V5_WORKSPACE_NOT_FOUND",
                format!("工作区 {id} 的模型不存在，请重新扫描或重新添加目录。"),
            ));
        }
        let model: Workspace = self.read_json(&path)?;
        if model.schema_version != SCHEMA_VERSION {
            return Err(HostError::new(
                STATE_SCHEMA_ERROR,
                format!(
                    "工作区模型的 schemaVersion 是 {}，当前只支持 {}。",
                    model.schema_version, SCHEMA_VERSION
                ),
            ));
        }
        Ok(model)
    }

    pub fn save_model(&self, model: &Workspace) -> Result<(), HostError> {
        validate_id(&model.id)?;
        self.ensure()?;
        fs::create_dir_all(self.workspace_dir(&model.id)).map_err(io_state)?;
        self.write_json(&self.model_path(&model.id), model)
    }

    pub fn delete_workspace_state(&self, id: &str) -> Result<(), HostError> {
        validate_id(id)?;
        let dir = self.workspace_dir(id);
        if dir.exists() {
            fs::remove_dir_all(&dir).map_err(io_state)?;
        }
        Ok(())
    }

    pub fn read_json<T: DeserializeOwned>(&self, path: &Path) -> Result<T, HostError> {
        let bytes = fs::read(path).map_err(|error| {
            HostError::new(
                STATE_SCHEMA_ERROR,
                format!("读取状态文件失败（{}）：{error}", path.display()),
            )
        })?;
        serde_json::from_slice(&bytes).map_err(|error| {
            HostError::new(
                STATE_SCHEMA_ERROR,
                format!(
                    "状态文件无法解析（{}）：{error}。文件已保留；派生状态可删除后重建。",
                    path.display()
                ),
            )
        })
    }

    pub fn write_json<T: Serialize>(&self, path: &Path, value: &T) -> Result<(), HostError> {
        let parent = path
            .parent()
            .ok_or_else(|| HostError::new(STATE_SCHEMA_ERROR, "状态文件没有父目录"))?;
        fs::create_dir_all(parent).map_err(io_state)?;
        let mut bytes = serde_json::to_vec_pretty(value).map_err(|error| {
            HostError::new(STATE_SCHEMA_ERROR, format!("序列化状态失败：{error}"))
        })?;
        bytes.push(b'\n');

        crate::fs::atomic_write(path, &bytes).map_err(io_state)
    }

    pub fn lock(&self, name: &str, timeout: Duration) -> Result<StateLock, HostError> {
        validate_lock_name(name)?;
        self.ensure()?;
        let path = self.root.join("locks").join(format!("{name}.lock"));
        let started = Instant::now();
        loop {
            match FileLock::try_acquire(&path) {
                Ok(Some(guard)) => return Ok(StateLock { _guard: guard }),
                Ok(None) => {
                    if started.elapsed() >= timeout {
                        return Err(HostError::new(
                            STATE_SCHEMA_ERROR,
                            format!("等待状态锁超时：{}", path.display()),
                        ));
                    }
                    std::thread::sleep(Duration::from_millis(25));
                }
                Err(error) => return Err(io_state(error)),
            }
        }
    }

    /// True when another open handle currently holds this lock. The probe
    /// acquires and immediately releases the lock when it is free.
    pub fn is_lock_held(&self, name: &str) -> bool {
        if validate_lock_name(name).is_err() {
            return false;
        }
        let path = self.root.join("locks").join(format!("{name}.lock"));
        FileLock::is_held(&path).unwrap_or(false)
    }

    /// Generate a new opaque ID. Workspace IDs are persisted, so relocating a
    /// workspace keeps its ID and history.
    pub fn new_workspace_id(&self, root: &Path) -> String {
        new_id("ws", &root.to_string_lossy())
    }

    pub fn new_component_id(workspace_id: &str, path: &str) -> String {
        stable_id("cmp", &format!("{workspace_id}\0{path}"))
    }

    pub fn new_scope_id(component_id: &str, runner: &str, root: &str, identity: &str) -> String {
        stable_id(
            "scope",
            &format!("{component_id}\0{runner}\0{root}\0{identity}"),
        )
    }
}

pub struct StateLock {
    _guard: FileLock,
}

fn validate_id(id: &str) -> Result<(), HostError> {
    if id.is_empty() || id.len() > 80 {
        return Err(HostError::new(STATE_SCHEMA_ERROR, "状态 ID 长度非法"));
    }
    if !id
        .chars()
        .all(|character| character.is_ascii_alphanumeric() || character == '-' || character == '_')
    {
        return Err(HostError::new(STATE_SCHEMA_ERROR, "状态 ID 含非法字符"));
    }
    Ok(())
}

fn validate_lock_name(name: &str) -> Result<(), HostError> {
    if name.is_empty()
        || name.len() > 80
        || !name
            .chars()
            .all(|character| character.is_ascii_alphanumeric() || character == '-' || character == '_')
    {
        return Err(HostError::new(STATE_SCHEMA_ERROR, "状态锁名称非法"));
    }
    Ok(())
}

fn io_state(error: std::io::Error) -> HostError {
    HostError::new(STATE_SCHEMA_ERROR, format!("状态目录读写失败：{error}"))
}

fn stable_id(prefix: &str, input: &str) -> String {
    let digest = Sha256::digest(input.as_bytes());
    let hex: String = digest.iter().take(8).map(|byte| format!("{byte:02x}")).collect();
    format!("{prefix}-{hex}")
}

fn new_id(prefix: &str, input: &str) -> String {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_nanos())
        .unwrap_or(0);
    stable_id(
        prefix,
        &format!("{input}\0{nanos}\0{}", std::process::id()),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::v5::model::{ItemStatus, Workspace, SCANNER_VERSION};
    use std::sync::atomic::{AtomicU64, Ordering};

    static TEMP_COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_state(label: &str) -> V5State {
        let root = std::env::temp_dir().join(format!(
            "autotest-v5-state-{label}-{}-{}",
            std::process::id(),
            TEMP_COUNTER.fetch_add(1, Ordering::SeqCst)
        ));
        let state = V5State::new(root);
        state.ensure().expect("state");
        state
    }

    #[test]
    fn index_round_trips_and_unknown_schema_is_rejected() {
        let state = temp_state("index");
        let mut index = WorkspacesIndex::default();
        index.current = Some("ws-1".into());
        state.save_index(&index).expect("save");
        assert_eq!(state.load_index().expect("load").current.as_deref(), Some("ws-1"));
        fs::write(
            state.index_path(),
            "{\"schemaVersion\":99,\"workspaces\":[]}",
        )
        .expect("write");
        assert_eq!(state.load_index().unwrap_err().code, STATE_SCHEMA_ERROR);
        let _ = fs::remove_dir_all(state.root());
    }

    #[test]
    fn corrupt_metadata_is_reported_and_kept() {
        let state = temp_state("corrupt");
        fs::write(state.index_path(), "not json").expect("write");
        let error = state.load_index().unwrap_err();
        assert_eq!(error.code, STATE_SCHEMA_ERROR);
        assert!(state.index_path().exists());
        let _ = fs::remove_dir_all(state.root());
    }

    #[test]
    fn lock_is_exclusive_until_dropped() {
        let state = temp_state("lock");
        let held = state
            .lock("workspaces", Duration::from_millis(10))
            .expect("first lock");
        assert!(state.lock("workspaces", Duration::from_millis(10)).is_err());
        drop(held);
        assert!(state.lock("workspaces", Duration::from_millis(10)).is_ok());
        let _ = fs::remove_dir_all(state.root());
    }

    #[test]
    fn model_round_trips() {
        let state = temp_state("model");
        let workspace = Workspace {
            schema_version: SCHEMA_VERSION,
            id: "ws-test".into(),
            name: "demo".into(),
            root: "E:/demo".into(),
            scan_root: "E:/demo".into(),
            git_root: None,
            git_kind: Default::default(),
            added_at: "a".into(),
            scanned_at: "b".into(),
            scanner_version: SCANNER_VERSION.into(),
            status: ItemStatus::Present,
            stale: false,
            env_root: ".".into(),
            components: Vec::new(),
            warnings: Vec::new(),
            stats: Default::default(),
        };
        state.save_model(&workspace).expect("save");
        assert_eq!(state.load_model("ws-test").expect("load").name, "demo");
        assert!(state.load_model("../escape").is_err());
        let _ = fs::remove_dir_all(state.root());
    }
}
