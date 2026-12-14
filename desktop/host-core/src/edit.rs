//! Edit backups and one-step undo.
//!
//! Every write snapshots the previous content into `<project>/.autotest/edits`
//! (kept out of Git). `edit.undo` restores the newest snapshot of one file —
//! "撤销一次保存" when the editor has no document history yet.
//!
//! The snapshot index lives inside the project and is **untrusted input**: a
//! poisoned `index.json` must not point the restore at an arbitrary file. Session
//! and backup names are matched against fixed patterns and both resolved paths
//! are re-checked for containment.
//!
//! The format is byte-compatible with the sidecar's `services/edit.py` — either
//! implementation can undo a save made by the other, which is what makes the
//! write switch reversible.

use std::path::{Path, PathBuf};
use std::sync::Mutex;

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

use super::error::HostError;
use super::paths::canonicalize_lenient;
use super::textio;
use super::time::now_stamp_micros;

pub const EDITS_DIR: &str = ".autotest/edits";
pub const DEFAULT_KEEP: usize = 20;
pub const DEFAULT_KEEP_SESSIONS: usize = 20;
const MAX_AGE_SECONDS: u64 = 7 * 24 * 3600;

/// One index row (`{"path", "backup", "ts", "size"}`).
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct BackupEntry {
    pub path: String,
    /// Session-relative POSIX path (`<session>/<digest>.<stamp>.bak`).
    pub backup: String,
    pub ts: String,
    pub size: u64,
}

/// Snapshot store for one open project.
#[derive(Debug)]
pub struct EditBackups {
    root: PathBuf,
    base: PathBuf,
    session: String,
    keep: usize,
    lock: Mutex<()>,
}

impl EditBackups {
    pub fn new(project_root: &Path) -> Self {
        Self {
            root: project_root.to_path_buf(),
            base: project_root.join(EDITS_DIR),
            session: now_stamp_micros(),
            keep: DEFAULT_KEEP,
            lock: Mutex::new(()),
        }
    }

    /// Copy `path` aside; `None` when there is nothing to copy or the copy fails.
    pub fn snapshot(&self, relative: &str, path: &Path) -> Option<BackupEntry> {
        if !path.is_file() {
            return None;
        }
        let raw = std::fs::read(path).ok()?;
        let stamp = now_stamp_micros();
        let digest = textio::sha1_hex(relative.as_bytes())[..16].to_string();
        let _guard = self
            .lock
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());

        let session_dir = self.base.join(&self.session);
        std::fs::create_dir_all(&session_dir).ok()?;
        let name = format!("{digest}.{stamp}.bak");
        let backup = session_dir.join(&name);
        if super::fs::atomic_write(&backup, &raw).is_err() {
            return None;
        }
        let entry = BackupEntry {
            path: relative.to_string(),
            backup: format!("{}/{name}", self.session),
            ts: stamp,
            size: raw.len() as u64,
        };
        append_index(&session_dir.join("index.json"), &entry);
        prune_session(&session_dir, self.keep);
        prune_sessions(&self.base, DEFAULT_KEEP_SESSIONS);
        Some(entry)
    }

    /// Restore the newest snapshot of `relative`; `None` when there is none.
    pub fn undo(&self, relative: &str) -> Option<Value> {
        let target = safe_target(&self.root, relative)?;
        let _guard = self
            .lock
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());

        for (session, entries) in sessions(&self.base) {
            for entry in entries.iter().rev() {
                if entry.path != relative {
                    continue;
                }
                let Some(backup) = safe_backup(&self.base, &entry.backup) else {
                    continue;
                };
                let Ok(raw) = std::fs::read(&backup) else {
                    continue;
                };
                if let Some(parent) = target.parent() {
                    let _ = std::fs::create_dir_all(parent);
                }
                if super::fs::atomic_write(&target, &raw).is_err() {
                    continue;
                }
                remove_entry(&self.base, &session, &entry.backup);
                return Some(json!({
                    "path": relative,
                    "restoredAt": entry.ts,
                    "size": raw.len(),
                    "version": textio::text_version(&textio::decode(&raw).text),
                }));
            }
        }
        None
    }
}

/// Build the `E_NOT_FOUND` failure used when a file has no snapshot left.
pub fn no_snapshot(relative: &str) -> HostError {
    let mut data = serde_json::Map::new();
    data.insert("code".into(), json!("E_NOT_FOUND"));
    data.insert("stage".into(), json!("undo"));
    data.insert(
        "message".into(),
        json!(format!("没有可撤销的保存：{relative}")),
    );
    data.insert("detail".into(), Value::Null);
    let mut error = HostError::new("E_NOT_FOUND", format!("没有可撤销的保存：{relative}"));
    error.data = Some(Value::Object(data));
    error
}

