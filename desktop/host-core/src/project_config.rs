//! Project configuration store (`<appData>/projects.json`).
//!
//! A project configuration is "which roots + which interpreter" for one
//! machine, keyed by the normalized absolute project root. The engine is an
//! app-level capability (the bundled pytest engine), not project metadata;
//! legacy `engineId` entries are ignored on read and dropped on the next save.
//! The descriptor inside the project (`.autotest/autotest.project.yaml`) is a
//! legacy artifact: it can seed roots on first open, but the product no longer
//! generates it for the bundled engine.
//! Mirrors the sidecar's `project/config.py`: atomic writes, corrupt files
//! become a `warning` instead of failing the open, and a saved interpreter
//! that is a Python object repr is dropped on load.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use serde_json::{json, Value};

use super::fs::atomic_write;
use super::paths::{canonicalize_lenient, ProjectRoot};
use super::time::now_iso8601_ms;

pub const STORE_FILE: &str = "projects.json";
pub const SCHEMA_VERSION: u32 = 1;

#[derive(Debug, Clone)]
pub struct ProjectConfig {
    pub root: PathBuf,
    pub roots: Vec<ProjectRoot>,
    pub updated_at: String,
    pub python: Option<String>,
}

impl ProjectConfig {
    pub fn describe(&self) -> Value {
        json!({
            "root": self.root.to_string_lossy(),
            "python": self.python,
            "roots": self.roots.iter().map(describe_root).collect::<Vec<_>>(),
            "updatedAt": self.updated_at,
        })
    }
}

fn describe_root(root: &ProjectRoot) -> Value {
    json!({ "id": root.id, "kind": root.kind, "path": root.path })
}

/// `None` keeps the saved interpreter, `Some(None)` clears it,
/// `Some(Some(path))` stores an absolute path.
#[derive(Debug, Clone, Default)]
pub struct PythonChoice(pub Option<Option<String>>);

pub struct ProjectConfigStore {
    app_data: PathBuf,
    entries: BTreeMap<String, ProjectConfig>,
    warning: Option<String>,
}

impl ProjectConfigStore {
    pub fn new(app_data: impl Into<PathBuf>) -> Self {
        let mut store = Self {
            app_data: app_data.into(),
            entries: BTreeMap::new(),
            warning: None,
        };
        store.load();
        store
    }

    pub fn path(&self) -> PathBuf {
        self.app_data.join(STORE_FILE)
    }

    pub fn warning(&self) -> Option<&str> {
        self.warning.as_deref()
    }

    fn load(&mut self) {
        let path = self.path();
        if !path.is_file() {
            return;
        }
        let text = match std::fs::read_to_string(&path) {
            Ok(text) => text,
            Err(error) => {
                self.warning = Some(format!("读取项目配置失败：{error}"));
                return;
            }
        };
        let raw: Value = match serde_json::from_str(&text) {
            Ok(value) => value,
            Err(error) => {
                self.warning = Some(format!("读取项目配置失败：{error}"));
                return;
            }
        };
        let Some(projects) = raw.get("projects").and_then(Value::as_object) else {
            self.warning = Some("项目配置缺少 projects，已忽略".to_string());
            return;
        };
        for (key, item) in projects {
            let Some(mut config) = parse_entry(item) else {
                self.warning = Some(format!("项目配置中有一条记录无效，已忽略：{key}"));
                continue;
            };
            if let Some(stale) = drop_stale_python(&mut config) {
                let message = format!(
                    "项目 {} 保存的解释器已失效，已恢复自动选择：{stale}",
                    config.root.display()
                );
                self.warning = Some(match self.warning.take() {
                    Some(existing) => format!("{existing}；{message}"),
                    None => message,
                });
            }
            self.entries.insert(key.clone(), config);
        }
    }

