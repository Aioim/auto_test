//! Recent projects and the last opened project (`state.json`).
//!
//! Mirrors the sidecar's `state.py`: tiny, non-secret, atomically written.
//! Path resolution honors `AUTOTEST_SIDECAR_STATE`, then `AUTOTEST_STATE_DIR`,
//! then the platform default (`autotest-core/state.json`).

use std::path::{Path, PathBuf};

use serde_json::{json, Value};

use super::fs::atomic_write;
use super::time::now_iso8601_ms;

pub const SCHEMA_VERSION: u32 = 1;
pub const MAX_RECENT: usize = 10;

#[derive(Debug, Clone)]
pub struct SessionState {
    path: PathBuf,
    current: Option<String>,
    recent: Vec<Value>,
    warning: Option<String>,
}

pub fn default_path() -> PathBuf {
    if let Ok(raw) = std::env::var("AUTOTEST_SIDECAR_STATE") {
        if !raw.trim().is_empty() {
            return PathBuf::from(raw);
        }
    }
    if let Ok(raw) = std::env::var("AUTOTEST_STATE_DIR") {
        if !raw.trim().is_empty() {
            return PathBuf::from(raw).join("state.json");
        }
    }
    #[cfg(windows)]
    {
        let base = std::env::var("APPDATA")
            .ok()
            .filter(|value| !value.trim().is_empty())
            .map(PathBuf::from)
            .unwrap_or_else(|| home_dir().join("AppData").join("Roaming"));
        return base.join("autotest-core").join("state.json");
    }
    #[cfg(target_os = "macos")]
    {
        return home_dir()
            .join("Library")
            .join("Application Support")
            .join("autotest-core")
            .join("state.json");
    }
    #[cfg(not(any(windows, target_os = "macos")))]
    {
        let base = std::env::var("XDG_CONFIG_HOME")
            .ok()
            .filter(|value| !value.trim().is_empty())
            .map(PathBuf::from)
            .unwrap_or_else(|| home_dir().join(".config"));
        base.join("autotest-core").join("state.json")
    }
}

fn home_dir() -> PathBuf {
    std::env::var("USERPROFILE")
        .or_else(|_| std::env::var("HOME"))
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from("."))
}

impl SessionState {
    pub fn load(path: impl Into<PathBuf>) -> Self {
        let path = path.into();
        let mut state = Self {
            path,
            current: None,
            recent: Vec::new(),
            warning: None,
        };
        state.reload();
        state
    }

    pub fn path(&self) -> &Path {
        &self.path
    }

    fn reload(&mut self) {
        if !self.path.is_file() {
            return;
        }
        let text = match std::fs::read_to_string(&self.path) {
            Ok(text) => text,
            Err(error) => {
                self.warning = Some(format!("读取 sidecar 状态失败：{error}"));
                return;
            }
        };
        let raw: Value = match serde_json::from_str(&text) {
            Ok(value) => value,
            Err(error) => {
                self.warning = Some(format!("读取 sidecar 状态失败：{error}"));
                return;
            }
        };
        let Some(object) = raw.as_object() else {
            self.warning = Some("sidecar 状态不是对象，已忽略".to_string());
            return;
        };
        self.current = object
            .get("current")
            .and_then(Value::as_str)
            .map(str::to_string);
        self.recent = object
            .get("recent")
            .and_then(Value::as_array)
            .map(|items| {
                items
                    .iter()
                    .filter(|item| item.get("path").and_then(Value::as_str).is_some())
                    .take(MAX_RECENT)
                    .cloned()
                    .collect()
            })
            .unwrap_or_default();
    }

    fn save(&mut self) {
        let payload = json!({
            "schemaVersion": SCHEMA_VERSION,
            "current": self.current,
            "recent": self.recent,
        });
        let text = match serde_json::to_string_pretty(&payload) {
            Ok(text) => text,
            Err(error) => {
                self.warning = Some(format!("写入 sidecar 状态失败：{error}"));
                return;
            }
        };
        if let Some(parent) = self.path.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        if let Err(error) = atomic_write(&self.path, text.as_bytes()) {
            self.warning = Some(format!("写入 sidecar 状态失败：{error}"));
        }
    }

    pub fn remember_project(&mut self, path: &Path, name: &str) -> Value {
        let normalized = path
            .canonicalize()
            .map(|path| path.to_string_lossy().into_owned())
            .unwrap_or_else(|_| path.to_string_lossy().into_owned());
        let key = normalized.to_lowercase();
        self.recent.retain(|item| {
            item.get("path")
                .and_then(Value::as_str)
                .map(|value| value.to_lowercase() != key)
                .unwrap_or(false)
        });
        let entry = json!({
            "path": normalized,
            "name": name,
            "openedAt": now_iso8601_ms(),
        });
        self.recent.insert(0, entry.clone());
        self.recent.truncate(MAX_RECENT);
        self.current = Some(normalized);
        self.save();
        entry
    }

    pub fn clear_current(&mut self) {
        self.current = None;
        self.save();
    }

    pub fn current(&self) -> Option<&str> {
        self.current.as_deref()
    }

    pub fn recent(&self) -> &[Value] {
        &self.recent
    }

    pub fn describe(&self) -> Value {
        json!({
            "path": self.path.to_string_lossy(),
            "current": self.current,
            "recent": self.recent,
            "warning": self.warning,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir(label: &str) -> PathBuf {
        static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let path = std::env::temp_dir().join(format!(
            "autotest-session-state-{label}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, std::sync::atomic::Ordering::SeqCst)
        ));
        std::fs::create_dir_all(&path).expect("temp dir");
        path
    }

    #[test]
    fn remember_project_updates_current_and_dedupes() {
        let base = temp_dir("remember");
        let state_path = base.join("state.json");
        let project = base.join("project");
        std::fs::create_dir_all(&project).expect("project");
        let mut state = SessionState::load(&state_path);
        state.remember_project(&project, "project");
        state.remember_project(&project, "project");
        assert_eq!(
            state.current(),
            Some(project.canonicalize().unwrap().to_string_lossy().as_ref())
        );
        assert_eq!(state.recent().len(), 1);
        let reloaded = SessionState::load(&state_path);
        assert_eq!(reloaded.recent().len(), 1);
        assert_eq!(reloaded.recent()[0]["name"], "project");
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn a_corrupt_state_file_is_a_warning() {
        let base = temp_dir("corrupt");
        std::fs::write(base.join("state.json"), "{oops").expect("corrupt");
        let state = SessionState::load(base.join("state.json"));
        assert!(state.describe()["warning"]
            .as_str()
            .unwrap()
            .contains("读取 sidecar 状态失败"));
        assert!(state.recent().is_empty());
        let _ = std::fs::remove_dir_all(&base);
    }
}