fn safe_target(root: &Path, relative: &str) -> Option<PathBuf> {
    let value = relative.replace('\\', "/");
    let value = value.trim();
    if value.is_empty()
        || value.starts_with('/')
        || (value.as_bytes().len() >= 2 && value.as_bytes()[1] == b':')
        || value.contains('\0')
        || value.split('/').any(|part| part == "..")
    {
        return None;
    }
    let base = canonicalize_lenient(root).ok()?;
    let target = canonicalize_lenient(&base.join(value)).ok()?;
    target.starts_with(&base).then_some(target)
}

fn safe_backup(base: &Path, raw: &str) -> Option<PathBuf> {
    let value = raw.replace('\\', "/");
    let value = value.trim();
    if value.is_empty() || value.starts_with('/') || value.split('/').any(|part| part == "..") {
        return None;
    }
    let name = value.rsplit('/').next().unwrap_or("");
    if !valid_backup_name(name) {
        return None;
    }
    let root = canonicalize_lenient(base).ok()?;
    let candidate = canonicalize_lenient(&root.join(value)).ok()?;
    candidate.starts_with(&root).then_some(candidate)
}

fn valid_backup_name(name: &str) -> bool {
    let mut parts = name.split('.');
    let Some(digest) = parts.next() else {
        return false;
    };
    let Some(stamp) = parts.next() else {
        return false;
    };
    let suffix = parts.next();
    if suffix != Some("bak") || parts.next().is_some() {
        return false;
    }
    digest.len() == 16
        && digest
            .chars()
            .all(|character| character.is_ascii_hexdigit())
        && valid_stamp(stamp)
}

fn valid_stamp(stamp: &str) -> bool {
    let bytes = stamp.as_bytes();
    if bytes.len() != "20261214-010203-123456".len() {
        return false;
    }
    if bytes[8] != b'-' || bytes[15] != b'-' {
        return false;
    }
    stamp
        .bytes()
        .enumerate()
        .all(|(index, byte)| index == 8 || index == 15 || byte.is_ascii_digit())
}

fn valid_session(name: &str) -> bool {
    valid_stamp(name)
}

fn session_dirs(base: &Path) -> Vec<(String, PathBuf)> {
    let Ok(reader) = std::fs::read_dir(base) else {
        return Vec::new();
    };
    let mut sessions: Vec<(String, PathBuf)> = reader
        .filter_map(|item| item.ok())
        .filter_map(|item| {
            let path = item.path();
            let name = item.file_name().to_string_lossy().to_string();
            (path.is_dir() && valid_session(&name)).then_some((name, path))
        })
        .collect();
    sessions.sort_by(|left, right| right.0.cmp(&left.0));
    sessions
}

fn sessions(base: &Path) -> Vec<(String, Vec<BackupEntry>)> {
    session_dirs(base)
        .into_iter()
        .filter_map(|(name, path)| {
            let entries = read_index(&path.join("index.json"));
            (!entries.is_empty()).then_some((name, entries))
        })
        .collect()
}

fn read_index(path: &Path) -> Vec<BackupEntry> {
    let Ok(text) = std::fs::read_to_string(path) else {
        return Vec::new();
    };
    let mut entries: Vec<BackupEntry> = serde_json::from_str(&text).unwrap_or_default();
    entries.retain(|entry| !entry.backup.is_empty() && !entry.path.is_empty());
    entries
}

fn write_index(path: &Path, entries: &[BackupEntry]) {
    let Ok(text) = serde_json::to_string(entries) else {
        return;
    };
    let _ = super::fs::atomic_write(path, text.as_bytes());
}

fn append_index(path: &Path, entry: &BackupEntry) {
    let mut entries = read_index(path);
    entries.push(entry.clone());
    write_index(path, &entries);
}

fn remove_entry(base: &Path, session: &str, backup: &str) {
    let index = base.join(session).join("index.json");
    let entries: Vec<BackupEntry> = read_index(&index)
        .into_iter()
        .filter(|entry| entry.backup != backup)
        .collect();
    if let Some(candidate) = safe_backup(base, backup) {
        let _ = std::fs::remove_file(candidate);
    }
    write_index(&index, &entries);
}