    fn save(&mut self) {
        let projects: serde_json::Map<String, Value> = self
            .entries
            .iter()
            .map(|(key, config)| (key.clone(), config.describe()))
            .collect();
        let payload = json!({
            "schemaVersion": SCHEMA_VERSION,
            "projects": Value::Object(projects),
        });
        let text = match serde_json::to_string_pretty(&payload) {
            Ok(text) => text,
            Err(error) => {
                self.warning = Some(format!("项目配置无法序列化：{error}"));
                return;
            }
        };
        if let Some(parent) = self.path().parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        if let Err(error) = atomic_write(&self.path(), format!("{text}\n").as_bytes()) {
            self.warning = Some(format!("写入项目配置失败：{error}"));
        }
    }

    fn key(root: &Path) -> String {
        let resolved = canonicalize_lenient(root).unwrap_or_else(|_| root.to_path_buf());
        let text = resolved.to_string_lossy().into_owned();
        if cfg!(windows) {
            text.to_lowercase()
        } else {
            text
        }
    }

    pub fn get(&self, root: &Path) -> Option<ProjectConfig> {
        self.entries.get(&Self::key(root)).cloned()
    }

    pub fn set(
        &mut self,
        root: &Path,
        roots: Vec<ProjectRoot>,
        python: PythonChoice,
        updated_at: Option<String>,
    ) -> ProjectConfig {
        let key = Self::key(root);
        let previous = self.entries.get(&key);
        let python = match python.0 {
            None => previous.and_then(|config| config.python.clone()),
            Some(value) => value
                .map(|path| path.trim().to_string())
                .filter(|path| !path.is_empty()),
        };
        let config = ProjectConfig {
            root: canonicalize_lenient(root).unwrap_or_else(|_| root.to_path_buf()),
            roots,
            python,
            updated_at: updated_at.unwrap_or_else(now_iso8601_ms),
        };
        self.entries.insert(key, config.clone());
        self.save();
        config
    }

    pub fn remove(&mut self, root: &Path) -> bool {
        let removed = self.entries.remove(&Self::key(root)).is_some();
        if removed {
            self.save();
        }
        removed
    }

    pub fn list(&self) -> Vec<ProjectConfig> {
        self.entries.values().cloned().collect()
    }

    pub fn describe(&self) -> Value {
        json!({
            "path": self.path().to_string_lossy(),
            "count": self.entries.len(),
            "warning": self.warning,
        })
    }
}

fn drop_stale_python(config: &mut ProjectConfig) -> Option<String> {
    let Some(python) = config.python.clone() else {
        return None;
    };
    let text = python.trim().to_string();
    let looks_like_repr = text.starts_with('<') && text.ends_with('>') && text.contains(" at 0x");
    let absolute = Path::new(&text).is_absolute();
    if absolute && !looks_like_repr {
        return None;
    }
    config.python = None;
    Some(python)
}

