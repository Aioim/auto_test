//! Engine trust for v2 manifests.
//!
//! Two scopes:
//!
//! * `installed`: a persisted strict record. Manifest hash, adapter-entry hash
//!   and (when declared) the integrity file must match; any byte change revokes
//!   trust.
//! * `project`: a project-local engine confirmed once per application session,
//!   keyed by its package root. A changed entry only warns; the user is asked
//!   again after a restart.
//!
//! The check is a pure function of the manifest plus the stored record, and the
//! lifecycle calls it **before** spawning anything. Mirrors the sidecar's
//! `engines/trust.py`, including the `trust-v2.json` file format, so a record
//! written by one host is understood by the other.

use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};

use super::error::HostError;
use super::fs::atomic_write;
use super::manifest::EngineManifest;
use super::time::now_iso8601_ms;

pub const STORE_FILE: &str = "trust-v2.json";
pub const SCHEMA_VERSION: i64 = 2;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TrustScope {
    Installed,
    Project,
}

impl TrustScope {
    pub fn as_str(self) -> &'static str {
        match self {
            TrustScope::Installed => "installed",
            TrustScope::Project => "project",
        }
    }
}

/// The result of a trust check; the frontend switches on `state`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TrustState {
    pub ok: bool,
    pub scope: &'static str,
    pub reasons: Vec<String>,
    pub changed: bool,
    pub manifest_hash: Option<String>,
    pub entry_hash: Option<String>,
    pub integrity_hash: Option<String>,
}

impl TrustState {
    fn new(scope: TrustScope) -> Self {
        Self {
            ok: false,
            scope: scope.as_str(),
            reasons: Vec::new(),
            changed: false,
            manifest_hash: None,
            entry_hash: None,
            integrity_hash: None,
        }
    }

    pub fn as_value(&self) -> Value {
        json!({
            "state": if self.ok { "trusted" } else { "untrusted" },
            "ok": self.ok,
            "scope": self.scope,
            "reasons": self.reasons,
            "changed": self.changed,
            "manifestHash": self.manifest_hash,
            "entryHash": self.entry_hash,
            "integrityHash": self.integrity_hash,
        })
    }