fn prune_session(session_dir: &Path, keep: usize) {
    let index = session_dir.join("index.json");
    let entries = read_index(&index);
    if entries.len() <= keep {
        return;
    }
    let dropped = entries.len() - keep;
    for entry in &entries[..dropped] {
        if let Some(backup) =
            safe_backup(session_dir.parent().unwrap_or(session_dir), &entry.backup)
        {
            let _ = std::fs::remove_file(backup);
        }
    }
    write_index(&index, &entries[dropped..]);
}

fn prune_sessions(base: &Path, keep: usize) {
    let dirs = session_dirs(base);
    let now = std::time::SystemTime::now();
    for (index, (_name, path)) in dirs.iter().enumerate() {
        if index == 0 {
            continue;
        }
        let too_many = index >= keep;
        let too_old = path
            .metadata()
            .and_then(|metadata| metadata.modified())
            .ok()
            .and_then(|modified| now.duration_since(modified).ok())
            .map(|age| age.as_secs() > MAX_AGE_SECONDS)
            .unwrap_or(false);
        if too_many || too_old {
            remove_tree(path);
        }
    }
}

fn remove_tree(directory: &Path) {
    let Ok(reader) = std::fs::read_dir(directory) else {
        return;
    };
    for item in reader.filter_map(|item| item.ok()) {
        let path = item.path();
        if path.is_dir() {
            remove_tree(&path);
        } else {
            let _ = std::fs::remove_file(path);
        }
    }
    let _ = std::fs::remove_dir(directory);
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir(label: &str) -> PathBuf {
        static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let path = std::env::temp_dir().join(format!(
            "autotest-host-edit-{label}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, std::sync::atomic::Ordering::SeqCst)
        ));
        std::fs::create_dir_all(path.join("tests")).expect("temp dir");
        path
    }

    #[test]
    fn snapshot_then_undo_restores_the_previous_bytes() {
        let root = temp_dir("undo");
        let file = root.join("tests").join("a.py");
        std::fs::write(&file, "v0\n").expect("baseline");

        let backups = EditBackups::new(&root);
        let entry = backups
            .snapshot("tests/a.py", &file)
            .expect("snapshot exists");
        assert_eq!(entry.path, "tests/a.py");
        assert!(entry.backup.ends_with(".bak"));
        assert!(root
            .join(EDITS_DIR)
            .join(&backups.session)
            .join("index.json")
            .is_file());

        std::fs::write(&file, "v1\n").expect("write");
        let restored = backups.undo("tests/a.py").expect("undo");
        assert_eq!(restored["path"], "tests/a.py");
        assert_eq!(restored["size"], 3);
        assert_eq!(restored["version"], textio::text_version("v0\n"));
        assert_eq!(std::fs::read(&file).expect("read"), b"v0\n");

        // The entry is consumed.
        assert!(backups.undo("tests/a.py").is_none());
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn a_missing_file_has_nothing_to_snapshot() {
        let root = temp_dir("missing");
        let backups = EditBackups::new(&root);
        assert!(backups
            .snapshot("tests/none.py", &root.join("tests/none.py"))
            .is_none());
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn undo_rejects_paths_outside_the_project() {
        let root = temp_dir("escape");
        let backups = EditBackups::new(&root);
        assert!(backups.undo("../outside.py").is_none());
        assert!(backups.undo("C:/Windows/x").is_none());
        assert!(backups.undo("").is_none());
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn a_poisoned_index_cannot_restore_an_arbitrary_file() {
        let root = temp_dir("poison");
        let session = root.join(EDITS_DIR).join(now_stamp_micros());
        std::fs::create_dir_all(&session).expect("session");
        let outside = root.join("secret.txt");
        std::fs::write(&outside, "secret\n").expect("secret");
        std::fs::write(
            session.join("index.json"),
            serde_json::to_string(&vec![BackupEntry {
                path: "tests/a.py".to_string(),
                backup: "../../secret.txt".to_string(),
                ts: now_stamp_micros(),
                size: 7,
            }])
            .expect("json"),
        )
        .expect("index");

        let backups = EditBackups::new(&root);
        assert!(
            backups.undo("tests/a.py").is_none(),
            "poisoned backup path must be ignored"
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn backup_names_match_the_index_pattern() {
        assert!(valid_backup_name(
            "0123456789abcdef.20261214-010203-123456.bak"
        ));
        assert!(!valid_backup_name("../secret.bak"));
        assert!(!valid_backup_name("0123456789abcdef.bak"));
        assert!(!valid_backup_name("xyz.20261214-010203-123456.bak"));
        assert!(valid_session("20261214-010203-123456"));
        assert!(!valid_session("2026-12-14"));
    }
}