fn parse_entry(raw: &Value) -> Option<ProjectConfig> {
    let object = raw.as_object()?;
    let root = object.get("root")?.as_str()?.trim();
    if root.is_empty() {
        return None;
    }
    let roots = object
        .get("roots")
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter_map(|item| {
                    let object = item.as_object()?;
                    Some(ProjectRoot {
                        id: object.get("id")?.as_str()?.to_string(),
                        kind: object.get("kind")?.as_str()?.to_string(),
                        path: object.get("path")?.as_str()?.to_string(),
                    })
                })
                .collect::<Vec<_>>()
        })
        .unwrap_or_default();
    let python = object
        .get("python")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .map(str::to_string);
    let updated_at = object
        .get("updatedAt")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    Some(ProjectConfig {
        root: PathBuf::from(root),
        roots,
        updated_at,
        python,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir(label: &str) -> PathBuf {
        static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let path = std::env::temp_dir().join(format!(
            "autotest-project-config-{label}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, std::sync::atomic::Ordering::SeqCst)
        ));
        std::fs::create_dir_all(&path).expect("temp dir");
        path
    }

    fn roots() -> Vec<ProjectRoot> {
        vec![ProjectRoot {
            id: "tests".into(),
            kind: "testCase".into(),
            path: "tests".into(),
        }]
    }

    #[test]
    fn set_get_remove_roundtrips_through_projects_json() {
        let base = temp_dir("roundtrip");
        let project = base.join("project");
        std::fs::create_dir_all(&project).expect("project");
        let mut store = ProjectConfigStore::new(&base);
        let config = store.set(
            &project,
            roots(),
            PythonChoice(Some(Some("C:/Python/python.exe".into()))),
            None,
        );
        assert!(store.path().is_file());
        let loaded = ProjectConfigStore::new(&base);
        let found = loaded.get(&project).expect("found");
        assert_eq!(found.python.as_deref(), Some("C:/Python/python.exe"));
        assert_eq!(found.roots[0].id, "tests");
        let mut store = loaded;
        assert!(store.remove(&project));
        assert!(store.get(&project).is_none());
        assert!(ProjectConfigStore::new(&base).get(&project).is_none());
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn legacy_engine_ids_are_dropped_on_load_and_save() {
        let base = temp_dir("builtin");
        let project = base.join("project");
        std::fs::create_dir_all(&project).expect("project");
        let mut store = ProjectConfigStore::new(&base);
        store.set(&project, roots(), PythonChoice(None), None);
        let path = store.path();
        let mut raw: Value =
            serde_json::from_str(&std::fs::read_to_string(&path).expect("store")).expect("json");
        let key = raw["projects"]
            .as_object()
            .expect("projects")
            .keys()
            .next()
            .cloned()
            .expect("entry");
        raw["projects"]
            .get_mut(&key)
            .and_then(Value::as_object_mut)
            .expect("entry")
            .insert("engineId".into(), json!("builtin-pytest"));
        std::fs::write(&path, raw.to_string()).expect("legacy store");
        let loaded = ProjectConfigStore::new(&base);
        assert_eq!(loaded.get(&project).expect("found").roots.len(), 1);
        let mut store = loaded;
        let config = store.set(&project, roots(), PythonChoice(None), None);
        assert_eq!(config.roots.len(), 1);
        let text = std::fs::read_to_string(store.path()).expect("store text");
        assert!(!text.contains("engineId"), "{text}");
        assert!(!text.contains("builtin-pytest"), "{text}");
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn a_corrupt_store_becomes_a_warning() {
        let base = temp_dir("corrupt");
        std::fs::write(base.join(STORE_FILE), "{not json").expect("corrupt");
        let store = ProjectConfigStore::new(&base);
        assert!(store.warning().unwrap().contains("读取项目配置失败"));
        assert!(store.list().is_empty());
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn a_stale_object_repr_python_is_dropped() {
        let base = temp_dir("stale");
        let project = base.join("project");
        std::fs::create_dir_all(&project).expect("project");
        let mut store = ProjectConfigStore::new(&base);
        store.set(
            &project,
            roots(),
            PythonChoice(Some(Some("<object object at 0x1>".into()))),
            None,
        );
        let store = ProjectConfigStore::new(&base);
        let config = store.get(&project).expect("entry");
        assert!(config.python.is_none());
        assert!(store.warning().unwrap().contains("已恢复自动选择"));
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn keep_semantics_preserve_the_saved_python() {
        let base = temp_dir("keep");
        let project = base.join("project");
        std::fs::create_dir_all(&project).expect("project");
        let mut store = ProjectConfigStore::new(&base);
        store.set(
            &project,
            roots(),
            PythonChoice(Some(Some("C:/a/python.exe".into()))),
            None,
        );
        let kept = store.set(&project, roots(), PythonChoice(None), None);
        assert_eq!(kept.python.as_deref(), Some("C:/a/python.exe"));
        let cleared = store.set(&project, roots(), PythonChoice(Some(None)), None);
        assert!(cleared.python.is_none());
        let _ = std::fs::remove_dir_all(&base);
    }
}
