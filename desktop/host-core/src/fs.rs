//! File service: normalized reads, stats, directory listings and atomic writes.
//!
//! This is the host's equivalent of VS Code's `IFileService`: every path is
//! validated against a named root, text reads are decoded consistently, and
//! failures become stable `E_*` tokens instead of raw `OSError` messages.
//!
//! Writes are opt-in and carry an optimistic content version; line endings and
//! a UTF-8 BOM are restored from the file being replaced (see [`crate::textio`]),
//! and the replacement itself is an atomic temp-file + fsync + rename, so a
//! crash mid-save can never leave a half-written test file.
//!
//! Mirrors the sidecar's `services/files.py`, including the 2 MB text limit and
//! the write-evidence fields the editor turns into "remove read-only / close the
//! program holding it" buttons.

use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Duration;

use serde_json::{json, Map, Value};

use super::error::HostError;
use super::paths::{PathPolicy, ResolvedPath};
use super::textio;

/// Maximum size of a file the host will read or write as text.
pub const MAX_READ_BYTES: usize = 2 * 1024 * 1024;
/// Maximum size of one write.
pub const MAX_WRITE_BYTES: usize = 2 * 1024 * 1024;
/// Maximum number of entries `list` returns.
pub const MAX_LIST_LIMIT: usize = 5000;
/// Bytes inspected for a NUL when deciding whether a file is binary.
pub const BINARY_SNIFF_BYTES: usize = 8192;

/// Write retry delays for a transient "access denied" (sync clients, antivirus,
/// an editor that just closed the file). Bounded: a real denial fails fast.
const WRITE_RETRY_DELAYS_MS: [u64; 2] = [50, 150];

/// A file operation failure with a frontend-facing code.
#[derive(Debug, Clone)]
pub struct FileError {
    pub code: &'static str,
    pub message: String,
    pub stage: &'static str,
    pub detail: Option<String>,
    pub evidence: Option<Value>,
}

impl FileError {
    fn new(
        code: &'static str,
        message: impl Into<String>,
        stage: &'static str,
        detail: Option<String>,
        evidence: Option<Value>,
    ) -> Self {
        Self {
            code,
            message: message.into(),
            stage,
            detail,
            evidence,
        }
    }

    pub fn to_host_error(&self) -> HostError {
        let mut data = Map::new();
        data.insert("code".into(), Value::String(self.code.into()));
        data.insert("stage".into(), Value::String(self.stage.into()));
        data.insert("message".into(), Value::String(self.message.clone()));
        if let Some(detail) = &self.detail {
            data.insert("detail".into(), Value::String(detail.clone()));
        }
        if let Some(evidence) = &self.evidence {
            data.insert("evidence".into(), evidence.clone());
        }
        let mut error = HostError::new(self.code, self.message.clone());
        error.data = Some(Value::Object(data));
        error
    }
}

/// `fs.stat`: existence, kind, size, mtime and the text version.
///
/// A missing path is `exists:false`, not an error.
pub fn stat(policy: &PathPolicy, root_id: Option<&str>, path: &str) -> Result<Value, HostError> {
    let resolved = policy
        .resolve(root_id, path)
        .map_err(|error| error.to_host_error())?;

    let mut payload = json!({
        "path": resolved.relative,
        "exists": false,
        "kind": Value::Null,
        "size": 0,
        "mtimeMs": Value::Null,
        "version": Value::Null,
    });

    match std::fs::metadata(&resolved.path) {
        Ok(metadata) => {
            let kind = file_kind(&metadata);
            payload["exists"] = json!(true);
            payload["kind"] = json!(kind);
            payload["size"] = json!(metadata.len());
            payload["mtimeMs"] = json!(mtime_ms(&metadata));
            if kind == "file" && metadata.len() <= MAX_READ_BYTES as u64 {
                if let Ok(raw) = std::fs::read(&resolved.path) {
                    payload["version"] = json!(textio::text_version(&textio::decode(&raw).text));
                }
            }
        }
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
        Err(error) => return Err(read_failure(&resolved.path, &error).to_host_error()),
    }

    Ok(with_root_info(payload, policy, &resolved))
}

