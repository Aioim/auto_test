//! Unsaved-editor drafts: one JSON file per (project, path) under app data.

use std::path::{Path, PathBuf};

use serde_json::{json, Value};

use super::error::HostError;

const MAX_TEXT_BYTES: usize = 2 * 1024 * 1024;
const MAX_DRAFTS: usize = 50;

pub struct DraftStore {
    root: PathBuf,
}

impl DraftStore {
    pub fn new(app_data: &Path) -> Self {
        Self {
            root: app_data.join("drafts"),
        }
    }

    fn directory(&self, project_id: &str) -> PathBuf {
        let safe: String = project_id
            .chars()
            .filter(|character| character.is_alphanumeric() || "._-".contains(*character))
            .collect();
        let safe = if safe.is_empty() { "project" } else { &safe };
        self.root.join(safe)
    }

    fn record_path(&self, project_id: &str, path: &str) -> PathBuf {
        let digest = sha1_hex(path.as_bytes());
        self.directory(project_id)
            .join(format!("{}.json", &digest[..16]))
    }

    pub fn save(
        &self,
        project_id: &str,
        path: &str,
        text: &str,
        version: Option<&str>,
    ) -> Result<Value, HostError> {
        if text.len() > MAX_TEXT_BYTES {
            return Err(HostError::new(
                "E_TOO_LARGE",
                format!("草稿超过 {MAX_TEXT_BYTES} 字节"),
            ));
        }
        let path = path.replace('\\', "/");
        let record = json!({
            "projectId": project_id,
            "path": path,
            "text": text,
            "version": version,
            "size": text.len(),
            "updatedAt": super::time::now_iso8601(),
        });
        let target = self.record_path(project_id, &path);
        if let Some(parent) = target.parent() {
            std::fs::create_dir_all(parent).map_err(|error| {
                HostError::new("E_EDIT_FAILED", format!("创建草稿目录失败：{error}"))
            })?;
        }
        super::fs::atomic_write(&target, record.to_string().as_bytes())
            .map_err(|error| HostError::new("E_EDIT_FAILED", format!("写入草稿失败：{error}")))?;
        self.prune(project_id);
        Ok(without_text(&record))
    }

    pub fn get(&self, project_id: &str, path: &str) -> Option<Value> {
        let path = path.replace('\\', "/");
        let text = std::fs::read_to_string(self.record_path(project_id, &path)).ok()?;
        serde_json::from_str(&text).ok()
    }

    pub fn list(&self, project_id: &str) -> Vec<Value> {
        let directory = self.directory(project_id);
        let Ok(reader) = std::fs::read_dir(&directory) else {
            return Vec::new();
        };
        let mut items: Vec<Value> = reader
            .filter_map(Result::ok)
            .filter(|entry| {
                entry
                    .path()
                    .extension()
                    .map(|extension| extension == "json")
                    .unwrap_or(false)
            })
            .filter_map(|entry| std::fs::read_to_string(entry.path()).ok())
            .filter_map(|text| serde_json::from_str::<Value>(&text).ok())
            .filter(Value::is_object)
            .map(|record| without_text(&record))
            .collect();
        items.sort_by(|left, right| {
            right
                .get("updatedAt")
                .and_then(Value::as_str)
                .unwrap_or("")
                .cmp(left.get("updatedAt").and_then(Value::as_str).unwrap_or(""))
        });
        items
    }

    pub fn clear(&self, project_id: &str, path: &str) -> bool {
        let path = path.replace('\\', "/");
        let target = self.record_path(project_id, &path);
        let existed = target.is_file();
        let _ = std::fs::remove_file(&target);
        existed
    }

    fn prune(&self, project_id: &str) {
        let directory = self.directory(project_id);
        let Ok(reader) = std::fs::read_dir(&directory) else {
            return;
        };
        let mut files: Vec<(std::time::SystemTime, PathBuf)> = reader
            .filter_map(Result::ok)
            .filter_map(|entry| {
                let path = entry.path();
                if path
                    .extension()
                    .map(|extension| extension == "json")
                    .unwrap_or(false)
                {
                    let modified = entry.metadata().ok()?.modified().ok()?;
                    Some((modified, path))
                } else {
                    None
                }
            })
            .collect();
        files.sort_by(|left, right| right.0.cmp(&left.0));
        for (_, stale) in files.into_iter().skip(MAX_DRAFTS) {
            let _ = std::fs::remove_file(stale);
        }
    }
}

