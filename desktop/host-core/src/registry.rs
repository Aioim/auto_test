//! Engine registry v2: installed packages outside the project.
//!
//! The registry stores only identity and location (`engines-v2.json`); the
//! manifest is re-read on every access so an edited package is noticed. Trust is
//! a separate store, and a disabled entry is treated as "no engine" by the
//! project opener. Mirrors the sidecar's `engines/registry.py`.

use std::collections::HashMap;
use std::path::{Path, PathBuf};

use serde_json::Value;

use super::error::HostError;
use super::manifest::{load_manifest, EngineManifest};

pub const STORE_FILE: &str = "engines-v2.json";
pub const SCHEMA_VERSION: i64 = 2;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RegistryEntry {
    pub id: String,
    pub root: PathBuf,
    pub enabled: bool,
    pub registered_at: String,
}

/// Registry reader for one application-data directory.
pub struct Registry {
    app_data: PathBuf,
}

impl Registry {
    pub fn new(app_data: impl Into<PathBuf>) -> Self {
        Self {
            app_data: app_data.into(),
        }
    }

    pub fn path(&self) -> PathBuf {
        self.app_data.join(STORE_FILE)
    }

    pub fn list(&self) -> Vec<RegistryEntry> {
        let mut entries: Vec<RegistryEntry> = self.load().into_values().collect();
        entries.sort_by(|left, right| left.id.cmp(&right.id));
        entries
    }

    pub fn find(&self, engine_id: &str) -> Option<RegistryEntry> {
        self.load().remove(engine_id)
    }

    /// Load a registered, enabled manifest by id.
    pub fn load_engine(&self, engine_id: &str) -> Result<EngineManifest, HostError> {
        let Some(entry) = self.find(engine_id) else {
            return Err(HostError::new(
                "E_ENGINE_NOT_FOUND",
                format!("引擎未注册：{engine_id}"),
            ));
        };
        if !entry.enabled {
            return Err(HostError::new(
                "E_ENGINE_NOT_FOUND",
                format!("引擎已停用：{engine_id}"),
            ));
        }
        let manifest = load_manifest(&entry.root).map_err(|error| error.to_host_error())?;
        if manifest.id != engine_id {
            return Err(HostError::new(
                "E_ENGINE_NOT_FOUND",
                format!(
                    "引擎目录里的清单 id（{}）与注册 id（{engine_id}）不一致",
                    manifest.id
                ),
            ));
        }
        Ok(manifest)
    }

    fn load(&self) -> HashMap<String, RegistryEntry> {
        let path = self.path();
        let Ok(text) = std::fs::read_to_string(&path) else {
            return HashMap::new();
        };
        let Ok(value) = serde_json::from_str::<Value>(&text) else {
            return HashMap::new();
        };
        let Some(engines) = value.get("engines").and_then(Value::as_object) else {
            return HashMap::new();
        };
        engines
            .iter()
            .filter_map(|(id, item)| {
                let root = item.get("root").and_then(Value::as_str)?;
                Some((
                    id.clone(),
                    RegistryEntry {
                        id: id.clone(),
                        root: PathBuf::from(root),
                        enabled: item.get("enabled").and_then(Value::as_bool).unwrap_or(true),
                        registered_at: item
                            .get("registeredAt")
                            .and_then(Value::as_str)
                            .unwrap_or_default()
                            .to_string(),
                    },
                ))
            })
            .collect()
    }
}