/// `fs.readText`: UTF-8, BOM stripped, text always LF.
pub fn read_text(
    policy: &PathPolicy,
    root_id: Option<&str>,
    path: &str,
) -> Result<Value, HostError> {
    let resolved = policy
        .resolve(root_id, path)
        .map_err(|error| error.to_host_error())?;

    let metadata = std::fs::metadata(&resolved.path).map_err(|error| {
        if error.kind() == std::io::ErrorKind::NotFound {
            FileError::new(
                "E_NOT_FOUND",
                format!("文件不存在：{}", resolved.relative),
                "read",
                None,
                None,
            )
        } else {
            read_failure(&resolved.path, &error)
        }
        .to_host_error()
    })?;
    if !metadata.is_file() {
        return Err(FileError::new(
            "E_NOT_DIR",
            format!("不是普通文件：{}", resolved.relative),
            "read",
            None,
            None,
        )
        .to_host_error());
    }
    if metadata.len() > MAX_READ_BYTES as u64 {
        return Err(FileError::new(
            "E_TOO_LARGE",
            format!(
                "文件超过读取上限（{MAX_READ_BYTES} 字节）：{}",
                resolved.relative
            ),
            "read",
            Some(metadata.len().to_string()),
            None,
        )
        .to_host_error());
    }

    let raw = std::fs::read(&resolved.path)
        .map_err(|error| read_failure(&resolved.path, &error).to_host_error())?;
    if is_binary(&raw) {
        return Err(FileError::new(
            "E_BINARY",
            format!("二进制文件无法按文本读取：{}", resolved.relative),
            "read",
            None,
            None,
        )
        .to_host_error());
    }

    let decoded = textio::decode(&raw);
    let payload = json!({
        "path": resolved.relative,
        "version": textio::text_version(&decoded.text),
        "size": raw.len(),
        "mtimeMs": mtime_ms(&metadata),
        "eol": decoded.eol.as_str(),
        "text": decoded.text,
    });
    Ok(with_root_info(payload, policy, &resolved))
}

/// `fs.list`: directory entries, optionally recursive and glob-filtered.
pub fn list(
    policy: &PathPolicy,
    root_id: Option<&str>,
    path: &str,
    recursive: bool,
    globs: &[String],
    limit: usize,
) -> Result<Value, HostError> {
    let resolved = policy
        .resolve(root_id, path)
        .map_err(|error| error.to_host_error())?;

    let metadata = std::fs::metadata(&resolved.path).map_err(|error| {
        if error.kind() == std::io::ErrorKind::NotFound {
            FileError::new(
                "E_NOT_FOUND",
                format!("目录不存在：{}", resolved.relative),
                "list",
                None,
                None,
            )
        } else {
            read_failure(&resolved.path, &error)
        }
        .to_host_error()
    })?;
    if !metadata.is_dir() {
        return Err(FileError::new(
            "E_NOT_DIR",
            format!("不是目录：{}", resolved.relative),
            "list",
            None,
            None,
        )
        .to_host_error());
    }

    let capped = limit.clamp(1, MAX_LIST_LIMIT);
    let (entries, truncated) = collect_entries(&resolved.path, recursive, globs, capped)
        .map_err(|error| read_failure(&resolved.path, &error).to_host_error())?;

    let payload = json!({
        "path": resolved.relative,
        "entries": entries,
        "truncated": truncated,
    });
    Ok(with_root_info(payload, policy, &resolved))
}