fn without_text(record: &Value) -> Value {
    let mut object = record.as_object().cloned().unwrap_or_default();
    object.remove("text");
    Value::Object(object)
}

/// Minimal SHA-1 (only used for stable draft file names).
fn sha1_hex(bytes: &[u8]) -> String {
    let mut h0: u32 = 0x6745_2301;
    let mut h1: u32 = 0xEFCD_AB89;
    let mut h2: u32 = 0x98BA_DCFE;
    let mut h3: u32 = 0x1032_5476;
    let mut h4: u32 = 0xC3D2_E1F0;
    let bit_len = (bytes.len() as u64) * 8;
    let mut message = bytes.to_vec();
    message.push(0x80);
    while message.len() % 64 != 56 {
        message.push(0);
    }
    message.extend_from_slice(&bit_len.to_be_bytes());
    for chunk in message.chunks(64) {
        let mut words = [0u32; 80];
        for (index, word) in chunk.chunks(4).enumerate() {
            words[index] = u32::from_be_bytes([word[0], word[1], word[2], word[3]]);
        }
        for index in 16..80 {
            words[index] =
                (words[index - 3] ^ words[index - 8] ^ words[index - 14] ^ words[index - 16])
                    .rotate_left(1);
        }
        let (mut a, mut b, mut c, mut d, mut e) = (h0, h1, h2, h3, h4);
        for (index, word) in words.iter().enumerate() {
            let (function, constant) = match index {
                0..=19 => ((b & c) | ((!b) & d), 0x5A82_7999),
                20..=39 => (b ^ c ^ d, 0x6ED9_EBA1),
                40..=59 => ((b & c) | (b & d) | (c & d), 0x8F1B_BCDC),
                _ => (b ^ c ^ d, 0xCA62_C1D6),
            };
            let temp = a
                .rotate_left(5)
                .wrapping_add(function)
                .wrapping_add(e)
                .wrapping_add(constant)
                .wrapping_add(*word);
            e = d;
            d = c;
            c = b.rotate_left(30);
            b = a;
            a = temp;
        }
        h0 = h0.wrapping_add(a);
        h1 = h1.wrapping_add(b);
        h2 = h2.wrapping_add(c);
        h3 = h3.wrapping_add(d);
        h4 = h4.wrapping_add(e);
    }
    format!("{h0:08x}{h1:08x}{h2:08x}{h3:08x}{h4:08x}")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir(label: &str) -> PathBuf {
        static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let path = std::env::temp_dir().join(format!(
            "autotest-drafts-{label}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, std::sync::atomic::Ordering::SeqCst)
        ));
        std::fs::create_dir_all(&path).expect("temp dir");
        path
    }

    #[test]
    fn saves_gets_lists_and_clears() {
        let base = temp_dir("roundtrip");
        let store = DraftStore::new(&base);
        let saved = store
            .save("project", "tests\\a.py", "hello", Some("v1"))
            .expect("save");
        assert_eq!(saved["path"], "tests/a.py");
        assert!(saved.get("text").is_none());
        let record = store.get("project", "tests/a.py").expect("get");
        assert_eq!(record["text"], "hello");
        assert_eq!(store.list("project").len(), 1);
        assert!(store.clear("project", "tests/a.py"));
        assert!(store.get("project", "tests/a.py").is_none());
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn rejects_oversized_drafts() {
        let base = temp_dir("large");
        let store = DraftStore::new(&base);
        let error = store
            .save("project", "a.py", &"x".repeat(MAX_TEXT_BYTES + 1), None)
            .expect_err("too large");
        assert_eq!(error.code, "E_TOO_LARGE");
        let _ = std::fs::remove_dir_all(&base);
    }
}