/// The registry file path for an application-data directory.
pub fn registry_path(app_data: &Path) -> PathBuf {
    app_data.join(STORE_FILE)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir(label: &str) -> PathBuf {
        static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let path = std::env::temp_dir().join(format!(
            "autotest-host-registry-{label}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, std::sync::atomic::Ordering::SeqCst)
        ));
        std::fs::create_dir_all(&path).expect("create temp dir");
        path
    }

    fn write_engine(directory: &Path, id: &str) -> PathBuf {
        let root = directory.join(format!("engine-{id}"));
        std::fs::create_dir_all(&root).expect("engine dir");
        std::fs::write(
            root.join("autotest.engine.yaml"),
            format!(
                "schemaVersion: 2\nid: \"{id}\"\nkind: \"installed\"\nprotocol: \"2.1\"\n\
                 language: {{ id: \"python\" }}\nruntime: {{ kind: \"python\" }}\n"
            ),
        )
        .expect("manifest");
        root
    }

    fn write_registry(app_data: &Path, entries: &[(&str, &Path, bool)]) {
        std::fs::create_dir_all(app_data).expect("appdata");
        let engines: serde_json::Map<String, Value> = entries
            .iter()
            .map(|(id, root, enabled)| {
                (
                    (*id).to_string(),
                    serde_json::json!({
                        "root": root.to_string_lossy(),
                        "enabled": enabled,
                        "registeredAt": "2026-01-01T00:00:00.000Z",
                    }),
                )
            })
            .collect();
        let text = serde_json::to_string_pretty(&serde_json::json!({
            "schemaVersion": SCHEMA_VERSION,
            "engines": engines,
        }))
        .expect("json");
        std::fs::write(registry_path(app_data), format!("{text}\n")).expect("write registry");
    }

    #[test]
    fn loads_a_registered_engine() {
        let directory = temp_dir("load");
        let root = write_engine(&directory, "demo");
        write_registry(&directory, &[("demo", &root, true)]);

        let registry = Registry::new(&directory);
        let entry = registry.find("demo").expect("registered");
        assert!(entry.enabled);
        assert_eq!(entry.registered_at, "2026-01-01T00:00:00.000Z");
        let manifest = registry.load_engine("demo").expect("manifest");
        assert_eq!(manifest.id, "demo");
        assert_eq!(registry.list().len(), 1);
        let _ = std::fs::remove_dir_all(&directory);
    }

    #[test]
    fn a_disabled_engine_is_not_found() {
        let directory = temp_dir("disabled");
        let root = write_engine(&directory, "demo");
        write_registry(&directory, &[("demo", &root, false)]);
        let registry = Registry::new(&directory);
        let error = registry.load_engine("demo").expect_err("disabled");
        assert_eq!(error.code, "E_ENGINE_NOT_FOUND");
        let _ = std::fs::remove_dir_all(&directory);
    }

    #[test]
    fn an_unknown_engine_is_not_found() {
        let directory = temp_dir("unknown");
        let registry = Registry::new(&directory);
        let error = registry.load_engine("nope").expect_err("unknown");
        assert_eq!(error.code, "E_ENGINE_NOT_FOUND");
        assert!(registry.list().is_empty());
        let _ = std::fs::remove_dir_all(&directory);
    }

    #[test]
    fn a_manifest_id_mismatch_is_not_found() {
        let directory = temp_dir("mismatch");
        let root = write_engine(&directory, "other");
        write_registry(&directory, &[("demo", &root, true)]);
        let registry = Registry::new(&directory);
        let error = registry.load_engine("demo").expect_err("mismatch");
        assert_eq!(error.code, "E_ENGINE_NOT_FOUND");
        assert!(error.message.contains("不一致"));
        let _ = std::fs::remove_dir_all(&directory);
    }

    #[test]
    fn a_corrupt_registry_reads_as_empty() {
        let directory = temp_dir("corrupt");
        std::fs::write(registry_path(&directory), "{not json").expect("write");
        let registry = Registry::new(&directory);
        assert!(registry.list().is_empty());
        assert!(registry.find("demo").is_none());
        let _ = std::fs::remove_dir_all(&directory);
    }

    #[test]
    fn entries_are_sorted_by_id() {
        let directory = temp_dir("sort");
        let alpha = write_engine(&directory, "alpha");
        let beta = write_engine(&directory, "beta");
        write_registry(
            &directory,
            &[("beta", &beta, true), ("alpha", &alpha, true)],
        );
        let ids: Vec<String> = Registry::new(&directory)
            .list()
            .into_iter()
            .map(|entry| entry.id)
            .collect();
        assert_eq!(ids, vec!["alpha", "beta"]);
        let _ = std::fs::remove_dir_all(&directory);
    }
}