/// `fs.writeText`: CAS + atomic write + EOL/BOM restoration.
#[allow(clippy::too_many_arguments)]
pub fn write_text(
    policy: &PathPolicy,
    root_id: Option<&str>,
    path: &str,
    text: &str,
    expected_version: Option<&str>,
    clear_read_only: bool,
) -> Result<Value, HostError> {
    let resolved = policy
        .resolve_write(root_id, path)
        .map_err(|error| error.to_host_error())?;

    if std::fs::metadata(&resolved.path)
        .map(|metadata| metadata.is_dir())
        .unwrap_or(false)
    {
        return Err(FileError::new(
            "E_NOT_DIR",
            format!("不是普通文件：{}", resolved.relative),
            "write",
            None,
            None,
        )
        .to_host_error());
    }

    let previous = match std::fs::read(&resolved.path) {
        Ok(raw) => {
            if is_binary(&raw) {
                return Err(FileError::new(
                    "E_BINARY",
                    format!("二进制文件无法按文本写入：{}", resolved.relative),
                    "write",
                    None,
                    None,
                )
                .to_host_error());
            }
            if raw.len() > MAX_READ_BYTES {
                return Err(FileError::new(
                    "E_TOO_LARGE",
                    format!(
                        "文件超过读取上限（{MAX_READ_BYTES} 字节）：{}",
                        resolved.relative
                    ),
                    "write",
                    Some(raw.len().to_string()),
                    None,
                )
                .to_host_error());
            }
            Some(textio::decode(&raw))
        }
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => None,
        Err(error) => {
            return Err(read_failure(&resolved.path, &error).to_host_error());
        }
    };

    let current_version = previous
        .as_ref()
        .map(|previous| textio::text_version(&previous.text));
    if let Some(expected) = expected_version {
        if Some(expected) != current_version.as_deref() {
            return Err(FileError::new(
                "E_CONFLICT",
                format!("文件已被其他窗口修改：{}", resolved.relative),
                "conflict",
                current_version,
                None,
            )
            .to_host_error());
        }
    }

    let normalized = textio::normalize_newlines(text);
    let body = textio::restore_endings(&normalized, previous.as_ref());
    let use_bom = previous
        .as_ref()
        .map(|previous| previous.bom)
        .unwrap_or(false);
    let mut raw = Vec::with_capacity(body.len() + 3);
    if use_bom {
        raw.extend_from_slice(textio::UTF8_BOM);
    }
    raw.extend_from_slice(body.as_bytes());
    if raw.len() > MAX_WRITE_BYTES {
        return Err(FileError::new(
            "E_TOO_LARGE",
            format!(
                "内容超过写入上限（{MAX_WRITE_BYTES} 字节）：{}",
                resolved.relative
            ),
            "write",
            Some(raw.len().to_string()),
            None,
        )
        .to_host_error());
    }

    if let Some(parent) = resolved.path.parent() {
        std::fs::create_dir_all(parent)
            .map_err(|error| write_failure(&resolved.path, &error).to_host_error())?;
    }
    atomic_write_with_retry(&resolved.path, &raw, clear_read_only)
        .map_err(|error| write_failure(&resolved.path, &error).to_host_error())?;

    let written_at = std::fs::metadata(&resolved.path)
        .map(|metadata| mtime_ms(&metadata))
        .unwrap_or(0);
    let payload = json!({
        "path": resolved.relative,
        "version": textio::text_version(&normalized),
        "size": raw.len(),
        "eol": textio::eol_of(&body).as_str(),
        "writtenAt": written_at,
    });
    Ok(with_root_info(payload, policy, &resolved))
}

/// `absolutePath` / `rootId` / `projectPath` / `writable` shared by every
/// response; the frontend uses them for "open externally" and for deciding
/// whether to show the editor or a read-only preview.
fn with_root_info(payload: Value, policy: &PathPolicy, resolved: &ResolvedPath) -> Value {
    let mut object = payload.as_object().cloned().unwrap_or_default();
    object.insert("rootId".into(), json!(resolved.root_id));
    object.insert("rootKind".into(), json!(resolved.kind));
    object.insert(
        "absolutePath".into(),
        json!(resolved.path.to_string_lossy()),
    );
    object.insert(
        "projectPath".into(),
        json!(policy.project_relative(&resolved.root_id, &resolved.relative)),
    );
    object.insert("writable".into(), json!(policy.writable(&resolved.root_id)));
    Value::Object(object)
}

fn file_kind(metadata: &std::fs::Metadata) -> &'static str {
    if metadata.is_file() {
        "file"
    } else if metadata.is_dir() {
        "dir"
    } else {
        "other"
    }
}