    /// The state of "nothing has been confirmed yet" for `scope`.
    pub fn untrusted(scope: TrustScope) -> Self {
        let mut state = Self::new(scope);
        state.reasons.push("引擎未受信任".to_string());
        state
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
struct TrustRecord {
    root: String,
    #[serde(default)]
    manifest_hash: Option<String>,
    #[serde(default)]
    entry_hash: Option<String>,
    #[serde(default)]
    integrity_hash: Option<String>,
    #[serde(default)]
    by: String,
    #[serde(default)]
    trusted_at: String,
}

/// Trust store for one application-data directory.
pub struct EngineTrust {
    app_data: PathBuf,
    project: Mutex<HashMap<String, TrustRecord>>,
}

impl EngineTrust {
    pub fn new(app_data: impl Into<PathBuf>) -> Self {
        Self {
            app_data: app_data.into(),
            project: Mutex::new(HashMap::new()),
        }
    }

    pub fn path(&self) -> PathBuf {
        self.app_data.join(STORE_FILE)
    }

    /// Check whether `manifest` is trusted for `scope`.
    pub fn check(&self, manifest: &EngineManifest, scope: TrustScope) -> TrustState {
        let (manifest_hash, entry_hash, integrity_hash) = hashes(manifest);
        let mut state = TrustState::new(scope);
        state.manifest_hash = manifest_hash;
        state.entry_hash = entry_hash;
        state.integrity_hash = integrity_hash;

        match scope {
            TrustScope::Installed => {
                let record = self.load().get(&manifest.id).cloned();
                let Some(record) = record else {
                    state.reasons.push("引擎未受信任".to_string());
                    return state;
                };
                let root = manifest.root().to_string_lossy().to_string();
                if record.root != root {
                    state.reasons.push("引擎目录与信任记录不一致".to_string());
                }
                if record.manifest_hash != state.manifest_hash {
                    state.reasons.push("清单已变化".to_string());
                }
                if record.entry_hash != state.entry_hash {
                    state.reasons.push("适配器入口已变化".to_string());
                }
                if manifest.integrity_files.is_some()
                    && (state.integrity_hash.is_none()
                        || record.integrity_hash != state.integrity_hash)
                {
                    state.reasons.push("完整性校验失败或文件缺失".to_string());
                }
                state.ok = state.reasons.is_empty();
                state
            }
            TrustScope::Project => {
                let record = self
                    .project
                    .lock()
                    .unwrap_or_else(|poisoned| poisoned.into_inner())
                    .get(&manifest.id)
                    .cloned();
                let Some(record) = record else {
                    state.reasons.push("项目引擎需要确认信任".to_string());
                    return state;
                };
                let root = manifest.root().to_string_lossy().to_string();
                if record.root != root {
                    state
                        .reasons
                        .push("项目引擎目录与确认记录不一致".to_string());
                    return state;
                }
                let changed = record.manifest_hash != state.manifest_hash
                    || record.entry_hash != state.entry_hash;
                state.ok = true;
                state.changed = changed;
                if changed {
                    state
                        .reasons
                        .push("引擎文件在本次会话中发生变化".to_string());
                }
                state
            }
        }
    }

    /// Record the current hashes as trusted.
    pub fn trust(
        &self,
        manifest: &EngineManifest,
        scope: TrustScope,
        by: &str,
    ) -> Result<TrustState, HostError> {
        let (manifest_hash, entry_hash, integrity_hash) = hashes(manifest);
        let record = TrustRecord {
            root: manifest.root().to_string_lossy().to_string(),
            manifest_hash: manifest_hash.clone(),
            entry_hash: entry_hash.clone(),
            integrity_hash: integrity_hash.clone(),
            by: by.to_string(),
            trusted_at: now_iso8601_ms(),
        };

        match scope {
            TrustScope::Project => {
                self.project
                    .lock()
                    .unwrap_or_else(|poisoned| poisoned.into_inner())
                    .insert(manifest.id.clone(), record);
            }
            TrustScope::Installed => {
                let mut data = self.load();
                data.insert(manifest.id.clone(), record);
                self.save(&data)?;
            }
        }

        Ok(TrustState {
            ok: true,
            scope: scope.as_str(),
            reasons: Vec::new(),
            changed: false,
            manifest_hash,
            entry_hash,
            integrity_hash,
        })
    }

    /// Remove a trust record; `true` when something was removed.
    pub fn revoke(&self, engine_id: &str, scope: TrustScope) -> Result<bool, HostError> {
        match scope {
            TrustScope::Project => Ok(self
                .project
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner())
                .remove(engine_id)
                .is_some()),
            TrustScope::Installed => {
                let mut data = self.load();
                if data.remove(engine_id).is_none() {
                    return Ok(false);
                }
                self.save(&data)?;
                Ok(true)
            }
        }
    }

    /// The stored records, for the settings/diagnostics page.
    pub fn describe(&self) -> Value {
        let installed: Map<String, Value> = self
            .load()
            .into_iter()
            .filter_map(|(id, record)| serde_json::to_value(record).ok().map(|value| (id, value)))
            .collect();
        let project: Map<String, Value> = self
            .project
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .iter()
            .filter_map(|(id, record)| {
                serde_json::to_value(record)
                    .ok()
                    .map(|value| (id.clone(), value))
            })
            .collect();
        json!({
            "schemaVersion": SCHEMA_VERSION,
            "installed": installed,
            "project": project,
        })
    }

    fn load(&self) -> HashMap<String, TrustRecord> {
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
            .filter_map(|(id, raw)| {
                serde_json::from_value::<TrustRecord>(raw.clone())
                    .ok()
                    .map(|record| (id.clone(), record))
            })
            .collect()
    }

    fn save(&self, engines: &HashMap<String, TrustRecord>) -> Result<(), HostError> {
        let mut object = Map::new();
        for (id, record) in engines {
            let value = serde_json::to_value(record)
                .map_err(|error| HostError::io(format!("信任记录无法序列化：{error}")))?;
            object.insert(id.clone(), value);
        }
        let text = serde_json::to_string_pretty(&json!({
            "schemaVersion": SCHEMA_VERSION,
            "engines": object,
        }))
        .map_err(|error| HostError::io(format!("信任记录无法序列化：{error}")))?;
        let path = self.path();
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent).map_err(|error| {
                HostError::io(format!(
                    "无法创建应用数据目录：{}（{error}）",
                    parent.display()
                ))
            })?;
        }
        atomic_write(&path, format!("{text}\n").as_bytes())
            .map_err(|error| HostError::io(format!("写入信任记录失败：{error}")))
    }
}