fn mtime_ms(metadata: &std::fs::Metadata) -> u64 {
    metadata
        .modified()
        .ok()
        .and_then(|time| time.duration_since(std::time::UNIX_EPOCH).ok())
        .map(|duration| duration.as_millis() as u64)
        .unwrap_or(0)
}

fn is_binary(raw: &[u8]) -> bool {
    raw.iter().take(BINARY_SNIFF_BYTES).any(|byte| *byte == 0)
}

fn read_failure(path: &Path, error: &std::io::Error) -> FileError {
    FileError::new(
        "E_IO",
        format!("读取失败：{}（{}）", path.display(), os_reason(error)),
        "io",
        Some(error.to_string()),
        None,
    )
}

fn write_failure(target: &Path, error: &std::io::Error) -> FileError {
    let code = error.raw_os_error();
    if !is_access_denied_code(code) {
        return FileError::new(
            "E_IO",
            format!("写入失败：{}（{}）", target.display(), os_reason(error)),
            "io",
            Some(error.to_string()),
            None,
        );
    }

    let read_only = std::fs::metadata(target)
        .map(|metadata| metadata.permissions().readonly())
        .unwrap_or(false);
    let mut evidence = json!({ "readOnly": read_only });
    if read_only {
        return FileError::new(
            "E_IO",
            "写入失败：文件是只读的，取消只读属性后再保存".to_string(),
            "io",
            Some(error.to_string()),
            Some(evidence),
        );
    }

    let parent_writable = target.parent().map(probe_directory).unwrap_or(false);
    evidence["parentWritable"] = json!(parent_writable);
    if !parent_writable {
        return FileError::new(
            "E_IO",
            "写入失败：目录没有写权限".to_string(),
            "io",
            Some(error.to_string()),
            Some(evidence),
        );
    }
    evidence["occupied"] = json!(true);
    FileError::new(
        "E_IO",
        "写入失败：文件正被其他程序占用（记事本、Excel、同步盘或杀毒扫描），关闭后重试".to_string(),
        "io",
        Some(error.to_string()),
        Some(evidence),
    )
}

fn is_access_denied_code(code: Option<i32>) -> bool {
    // ERROR_ACCESS_DENIED (5) on Windows, EACCES (13) on Unix.
    matches!(code, Some(5) | Some(13))
}

fn os_reason(error: &std::io::Error) -> String {
    match error.raw_os_error() {
        Some(3) => "路径不存在".to_string(),
        Some(5) | Some(13) => "没有写权限".to_string(),
        Some(28) | Some(112) => "磁盘空间不足".to_string(),
        Some(32) => "文件被其他程序占用".to_string(),
        _ => error.to_string(),
    }
}

/// Can this directory accept a temporary file? Only called on the failure path.
fn probe_directory(directory: &Path) -> bool {
    let probe = directory.join(format!(".write-probe-{}.tmp", unique_token()));
    match std::fs::File::create(&probe) {
        Ok(_) => {
            let _ = std::fs::remove_file(&probe);
            true
        }
        Err(_) => false,
    }
}

fn atomic_write_with_retry(
    target: &Path,
    data: &[u8],
    clear_read_only: bool,
) -> std::io::Result<()> {
    let mut last = None;
    for attempt in 0..=WRITE_RETRY_DELAYS_MS.len() {
        match atomic_write(target, data) {
            Ok(()) => return Ok(()),
            Err(error) => {
                if !is_access_denied_code(error.raw_os_error()) {
                    return Err(error);
                }
                last = Some(error);
                if let Some(delay) = WRITE_RETRY_DELAYS_MS.get(attempt) {
                    std::thread::sleep(Duration::from_millis(*delay));
                }
            }
        }
    }

    let error = last.unwrap_or_else(|| std::io::Error::new(std::io::ErrorKind::Other, "写入失败"));
    if clear_read_only && is_read_only(target) {
        let mut permissions = std::fs::metadata(target)?.permissions();
        permissions.set_readonly(false);
        std::fs::set_permissions(target, permissions)?;
        return atomic_write(target, data);
    }
    Err(error)
}

fn is_read_only(path: &Path) -> bool {
    std::fs::metadata(path)
        .map(|metadata| metadata.permissions().readonly())
        .unwrap_or(false)
}

/// Write to a unique temporary file next to the target, fsync, then rename.
///
/// A killed save leaves either the old file or the new one, never a truncated
/// test case.
pub(crate) fn atomic_write(target: &Path, data: &[u8]) -> std::io::Result<()> {
    let parent = target
        .parent()
        .ok_or_else(|| std::io::Error::new(std::io::ErrorKind::InvalidInput, "目标没有父目录"))?;
    let name = target
        .file_name()
        .map(|name| name.to_string_lossy().to_string())
        .unwrap_or_else(|| "file".to_string());
    let temp = parent.join(format!(".{}.{}.tmp", name, unique_token()));

    let result = (|| {
        let mut file = std::fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&temp)?;
        file.write_all(data)?;
        file.flush()?;
        file.sync_all()?;
        drop(file);
        std::fs::rename(&temp, target)
    })();

    if result.is_err() {
        let _ = std::fs::remove_file(&temp);
    }
    result
}

fn unique_token() -> String {
    static COUNTER: AtomicU64 = AtomicU64::new(0);
    let counter = COUNTER.fetch_add(1, Ordering::SeqCst);
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|duration| duration.as_nanos())
        .unwrap_or(0);
    format!("{}-{counter}-{nanos}", std::process::id())
}

fn collect_entries(
    target: &Path,
    recursive: bool,
    globs: &[String],
    cap: usize,
) -> std::io::Result<(Vec<Value>, bool)> {
    let mut entries: Vec<Value> = Vec::new();
    let mut truncated = false;
    let mut stack: Vec<(PathBuf, String)> = vec![(target.to_path_buf(), String::new())];

    while let Some((directory, prefix)) = stack.pop() {
        let reader = match std::fs::read_dir(&directory) {
            Ok(reader) => reader,
            Err(_) => continue,
        };
        for item in reader {
            let Ok(item) = item else { continue };
            let child = item.path();
            // `metadata` follows symlinks, matching Python's `child.stat()`.
            let Ok(metadata) = std::fs::metadata(&child) else {
                continue;
            };
            let name = item.file_name().to_string_lossy().to_string();
            let relative = if prefix.is_empty() {
                name
            } else {
                format!("{prefix}/{name}")
            };
            let matched =
                globs.is_empty() || globs.iter().any(|pattern| glob_matches(pattern, &relative));
            if matched {
                entries.push(json!({
                    "path": relative,
                    "kind": file_kind(&metadata),
                    "size": metadata.len(),
                    "mtimeMs": mtime_ms(&metadata),
                }));
                if entries.len() >= cap {
                    truncated = true;
                    break;
                }
            }
            if recursive && metadata.is_dir() {
                let is_symlink = std::fs::symlink_metadata(&child)
                    .map(|info| info.file_type().is_symlink())
                    .unwrap_or(false);
                if !is_symlink {
                    stack.push((child, relative));
                }
            }
        }
        if truncated {
            break;
        }
    }

    entries.sort_by(|left, right| {
        let left = left["path"].as_str().unwrap_or("");
        let right = right["path"].as_str().unwrap_or("");
        left.cmp(right)
    });
    Ok((entries, truncated))
}

/// `fnmatch`-compatible glob: `*` spans separators, `?` is one character,
/// `[seq]` / `[!seq]` are classes. Windows matching is case-insensitive, like
/// Python's `fnmatch.fnmatch` (`os.path.normcase`).
pub(crate) fn glob_matches(pattern: &str, text: &str) -> bool {
    #[cfg(windows)]
    {
        glob_match_chars(
            &pattern.to_lowercase().chars().collect::<Vec<_>>(),
            &text.to_lowercase().chars().collect::<Vec<_>>(),
        )
    }
    #[cfg(not(windows))]
    {
        glob_match_chars(
            &pattern.chars().collect::<Vec<_>>(),
            &text.chars().collect::<Vec<_>>(),
        )
    }
}