fn hashes(manifest: &EngineManifest) -> (Option<String>, Option<String>, Option<String>) {
    (
        manifest.manifest_hash(),
        manifest.adapter_entry_hash(),
        manifest.integrity_hash(),
    )
}

/// Convenience for callers that only have a path.
pub fn trust_store_path(app_data: &Path) -> PathBuf {
    app_data.join(STORE_FILE)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::manifest::load_manifest;

    fn temp_dir(label: &str) -> PathBuf {
        static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let path = std::env::temp_dir().join(format!(
            "autotest-host-trust-{label}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, std::sync::atomic::Ordering::SeqCst)
        ));
        std::fs::create_dir_all(&path).expect("create temp dir");
        path
    }

    const MANIFEST: &str =
        "schemaVersion: 2\nid: \"demo\"\nkind: \"installed\"\nprotocol: \"2.1\"\n\
language: { id: \"python\" }\nruntime: { kind: \"python\" }\n\
analysis:\n  adapter:\n    command: [\"{python}\", \"-m\", \"scripts.adapter\"]\n";

    fn write_manifest(directory: &Path, text: &str) -> PathBuf {
        let path = directory.join("autotest.engine.yaml");
        std::fs::write(&path, text).expect("write manifest");
        path
    }

    #[test]
    fn an_unknown_engine_is_untrusted() {
        let directory = temp_dir("unknown");
        let path = write_manifest(&directory, MANIFEST);
        let manifest = load_manifest(&path).expect("manifest");
        let trust = EngineTrust::new(directory.join("appdata"));
        let state = trust.check(&manifest, TrustScope::Installed);
        assert!(!state.ok);
        assert_eq!(state.reasons, vec!["引擎未受信任".to_string()]);
        assert!(state.manifest_hash.is_some());
        let _ = std::fs::remove_dir_all(&directory);
    }

    #[test]
    fn trust_persists_across_instances() {
        let directory = temp_dir("persist");
        let path = write_manifest(&directory, MANIFEST);
        let manifest = load_manifest(&path).expect("manifest");
        let app_data = directory.join("appdata");
        let trust = EngineTrust::new(&app_data);
        trust
            .trust(&manifest, TrustScope::Installed, "user")
            .expect("trust");
        assert!(trust.path().is_file());

        let reloaded = EngineTrust::new(&app_data);
        let state = reloaded.check(&manifest, TrustScope::Installed);
        assert!(state.ok, "{:?}", state.reasons);
        assert!(state.reasons.is_empty());

        let stored = reloaded.describe();
        assert_eq!(stored["schemaVersion"], 2);
        assert!(stored["installed"]["demo"].is_object());
        assert_eq!(stored["installed"]["demo"]["by"], "user");
        let _ = std::fs::remove_dir_all(&directory);
    }

    #[test]
    fn a_changed_manifest_revokes_trust() {
        let directory = temp_dir("changed");
        let path = write_manifest(&directory, MANIFEST);
        let manifest = load_manifest(&path).expect("manifest");
        let trust = EngineTrust::new(directory.join("appdata"));
        trust
            .trust(&manifest, TrustScope::Installed, "user")
            .expect("trust");

        // One extra comment byte changes the manifest hash.
        write_manifest(&directory, &format!("{MANIFEST}# changed\n"));
        let changed = load_manifest(&path).expect("manifest");
        let state = trust.check(&changed, TrustScope::Installed);
        assert!(!state.ok);
        assert!(
            state.reasons.iter().any(|reason| reason == "清单已变化"),
            "{state:?}"
        );
        let _ = std::fs::remove_dir_all(&directory);
    }

    #[test]
    fn a_changed_adapter_entry_revokes_trust() {
        let directory = temp_dir("entry");
        let path = write_manifest(&directory, MANIFEST);
        std::fs::create_dir_all(directory.join("scripts")).expect("scripts");
        let entry = directory.join("scripts").join("adapter.py");
        std::fs::write(&entry, "print('one')\n").expect("entry");

        let manifest = load_manifest(&path).expect("manifest");
        let trust = EngineTrust::new(directory.join("appdata"));
        trust
            .trust(&manifest, TrustScope::Installed, "user")
            .expect("trust");

        std::fs::write(&entry, "print('two')\n").expect("change entry");
        let state = trust.check(&manifest, TrustScope::Installed);
        assert!(!state.ok);
        assert!(
            state
                .reasons
                .iter()
                .any(|reason| reason == "适配器入口已变化"),
            "{state:?}"
        );
        let _ = std::fs::remove_dir_all(&directory);
    }

    #[test]
    fn project_trust_is_session_only_and_warns_on_change() {
        let directory = temp_dir("project");
        let path = write_manifest(&directory, MANIFEST);
        let manifest = load_manifest(&path).expect("manifest");
        let trust = EngineTrust::new(directory.join("appdata"));

        let before = trust.check(&manifest, TrustScope::Project);
        assert!(!before.ok);
        assert_eq!(before.reasons, vec!["项目引擎需要确认信任".to_string()]);

        trust
            .trust(&manifest, TrustScope::Project, "user")
            .expect("trust");
        let ok = trust.check(&manifest, TrustScope::Project);
        assert!(ok.ok);
        assert!(!ok.changed);
        assert!(ok.reasons.is_empty());

        // A new session starts unconfirmed again.
        let restarted = EngineTrust::new(directory.join("appdata"));
        assert!(!restarted.check(&manifest, TrustScope::Project).ok);

        // A changed manifest only warns in the current session.
        write_manifest(&directory, &format!("{MANIFEST}# changed\n"));
        let changed = load_manifest(&path).expect("manifest");
        let warned = trust.check(&changed, TrustScope::Project);
        assert!(warned.ok);
        assert!(warned.changed);
        assert!(warned
            .reasons
            .iter()
            .any(|reason| reason == "引擎文件在本次会话中发生变化"));
        let _ = std::fs::remove_dir_all(&directory);
    }

    #[test]
    fn revoke_removes_the_record() {
        let directory = temp_dir("revoke");
        let path = write_manifest(&directory, MANIFEST);
        let manifest = load_manifest(&path).expect("manifest");
        let trust = EngineTrust::new(directory.join("appdata"));
        trust
            .trust(&manifest, TrustScope::Installed, "user")
            .expect("trust");
        assert!(trust.revoke("demo", TrustScope::Installed).expect("revoke"));
        assert!(!trust
            .revoke("demo", TrustScope::Installed)
            .expect("revoke twice"));
        assert!(!trust.check(&manifest, TrustScope::Installed).ok);
        let _ = std::fs::remove_dir_all(&directory);
    }

    #[test]
    fn trust_state_serializes_for_the_frontend() {
        let state = TrustState {
            ok: false,
            scope: "installed",
            reasons: vec!["引擎未受信任".to_string()],
            changed: false,
            manifest_hash: Some("abc".to_string()),
            entry_hash: None,
            integrity_hash: None,
        };
        let value = state.as_value();
        assert_eq!(value["state"], "untrusted");
        assert_eq!(value["ok"], false);
        assert_eq!(value["reasons"][0], "引擎未受信任");
        assert_eq!(value["manifestHash"], "abc");
        assert_eq!(value["entryHash"], Value::Null);
    }

    #[test]
    fn trust_store_path_is_under_app_data() {
        assert_eq!(
            trust_store_path(Path::new("data")),
            Path::new("data").join("trust-v2.json")
        );
    }
}