pub(crate) fn glob_match_chars(pattern: &[char], text: &[char]) -> bool {
    let mut pattern_index = 0;
    let mut text_index = 0;
    let mut star: Option<usize> = None;
    let mut star_text_index = 0;

    while text_index < text.len() {
        if pattern_index < pattern.len() {
            match pattern[pattern_index] {
                '*' => {
                    star = Some(pattern_index);
                    star_text_index = text_index;
                    pattern_index += 1;
                    continue;
                }
                '?' => {
                    pattern_index += 1;
                    text_index += 1;
                    continue;
                }
                '[' => {
                    if let Some((matched, next)) =
                        match_class(pattern, pattern_index, text[text_index])
                    {
                        if matched {
                            pattern_index = next;
                            text_index += 1;
                            continue;
                        }
                    }
                }
                character if character == text[text_index] => {
                    pattern_index += 1;
                    text_index += 1;
                    continue;
                }
                _ => {}
            }
        }
        if let Some(star_index) = star {
            star_text_index += 1;
            text_index = star_text_index;
            pattern_index = star_index + 1;
            continue;
        }
        return false;
    }

    while pattern_index < pattern.len() && pattern[pattern_index] == '*' {
        pattern_index += 1;
    }
    pattern_index == pattern.len()
}

/// Parse `[...]` starting at `start`; returns `(matched, index after ']')`.
fn match_class(pattern: &[char], start: usize, character: char) -> Option<(bool, usize)> {
    let mut index = start + 1;
    let negated = pattern.get(index) == Some(&'!');
    if negated {
        index += 1;
    }
    let class_start = index;
    let mut matched = false;
    let mut first = true;
    while index < pattern.len() {
        if pattern[index] == ']' && !first {
            return Some((matched != negated, index + 1));
        }
        first = false;
        let low = pattern[index];
        if index + 2 < pattern.len() && pattern[index + 1] == '-' && pattern[index + 2] != ']' {
            let high = pattern[index + 2];
            if low <= character && character <= high {
                matched = true;
            }
            index += 3;
        } else {
            if low == character {
                matched = true;
            }
            index += 1;
        }
    }
    let _ = class_start;
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::paths::ProjectRoot;
    use std::sync::atomic::AtomicU64;

    struct TempDir {
        path: PathBuf,
    }

    impl TempDir {
        fn new(label: &str) -> Self {
            static COUNTER: AtomicU64 = AtomicU64::new(0);
            let path = std::env::temp_dir().join(format!(
                "autotest-host-fs-{label}-{}-{}",
                std::process::id(),
                COUNTER.fetch_add(1, Ordering::SeqCst)
            ));
            std::fs::create_dir_all(&path).expect("create temp dir");
            Self { path }
        }

        fn path(&self) -> &Path {
            &self.path
        }
    }

    impl Drop for TempDir {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.path);
        }
    }

    struct Fixture {
        _temp: TempDir,
        policy: PathPolicy,
    }

    fn fixture() -> Fixture {
        let temp = TempDir::new("fixture");
        let project = temp.path().join("project");
        for name in ["tests", "test_data", "src"] {
            std::fs::create_dir_all(project.join(name)).expect("create root");
        }
        let policy = PathPolicy::build(
            &project,
            None,
            &[
                ProjectRoot {
                    id: "cases".into(),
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
            ],
            &["testCase", "testData"],
        )
        .expect("build policy");
        Fixture {
            _temp: temp,
            policy,
        }
    }

    fn write_file(fixture: &Fixture, relative: &str, bytes: &[u8]) {
        let path = fixture.policy.project_root().join(relative);
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent).expect("create parent");
        }
        std::fs::write(path, bytes).expect("write fixture file");
    }

    fn error_code(result: Result<Value, HostError>) -> String {
        match result {
            Ok(value) => panic!("expected an error, got {value}"),
            Err(error) => error.code,
        }
    }

    #[test]
    fn stat_reports_missing_and_file() {
        let fixture = fixture();
        let missing = stat(&fixture.policy, Some("cases"), "missing.py").expect("stat missing");
        assert_eq!(missing["exists"], false);
        assert_eq!(missing["kind"], Value::Null);
        assert_eq!(missing["rootId"], "cases");

        write_file(&fixture, "tests/a.py", b"def test_a():\n    pass\n");
        let info = stat(&fixture.policy, Some("cases"), "a.py").expect("stat file");
        assert_eq!(info["exists"], true);
        assert_eq!(info["kind"], "file");
        assert_eq!(info["writable"], true);
        assert_eq!(info["projectPath"], "tests/a.py");
        let expected = textio::text_version("def test_a():\n    pass\n");
        assert_eq!(info["version"], expected);
    }

    #[test]
    fn read_text_normalizes_crlf_and_strips_bom() {
        let fixture = fixture();
        write_file(&fixture, "tests/eol.py", b"\xef\xbb\xbfa\r\nb\r\n");
        let read = read_text(&fixture.policy, Some("cases"), "eol.py").expect("read");
        assert_eq!(read["text"], "a\nb\n");
        assert_eq!(read["eol"], "crlf");
        assert_eq!(read["version"], textio::text_version("a\nb\n"));
        assert_eq!(read["size"], 9);
    }

    #[test]
    fn read_text_reports_missing_directory_and_binary() {
        let fixture = fixture();
        assert_eq!(
            error_code(read_text(&fixture.policy, Some("cases"), "missing.py")),
            "E_NOT_FOUND"
        );
        assert_eq!(
            error_code(read_text(&fixture.policy, Some("cases"), ".")),
            "E_NOT_DIR"
        );
        write_file(&fixture, "tests/blob.bin", b"abc\0def");
        assert_eq!(
            error_code(read_text(&fixture.policy, Some("cases"), "blob.bin")),
            "E_BINARY"
        );
    }

    #[test]
    fn read_text_rejects_oversized_files() {
        let fixture = fixture();
        let big = vec![b'a'; MAX_READ_BYTES + 1];
        write_file(&fixture, "tests/big.txt", &big);
        assert_eq!(
            error_code(read_text(&fixture.policy, Some("cases"), "big.txt")),
            "E_TOO_LARGE"
        );
    }

    #[test]
    fn list_returns_entries_and_honours_recursive_globs_and_limit() {
        let fixture = fixture();
        write_file(&fixture, "tests/a.py", b"a\n");
        write_file(&fixture, "tests/sub/b.py", b"b\n");
        write_file(&fixture, "tests/data.yaml", b"x: 1\n");

        let flat = list(&fixture.policy, Some("cases"), ".", false, &[], 5000).expect("list");
        assert_eq!(flat["entries"].as_array().map(Vec::len), Some(3));
        assert_eq!(flat["truncated"], false);

        let recursive = list(
            &fixture.policy,
            Some("cases"),
            ".",
            true,
            &["*.py".to_string()],
            5000,
        )
        .expect("list");
        assert_eq!(recursive["entries"].as_array().map(Vec::len), Some(2));

        let limited = list(&fixture.policy, Some("cases"), ".", false, &[], 1).expect("list");
        assert_eq!(limited["truncated"], true);
        assert_eq!(limited["entries"].as_array().map(Vec::len), Some(1));
    }

    #[test]
    fn write_text_new_file_is_lf_without_bom() {
        let fixture = fixture();
        let written = write_text(
            &fixture.policy,
            Some("cases"),
            "new.py",
            "a\r\nb\r\n",
            None,
            false,
        )
        .expect("write");
        assert_eq!(written["path"], "new.py");
        assert_eq!(written["eol"], "lf");
        let raw = std::fs::read(fixture.policy.project_root().join("tests/new.py")).expect("read");
        assert_eq!(raw, b"a\nb\n");
        let read = read_text(&fixture.policy, Some("cases"), "new.py").expect("read back");
        assert_eq!(written["version"], read["version"]);
    }

    #[test]
    fn write_text_restores_crlf_and_bom() {
        let fixture = fixture();
        write_file(&fixture, "tests/eol.py", b"\xef\xbb\xbfa\r\nb\r\n");
        let written = write_text(
            &fixture.policy,
            Some("cases"),
            "eol.py",
            "a\nB\n",
            None,
            false,
        )
        .expect("write");
        assert_eq!(written["eol"], "crlf");
        let raw = std::fs::read(fixture.policy.project_root().join("tests/eol.py")).expect("read");
        assert_eq!(raw, b"\xef\xbb\xbfa\r\nB\r\n");
    }

    #[test]
    fn write_text_rejects_a_stale_expected_version() {
        let fixture = fixture();
        write_file(&fixture, "tests/a.py", b"old\n");
        let error = write_text(
            &fixture.policy,
            Some("cases"),
            "a.py",
            "new\n",
            Some("deadbeefdeadbeef"),
            false,
        )
        .expect_err("stale version must fail");
        assert_eq!(error.code, "E_CONFLICT");
        let data = error.data.expect("conflict data");
        let current = textio::text_version("old\n");
        assert_eq!(data["detail"], current);
    }

    #[test]
    fn write_text_accepts_the_current_expected_version() {
        let fixture = fixture();
        write_file(&fixture, "tests/a.py", b"old\n");
        let current = textio::text_version("old\n");
        write_text(
            &fixture.policy,
            Some("cases"),
            "a.py",
            "new\n",
            Some(current.as_str()),
            false,
        )
        .expect("write with current version");
        let raw = std::fs::read(fixture.policy.project_root().join("tests/a.py")).expect("read");
        assert_eq!(raw, b"new\n");
    }

    #[test]
    fn write_text_creates_missing_directories() {
        let fixture = fixture();
        write_text(
            &fixture.policy,
            Some("cases"),
            "api/v2/test_new.py",
            "x = 1\n",
            None,
            false,
        )
        .expect("write nested");
        assert!(fixture
            .policy
            .project_root()
            .join("tests/api/v2/test_new.py")
            .is_file());
    }

    #[test]
    fn write_text_rejects_engine_and_non_authorable_roots() {
        let fixture = fixture();
        let engine = fixture._temp.path().join("engine");
        std::fs::create_dir_all(&engine).expect("engine dir");
        let policy = PathPolicy::build(
            fixture.policy.project_root(),
            Some(&fixture._temp.path().join("engine")),
            &[
                ProjectRoot {
                    id: "cases".into(),
                    kind: "testCase".into(),
                    path: "tests".into(),
                },
                ProjectRoot {
                    id: "code".into(),
                    kind: "code".into(),
                    path: "src".into(),
                },
            ],
            &["testCase"],
        )
        .expect("build policy");

        assert_eq!(
            error_code(write_text(
                &policy,
                Some("code"),
                "page.py",
                "x\n",
                None,
                false
            )),
            "E_NOT_AUTHORABLE"
        );
        assert_eq!(
            error_code(write_text(
                &policy,
                None,
                "scripts/adapter.py",
                "x\n",
                None,
                false
            )),
            "E_READONLY"
        );
    }

    #[test]
    fn the_temp_file_is_removed_after_a_write() {
        let fixture = fixture();
        write_text(
            &fixture.policy,
            Some("cases"),
            "atomic.py",
            "a = 2\n",
            None,
            false,
        )
        .expect("write");
        let entries: Vec<_> = std::fs::read_dir(fixture.policy.project_root().join("tests"))
            .expect("read dir")
            .filter_map(|item| item.ok())
            .map(|item| item.file_name().to_string_lossy().to_string())
            .collect();
        assert_eq!(entries, vec!["atomic.py".to_string()]);
    }

    #[test]
    fn glob_matching_spans_directories_and_is_case_insensitive_on_windows() {
        assert!(glob_match_chars(
            &"*.py".chars().collect::<Vec<_>>(),
            &"pkg/sub/test_a.py".chars().collect::<Vec<_>>()
        ));
        assert!(glob_matches("*.py", "pkg/sub/test_a.py"));
        assert!(!glob_matches("*.py", "pkg/sub/test_a.yaml"));
        assert!(glob_matches("test_?.py", "test_a.py"));
        assert!(glob_matches("[ab]*.py", "b.py"));
        assert!(!glob_matches("[!a]*.py", "a.py"));
        #[cfg(windows)]
        assert!(glob_matches("*.PY", "pkg/test_a.py"));
    }
}
