//! V5 source/data file access.
//!
//! Reads are allowed for ordinary text files inside the workspace. Writes are
//! limited to the scope's test/data roots (and explicitly editable code roots),
//! with canonical containment, symlink escape rejection, optimistic-version
//! checks, and byte/CAS snapshots stored in the V5 state directory.

use std::collections::BTreeSet;
use std::fs;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::time::Duration;

use serde::{Deserialize, Serialize};
use serde_json::json;
use sha2::{Digest, Sha256};

use crate::error::HostError;
use crate::fs as hostfs;
use crate::textio;
use crate::time::{iso8601_from_unix, now_stamp_micros};
use super::files;
use super::model::{TestScope, Workspace};
use super::state::V5State;

pub const MAX_SOURCE_BYTES: usize = 2 * 1024 * 1024;
pub const MAX_APPLY_CHANGES: usize = 100;
pub const MAX_APPLY_TOTAL_BYTES: usize = 8 * 1024 * 1024;
const SNAPSHOT_KEEP: usize = 20;
const FILE_LOCK_TIMEOUT: Duration = Duration::from_secs(10);
const CONFIG_FILE_NAMES: &[&str] = &[
    "pytest.ini",
    "conftest.py",
    "pyproject.toml",
    "setup.cfg",
    "tox.ini",
    "requirements.txt",
];

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SourceFile {
    pub path: String,
    pub text: String,
    pub version: String,
    pub size: u64,
    pub eol: String,
    pub bom: bool,
    pub writable: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub read_only_reason: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SnapshotEntry {
    pub id: String,
    pub saved_at: String,
    pub size: u64,
}

/// One file write proposed by a batch apply (AI plan or multi-file template).
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct FileChange {
    pub path: String,
    /// `create` or `replace`; omitted means infer from whether the file exists.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub action: Option<String>,
    pub content: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub expected_version: Option<String>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ApplyOptions {
    /// Allow editing configuration files such as `pytest.ini`, `conftest.py`
    /// and `pyproject.toml`, which are otherwise read-only.
    #[serde(default)]
    pub allow_config_edits: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct AppliedChange {
    pub path: String,
    pub action: String,
    pub version: String,
    pub size: u64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub snapshot: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ApplyOutcome {
    pub applied: Vec<AppliedChange>,
    pub total_bytes: u64,
}

#[derive(Debug, Clone)]
struct ResolvedFile {
    relative: String,
    absolute: PathBuf,
    writable: bool,
    read_only_reason: Option<String>,
}

fn canonical(path: &Path) -> PathBuf {
    let path = path.canonicalize().unwrap_or_else(|_| path.to_path_buf());
    simplify(path)
}

fn simplify(path: PathBuf) -> PathBuf {
    let text = path.to_string_lossy();
    if let Some(rest) = text.strip_prefix(r"\\?\") {
        return PathBuf::from(rest);
    }
    path
}

pub(crate) fn normalize_relative(path: &str) -> Result<String, HostError> {
    let raw = path.replace('\\', "/");
    let raw = raw.trim();
    if raw.is_empty()
        || raw.starts_with('/')
        || raw.contains('\0')
        || (raw.as_bytes().len() >= 2 && raw.as_bytes()[1] == b':')
    {
        return Err(outside_error(path));
    }
    let mut parts = Vec::new();
    for part in raw.split('/') {
        if part.is_empty() || part == "." {
            continue;
        }
        if part == ".." {
            return Err(outside_error(path));
        }
        if files::EXCLUDED_DIRS.contains(&part) {
            return Err(HostError::new(
                "E_V5_FILE_FORBIDDEN",
                format!("该路径位于 V5 禁读/禁写目录：{part}"),
            ));
        }
        parts.push(part);
    }
    if parts.is_empty() {
        return Err(outside_error(path));
    }
    Ok(parts.join("/"))
}

fn outside_error(path: &str) -> HostError {
    HostError::new(
        "E_V5_FILE_OUTSIDE",
        format!("文件路径必须位于当前工作区内：{path}"),
    )
}

fn resolve(
    workspace: &Workspace,
    scope: &TestScope,
    path: &str,
) -> Result<ResolvedFile, HostError> {
    resolve_with_options(workspace, scope, path, false)
}

fn resolve_with_options(
    workspace: &Workspace,
    scope: &TestScope,
    path: &str,
    allow_config_edits: bool,
) -> Result<ResolvedFile, HostError> {
    let workspace_root = canonical(Path::new(&workspace.root));
    let normalized = normalize_relative(path)?;
    let candidate = workspace_root.join(&normalized);
    let metadata = fs::metadata(&candidate).map_err(|error| {
        if error.kind() == std::io::ErrorKind::NotFound {
            HostError::new(
                "E_V5_FILE_NOT_FOUND",
                format!("文件不存在：{normalized}"),
            )
        } else {
            HostError::new(
                "E_V5_FILE_IO",
                format!("无法读取文件信息：{normalized}（{error}）"),
            )
        }
    })?;
    if !metadata.is_file() {
        return Err(HostError::new(
            "E_V5_FILE_NOT_REGULAR",
            format!("不是普通文件：{normalized}"),
        ));
    }
    let absolute = candidate.canonicalize().map_err(|error| {
        HostError::new(
            "E_V5_FILE_IO",
            format!("无法解析文件路径：{normalized}（{error}）"),
        )
    })?;
    let absolute = simplify(absolute);
    if !absolute.starts_with(&workspace_root) {
        return Err(outside_error(path));
    }
    let relative = absolute
        .strip_prefix(&workspace_root)
        .map(files::relative_to_posix)
        .unwrap_or_else(|_| normalized.clone());
    let (writable, read_only_reason) =
        writable_state_with_options(scope, &relative, allow_config_edits);
    Ok(ResolvedFile {
        relative,
        absolute,
        writable,
        read_only_reason,
    })
}

fn is_config_file(scope: &TestScope, relative: &str) -> bool {
    let normalized = relative.replace('\\', "/");
    let normalized = normalized.trim_start_matches("./");
    if scope.config_files.iter().any(|config| {
        let config = config.replace('\\', "/");
        let config = config.trim_start_matches("./");
        !config.is_empty() && normalized == config
    }) {
        return true;
    }
    let name = normalized.rsplit('/').next().unwrap_or(normalized);
    CONFIG_FILE_NAMES
        .iter()
        .any(|candidate| name.eq_ignore_ascii_case(candidate))
}

fn writable_state_with_options(
    scope: &TestScope,
    relative: &str,
    allow_config_edits: bool,
) -> (bool, Option<String>) {
    if is_config_file(scope, relative) {
        if allow_config_edits {
            return (true, None);
        }
        return (
            false,
            Some(
                "配置文件（pytest.ini / conftest.py / pyproject.toml 等）需要显式允许配置编辑。"
                    .to_string(),
            ),
        );
    }
    writable_state(scope, relative)
}

fn writable_state(scope: &TestScope, relative: &str) -> (bool, Option<String>) {
    let mut roots: Vec<&str> = Vec::new();
    roots.extend(scope.test_paths.iter().map(String::as_str));
    roots.extend(scope.data_roots.iter().map(String::as_str));
    if scope.allow_code_edits {
        roots.extend(scope.code_roots.iter().map(String::as_str));
    }
    if roots.is_empty() {
        return (
            false,
            Some("该作用域没有 testPaths/dataRoots 可编辑根".to_string()),
        );
    }
    for root in roots {
        if under_root(relative, root) {
            return (true, None);
        }
    }
    (
        false,
        Some("文件不在该作用域的 testPaths/dataRoots 可编辑范围内".to_string()),
    )
}

fn under_root(relative: &str, root: &str) -> bool {
    let root = root.replace('\\', "/");
    let root = root.trim().trim_start_matches("./").trim_end_matches('/');
    if root.is_empty() || root == "." {
        return true;
    }
    if root.starts_with('/')
        || (root.as_bytes().len() >= 2 && root.as_bytes()[1] == b':')
        || root.split('/').any(|part| part == "..")
    {
        return false;
    }
    relative == root || relative.starts_with(&format!("{root}/"))
}

fn binary(raw: &[u8]) -> bool {
    raw.iter().take(8192).any(|byte| *byte == 0)
}

fn decode_source(
    resolved: &ResolvedFile,
    raw: &[u8],
    writable: bool,
    read_only_reason: Option<String>,
) -> Result<SourceFile, HostError> {
    if raw.len() > MAX_SOURCE_BYTES {
        return Err(HostError::new(
            "E_V5_FILE_TOO_LARGE",
            format!(
                "文件超过 V5 文本读取上限（{} 字节）：{}",
                MAX_SOURCE_BYTES, resolved.relative
            ),
        ));
    }
    if binary(raw) {
        return Err(HostError::new(
            "E_V5_FILE_BINARY",
            format!("二进制文件不能按文本编辑：{}", resolved.relative),
        ));
    }
    let decoded = textio::decode(raw);
    Ok(SourceFile {
        path: resolved.relative.clone(),
        text: decoded.text.clone(),
        version: textio::text_version(&decoded.text),
        size: raw.len() as u64,
        eol: decoded.eol.as_str().to_string(),
        bom: decoded.bom,
        writable,
        read_only_reason,
    })
}

pub fn read_file(
    workspace: &Workspace,
    scope_id: &str,
    path: &str,
) -> Result<SourceFile, HostError> {
    let (_, scope) = workspace.find_scope(scope_id).ok_or_else(|| {
        HostError::new(
            "E_V5_SCOPE_NOT_FOUND",
            format!("测试作用域 {scope_id} 不在当前工作区模型中，请重新扫描。"),
        )
    })?;
    let resolved = resolve(workspace, scope, path)?;
    let metadata = fs::metadata(&resolved.absolute).map_err(|error| {
        HostError::new(
            "E_V5_FILE_IO",
            format!("读取文件信息失败：{}（{error}）", resolved.relative),
        )
    })?;
    if metadata.len() > MAX_SOURCE_BYTES as u64 {
        return Err(HostError::new(
            "E_V5_FILE_TOO_LARGE",
            format!(
                "文件超过 V5 文本读取上限（{} 字节）：{}",
                MAX_SOURCE_BYTES, resolved.relative
            ),
        ));
    }
    let file = fs::File::open(&resolved.absolute).map_err(|error| {
        HostError::new(
            "E_V5_FILE_IO",
            format!("读取文件失败：{}（{error}）", resolved.relative),
        )
    })?;
    let mut raw = Vec::new();
    file.take(MAX_SOURCE_BYTES as u64 + 1)
        .read_to_end(&mut raw)
        .map_err(|error| {
            HostError::new(
                "E_V5_FILE_IO",
                format!("读取文件失败：{}（{error}）", resolved.relative),
            )
        })?;
    decode_source(
        &resolved,
        &raw,
        resolved.writable,
        resolved.read_only_reason.clone(),
    )
}

pub fn write_file(
    state: &V5State,
    workspace: &Workspace,
    scope_id: &str,
    path: &str,
    text: &str,
    expected_version: Option<&str>,
) -> Result<SourceFile, HostError> {
    let (_, scope) = workspace.find_scope(scope_id).ok_or_else(|| {
        HostError::new(
            "E_V5_SCOPE_NOT_FOUND",
            format!("测试作用域 {scope_id} 不在当前工作区模型中，请重新扫描。"),
        )
    })?;
    let mut resolved = resolve(workspace, scope, path)?;
    let _lock = state.lock(
        &file_lock_name(&workspace.id, &resolved.relative),
        FILE_LOCK_TIMEOUT,
    )?;
    resolved = resolve(workspace, scope, path)?;
    if !resolved.writable {
        return Err(HostError::new(
            "E_V5_FILE_READ_ONLY",
            resolved
                .read_only_reason
                .unwrap_or_else(|| "该文件当前只读。".to_string()),
        ));
    }
    let metadata = fs::metadata(&resolved.absolute).map_err(|error| {
        HostError::new(
            "E_V5_FILE_IO",
            format!("读取待写文件信息失败：{}（{error}）", resolved.relative),
        )
    })?;
    if metadata.len() > MAX_SOURCE_BYTES as u64 {
        return Err(HostError::new(
            "E_V5_FILE_TOO_LARGE",
            format!(
                "文件超过 V5 文本编辑上限（{} 字节）：{}",
                MAX_SOURCE_BYTES, resolved.relative
            ),
        ));
    }
    let file = fs::File::open(&resolved.absolute).map_err(|error| {
        HostError::new(
            "E_V5_FILE_IO",
            format!("读取待写文件失败：{}（{error}）", resolved.relative),
        )
    })?;
    let mut raw = Vec::new();
    file.take(MAX_SOURCE_BYTES as u64 + 1)
        .read_to_end(&mut raw)
        .map_err(|error| {
            HostError::new(
                "E_V5_FILE_IO",
                format!("读取待写文件失败：{}（{error}）", resolved.relative),
            )
        })?;
    if raw.len() > MAX_SOURCE_BYTES {
        return Err(HostError::new(
            "E_V5_FILE_TOO_LARGE",
            format!(
                "文件超过 V5 文本编辑上限（{} 字节）：{}",
                MAX_SOURCE_BYTES, resolved.relative
            ),
        ));
    }
    if binary(&raw) {
        return Err(HostError::new(
            "E_V5_FILE_BINARY",
            format!("二进制文件不能按文本写入：{}", resolved.relative),
        ));
    }
    let previous = textio::decode(&raw);
    let current_version = textio::text_version(&previous.text);
    if let Some(expected) = expected_version {
        if expected != current_version {
            let mut error = HostError::new(
                "E_V5_FILE_CONFLICT",
                format!("文件已被其他窗口或进程修改：{}", resolved.relative),
            );
            error.data = Some(json!({ "currentVersion": current_version }));
            return Err(error);
        }
    }
    if text.contains('\0') {
        return Err(HostError::new(
            "E_V5_FILE_BINARY",
            "写入文本包含 NUL 字符。",
        ));
    }
    let normalized = textio::normalize_newlines(text);
    let version = textio::text_version(&normalized);
    let body = textio::restore_endings(&normalized, Some(&previous));
    let mut output = Vec::with_capacity(body.len() + 3);
    if previous.bom {
        output.extend_from_slice(textio::UTF8_BOM);
    }
    output.extend_from_slice(body.as_bytes());
    if output.len() > MAX_SOURCE_BYTES + 4 {
        return Err(HostError::new(
            "E_V5_FILE_TOO_LARGE",
            format!("写入内容超过 V5 文本上限：{}", resolved.relative),
        ));
    }
    let _ = snapshot(state, &workspace.id, &resolved.relative, &raw);
    hostfs::atomic_write(&resolved.absolute, &output).map_err(|error| {
        HostError::new(
            "E_V5_FILE_IO",
            format!("写入文件失败：{}（{error}）", resolved.relative),
        )
    })?;
    Ok(SourceFile {
        path: resolved.relative,
        text: normalized,
        version,
        size: output.len() as u64,
        eol: textio::eol_of(&body).as_str().to_string(),
        bom: previous.bom,
        writable: true,
        read_only_reason: None,
    })
}

#[derive(Debug, Clone)]
struct NewFilePlan {
    relative: String,
    absolute: PathBuf,
    missing_dirs: Vec<PathBuf>,
}

fn plan_new_file(workspace_root: &Path, relative: &str) -> Result<NewFilePlan, HostError> {
    let parts: Vec<&str> = relative.split('/').collect();
    let Some((file_name, dirs)) = parts.split_last() else {
        return Err(outside_error(relative));
    };
    if file_name.is_empty() {
        return Err(outside_error(relative));
    }
    let mut current = workspace_root.to_path_buf();
    let mut missing_dirs = Vec::new();
    let mut missing_started = false;
    for part in dirs {
        let next = current.join(part);
        if missing_started {
            missing_dirs.push(next.clone());
            current = next;
            continue;
        }
        match fs::symlink_metadata(&next) {
            Ok(metadata) => {
                if metadata.file_type().is_symlink() {
                    return Err(HostError::new(
                        "E_V5_FILE_OUTSIDE",
                        format!("文件路径包含符号链接，已拒绝：{relative}"),
                    ));
                }
                if !metadata.is_dir() {
                    let parent_rel = next
                        .strip_prefix(workspace_root)
                        .map(files::relative_to_posix)
                        .unwrap_or_else(|_| relative.to_string());
                    return Err(HostError::new(
                        "E_V5_FILE_PARENT_MISSING",
                        format!("目标父路径不是目录：{parent_rel}"),
                    ));
                }
                let canonical = simplify(next.canonicalize().map_err(|error| {
                    HostError::new(
                        "E_V5_FILE_IO",
                        format!("无法解析目标父目录：{relative}（{error}）"),
                    )
                })?);
                if !canonical.starts_with(workspace_root) {
                    return Err(outside_error(relative));
                }
                current = canonical;
            }
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
                missing_dirs.push(next.clone());
                current = next;
                missing_started = true;
            }
            Err(error) => {
                return Err(HostError::new(
                    "E_V5_FILE_IO",
                    format!("无法读取目标父目录：{relative}（{error}）"),
                ))
            }
        }
    }
    let absolute = current.join(file_name);
    let rel_parent = current
        .strip_prefix(workspace_root)
        .map_err(|_| outside_error(relative))?;
    let relative = files::join_rel(&files::relative_to_posix(rel_parent), file_name);
    Ok(NewFilePlan {
        relative,
        absolute,
        missing_dirs,
    })
}

fn cleanup_created_dirs(created: &[PathBuf]) {
    for directory in created.iter().rev() {
        let _ = fs::remove_dir(directory);
    }
}

fn ensure_new_file_dirs(
    workspace_root: &Path,
    plan: NewFilePlan,
    hint: &str,
) -> Result<(NewFilePlan, Vec<PathBuf>), HostError> {
    let mut created: Vec<PathBuf> = Vec::new();
    for directory in &plan.missing_dirs {
        match fs::create_dir(directory) {
            Ok(()) => created.push(directory.clone()),
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => {
                match fs::symlink_metadata(directory) {
                    Ok(metadata) if metadata.is_dir() && !metadata.file_type().is_symlink() => {}
                    _ => {
                        cleanup_created_dirs(&created);
                        return Err(outside_error(hint));
                    }
                }
            }
            Err(error) => {
                cleanup_created_dirs(&created);
                return Err(HostError::new(
                    "E_V5_FILE_IO",
                    format!("无法创建目录 {}：{error}", directory.display()),
                ));
            }
        }
    }
    let Some(parent) = plan.absolute.parent() else {
        cleanup_created_dirs(&created);
        return Err(outside_error(hint));
    };
    let parent_canonical = match parent.canonicalize() {
        Ok(path) => simplify(path),
        Err(error) => {
            cleanup_created_dirs(&created);
            return Err(HostError::new(
                "E_V5_FILE_IO",
                format!("无法解析目标父目录：{hint}（{error}）"),
            ));
        }
    };
    if !parent_canonical.starts_with(workspace_root) {
        cleanup_created_dirs(&created);
        return Err(outside_error(hint));
    }
    let Some(file_name) = plan.absolute.file_name() else {
        cleanup_created_dirs(&created);
        return Err(outside_error(hint));
    };
    let rel_parent = parent_canonical
        .strip_prefix(workspace_root)
        .map_err(|_| {
            cleanup_created_dirs(&created);
            outside_error(hint)
        })?;
    let relative = files::join_rel(
        &files::relative_to_posix(rel_parent),
        &file_name.to_string_lossy(),
    );
    Ok((
        NewFilePlan {
            relative,
            absolute: parent_canonical.join(file_name),
            missing_dirs: Vec::new(),
        },
        created,
    ))
}

fn write_new_file(plan: &NewFilePlan, raw: &[u8]) -> Result<(), HostError> {
    let mut file = match fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&plan.absolute)
    {
        Ok(file) => file,
        Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => {
            return Err(HostError::new(
                "E_V5_FILE_EXISTS",
                format!("文件已存在：{}", plan.relative),
            ));
        }
        Err(error) => {
            return Err(HostError::new(
                "E_V5_FILE_IO",
                format!("创建文件失败：{}（{error}）", plan.relative),
            ));
        }
    };
    if let Err(error) = file.write_all(raw).and_then(|_| file.flush()) {
        drop(file);
        let _ = fs::remove_file(&plan.absolute);
        return Err(HostError::new(
            "E_V5_FILE_IO",
            format!("写入新文件失败：{}（{error}）", plan.relative),
        ));
    }
    let _ = file.sync_all();
    Ok(())
}

fn read_only_error(reason: Option<String>, fallback: &str) -> HostError {
    HostError::new(
        "E_V5_FILE_READ_ONLY",
        reason.unwrap_or_else(|| format!("目标文件当前只读：{fallback}")),
    )
}

/// Create a new file, creating missing parent directories level by level inside
/// the workspace. Every existing ancestor is canonicalized and checked for
/// symlink escapes before anything is created.
pub fn create_file(
    state: &V5State,
    workspace: &Workspace,
    scope_id: &str,
    path: &str,
    text: &str,
) -> Result<SourceFile, HostError> {
    let (_, scope) = workspace.find_scope(scope_id).ok_or_else(|| {
        HostError::new(
            "E_V5_SCOPE_NOT_FOUND",
            format!("测试作用域 {scope_id} 不在当前工作区模型中，请重新扫描。"),
        )
    })?;
    if text.len() > MAX_SOURCE_BYTES {
        return Err(HostError::new(
            "E_V5_FILE_TOO_LARGE",
            format!("新建文件超过 V5 文本上限：{path}"),
        ));
    }
    if text.contains('\0') {
        return Err(HostError::new(
            "E_V5_FILE_BINARY",
            "新建文件文本包含 NUL 字符。",
        ));
    }
    let workspace_root = canonical(Path::new(&workspace.root));
    let relative = normalize_relative(path)?;
    let (writable, reason) = writable_state_with_options(scope, &relative, false);
    if !writable {
        return Err(read_only_error(reason, &relative));
    }
    let _lock = state.lock(
        &file_lock_name(&workspace.id, &relative),
        FILE_LOCK_TIMEOUT,
    )?;
    let normalized = textio::normalize_newlines(text);
    let version = textio::text_version(&normalized);
    let raw = normalized.as_bytes();
    if raw.len() > MAX_SOURCE_BYTES + 4 {
        return Err(HostError::new(
            "E_V5_FILE_TOO_LARGE",
            format!("新建文件超过 V5 文本上限：{relative}"),
        ));
    }
    let size = raw.len() as u64;
    let plan = plan_new_file(&workspace_root, &relative)?;
    let (plan, created_dirs) = ensure_new_file_dirs(&workspace_root, plan, &relative)?;
    let (writable, reason) = writable_state_with_options(scope, &plan.relative, false);
    if !writable {
        cleanup_created_dirs(&created_dirs);
        return Err(read_only_error(reason, &plan.relative));
    }
    if let Err(error) = write_new_file(&plan, raw) {
        cleanup_created_dirs(&created_dirs);
        return Err(error);
    }
    Ok(SourceFile {
        path: plan.relative,
        text: normalized,
        version,
        size,
        eol: "lf".into(),
        bom: false,
        writable: true,
        read_only_reason: None,
    })
}

fn read_existing_raw(absolute: &Path, relative: &str) -> Result<Vec<u8>, HostError> {
    let metadata = fs::metadata(absolute).map_err(|error| {
        HostError::new(
            "E_V5_FILE_IO",
            format!("读取待写文件信息失败：{relative}（{error}）"),
        )
    })?;
    if metadata.len() > MAX_SOURCE_BYTES as u64 {
        return Err(HostError::new(
            "E_V5_FILE_TOO_LARGE",
            format!(
                "文件超过 V5 文本编辑上限（{} 字节）：{relative}",
                MAX_SOURCE_BYTES
            ),
        ));
    }
    let file = fs::File::open(absolute).map_err(|error| {
        HostError::new(
            "E_V5_FILE_IO",
            format!("读取待写文件失败：{relative}（{error}）"),
        )
    })?;
    let mut raw = Vec::new();
    file.take(MAX_SOURCE_BYTES as u64 + 1)
        .read_to_end(&mut raw)
        .map_err(|error| {
            HostError::new(
                "E_V5_FILE_IO",
                format!("读取待写文件失败：{relative}（{error}）"),
            )
        })?;
    if raw.len() > MAX_SOURCE_BYTES {
        return Err(HostError::new(
            "E_V5_FILE_TOO_LARGE",
            format!(
                "文件超过 V5 文本编辑上限（{} 字节）：{relative}",
                MAX_SOURCE_BYTES
            ),
        ));
    }
    if binary(&raw) {
        return Err(HostError::new(
            "E_V5_FILE_BINARY",
            format!("二进制文件不能按文本写入：{relative}"),
        ));
    }
    Ok(raw)
}

fn build_replacement(
    text: &str,
    previous: &textio::DecodedText,
    relative: &str,
) -> Result<(String, String, Vec<u8>), HostError> {
    let normalized = textio::normalize_newlines(text);
    let version = textio::text_version(&normalized);
    let body = textio::restore_endings(&normalized, Some(previous));
    let mut output = Vec::with_capacity(body.len() + 3);
    if previous.bom {
        output.extend_from_slice(textio::UTF8_BOM);
    }
    output.extend_from_slice(body.as_bytes());
    if output.len() > MAX_SOURCE_BYTES + 4 {
        return Err(HostError::new(
            "E_V5_FILE_TOO_LARGE",
            format!("写入内容超过 V5 文本上限：{relative}"),
        ));
    }
    Ok((normalized, version, output))
}

struct PreparedChange {
    relative: String,
    action: String,
    normalized_text: String,
    version: String,
    output: Vec<u8>,
    size: u64,
    expected_version: Option<String>,
    existing: bool,
    previous_raw: Option<Vec<u8>>,
    absolute: Option<PathBuf>,
    plan: Option<NewFilePlan>,
}

/// Atomically apply a batch of file creations/replacements.
///
/// The whole batch is preflighted first (paths, writable roots, config
/// permission, size limits, action and version conflicts), paths are locked in
/// sorted order, existing files are snapshotted, and any failure rolls back
/// everything already written.
pub fn apply_changes(
    state: &V5State,
    workspace: &Workspace,
    scope_id: &str,
    changes: &[FileChange],
    options: &ApplyOptions,
) -> Result<ApplyOutcome, HostError> {
    let (_, scope) = workspace.find_scope(scope_id).ok_or_else(|| {
        HostError::new(
            "E_V5_SCOPE_NOT_FOUND",
            format!("测试作用域 {scope_id} 不在当前工作区模型中，请重新扫描。"),
        )
    })?;
    if changes.len() > MAX_APPLY_CHANGES {
        return Err(HostError::new(
            "E_V5_APPLY_LIMIT",
            format!("单次最多写入 {MAX_APPLY_CHANGES} 个文件。"),
        ));
    }
    let workspace_root = canonical(Path::new(&workspace.root));
    let mut prepared: Vec<PreparedChange> = Vec::new();
    let mut seen: BTreeSet<String> = BTreeSet::new();
    let mut total_bytes = 0usize;

    for change in changes {
        let normalized = normalize_relative(&change.path)?;
        let action_hint = change
            .action
            .as_deref()
            .map(|value| value.trim().to_ascii_lowercase())
            .filter(|value| !value.is_empty());
        if let Some(action) = action_hint.as_deref() {
            if action != "create" && action != "replace" {
                return Err(HostError::new(
                    "E_INVALID_PARAMS",
                    format!("不支持的写入动作：{action}（仅支持 create / replace）。"),
                ));
            }
        }
        if change.content.len() > MAX_SOURCE_BYTES {
            return Err(HostError::new(
                "E_V5_FILE_TOO_LARGE",
                format!("写入内容超过 V5 文本上限：{}", normalized),
            ));
        }
        if change.content.contains('\0') {
            return Err(HostError::new(
                "E_V5_FILE_BINARY",
                format!("写入文本包含 NUL 字符：{}", normalized),
            ));
        }
        let candidate = workspace_root.join(&normalized);
        let exists = match fs::symlink_metadata(&candidate) {
            Ok(_) => true,
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => false,
            Err(error) => {
                return Err(HostError::new(
                    "E_V5_FILE_IO",
                    format!("无法读取目标文件信息：{normalized}（{error}）"),
                ))
            }
        };
        let expected_version = change
            .expected_version
            .as_deref()
            .map(str::trim)
            .filter(|value| !value.is_empty())
            .map(str::to_string);
        if exists {
            let resolved = resolve_with_options(
                workspace,
                scope,
                &normalized,
                options.allow_config_edits,
            )?;
            if !resolved.writable {
                return Err(read_only_error(resolved.read_only_reason, &resolved.relative));
            }
            if action_hint.as_deref() == Some("create") {
                return Err(HostError::new(
                    "E_V5_FILE_EXISTS",
                    format!("文件已存在：{}", resolved.relative),
                ));
            }
            let raw = read_existing_raw(&resolved.absolute, &resolved.relative)?;
            let previous = textio::decode(&raw);
            let current_version = textio::text_version(&previous.text);
            if let Some(expected) = expected_version.as_deref() {
                if expected != current_version {
                    let mut error = HostError::new(
                        "E_V5_FILE_CONFLICT",
                        format!("文件已被其他窗口或进程修改：{}", resolved.relative),
                    );
                    error.data = Some(json!({ "currentVersion": current_version }));
                    return Err(error);
                }
            }
            let (normalized_text, version, output) =
                build_replacement(&change.content, &previous, &resolved.relative)?;
            if !seen.insert(resolved.relative.clone()) {
                return Err(HostError::new(
                    "E_V5_FILE_DUPLICATE",
                    format!("重复的文件路径：{}", resolved.relative),
                ));
            }
            total_bytes += output.len();
            if total_bytes > MAX_APPLY_TOTAL_BYTES {
                return Err(HostError::new(
                    "E_V5_FILE_TOO_LARGE",
                    format!("批量写入总大小超过上限（{MAX_APPLY_TOTAL_BYTES} 字节）。"),
                ));
            }
            prepared.push(PreparedChange {
                relative: resolved.relative,
                action: "replace".into(),
                normalized_text,
                version,
                size: output.len() as u64,
                output,
                expected_version,
                existing: true,
                previous_raw: Some(raw),
                absolute: Some(resolved.absolute),
                plan: None,
            });
        } else {
            if action_hint.as_deref() == Some("replace") {
                return Err(HostError::new(
                    "E_V5_FILE_NOT_FOUND",
                    format!("待替换文件不存在：{normalized}"),
                ));
            }
            if let Some(expected) = expected_version.as_deref() {
                return Err(HostError::new(
                    "E_V5_FILE_CONFLICT",
                    format!("新建文件不能指定 expectedVersion：{normalized}（期望 {expected}）"),
                ));
            }
            let (writable, reason) =
                writable_state_with_options(scope, &normalized, options.allow_config_edits);
            if !writable {
                return Err(read_only_error(reason, &normalized));
            }
            let plan = plan_new_file(&workspace_root, &normalized)?;
            let (writable, reason) =
                writable_state_with_options(scope, &plan.relative, options.allow_config_edits);
            if !writable {
                return Err(read_only_error(reason, &plan.relative));
            }
            match fs::symlink_metadata(&plan.absolute) {
                Ok(_) => {
                    return Err(HostError::new(
                        "E_V5_FILE_EXISTS",
                        format!("文件已存在：{}", plan.relative),
                    ))
                }
                Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
                Err(error) => {
                    return Err(HostError::new(
                        "E_V5_FILE_IO",
                        format!("无法读取目标文件信息：{}（{error}）", plan.relative),
                    ))
                }
            }
            if !seen.insert(plan.relative.clone()) {
                return Err(HostError::new(
                    "E_V5_FILE_DUPLICATE",
                    format!("重复的文件路径：{}", plan.relative),
                ));
            }
            let normalized_text = textio::normalize_newlines(&change.content);
            let version = textio::text_version(&normalized_text);
            let output = normalized_text.as_bytes().to_vec();
            if output.len() > MAX_SOURCE_BYTES + 4 {
                return Err(HostError::new(
                    "E_V5_FILE_TOO_LARGE",
                    format!("新建文件超过 V5 文本上限：{}", plan.relative),
                ));
            }
            total_bytes += output.len();
            if total_bytes > MAX_APPLY_TOTAL_BYTES {
                return Err(HostError::new(
                    "E_V5_FILE_TOO_LARGE",
                    format!("批量写入总大小超过上限（{MAX_APPLY_TOTAL_BYTES} 字节）。"),
                ));
            }
            prepared.push(PreparedChange {
                relative: plan.relative.clone(),
                action: "create".into(),
                normalized_text,
                version,
                size: output.len() as u64,
                output,
                expected_version: None,
                existing: false,
                previous_raw: None,
                absolute: None,
                plan: Some(plan),
            });
        }
    }

    prepared.sort_by(|left, right| left.relative.cmp(&right.relative));
    let mut locks = Vec::with_capacity(prepared.len());
    for change in &prepared {
        locks.push(state.lock(
            &file_lock_name(&workspace.id, &change.relative),
            FILE_LOCK_TIMEOUT,
        )?);
    }

    // Re-validate after acquiring every lock so concurrent writers cannot slip
    // between preflight and write.
    for change in &mut prepared {
        if change.existing {
            let resolved = resolve_with_options(
                workspace,
                scope,
                &change.relative,
                options.allow_config_edits,
            )?;
            if !resolved.writable {
                return Err(read_only_error(resolved.read_only_reason, &resolved.relative));
            }
            let raw = read_existing_raw(&resolved.absolute, &resolved.relative)?;
            let previous = textio::decode(&raw);
            let current_version = textio::text_version(&previous.text);
            if let Some(expected) = change.expected_version.as_deref() {
                if expected != current_version {
                    let mut error = HostError::new(
                        "E_V5_FILE_CONFLICT",
                        format!("文件已被其他窗口或进程修改：{}", resolved.relative),
                    );
                    error.data = Some(json!({ "currentVersion": current_version }));
                    return Err(error);
                }
            }
            let (normalized_text, version, output) =
                build_replacement(&change.normalized_text, &previous, &resolved.relative)?;
            change.relative = resolved.relative;
            change.normalized_text = normalized_text;
            change.version = version;
            change.size = output.len() as u64;
            change.output = output;
            change.previous_raw = Some(raw);
            change.absolute = Some(resolved.absolute);
        } else {
            let plan = plan_new_file(&workspace_root, &change.relative)?;
            let (writable, reason) =
                writable_state_with_options(scope, &plan.relative, options.allow_config_edits);
            if !writable {
                return Err(read_only_error(reason, &plan.relative));
            }
            match fs::symlink_metadata(&plan.absolute) {
                Ok(_) => {
                    return Err(HostError::new(
                        "E_V5_FILE_EXISTS",
                        format!("文件已存在：{}", plan.relative),
                    ))
                }
                Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
                Err(error) => {
                    return Err(HostError::new(
                        "E_V5_FILE_IO",
                        format!("无法读取目标文件信息：{}（{error}）", plan.relative),
                    ))
                }
            }
            change.relative = plan.relative.clone();
            change.plan = Some(plan);
        }
    }

    let mut snapshots: Vec<Option<String>> = Vec::with_capacity(prepared.len());
    for change in &prepared {
        if change.existing {
            let raw = change.previous_raw.as_deref().unwrap_or(&[]);
            let path = snapshot(state, &workspace.id, &change.relative, raw)?;
            snapshots.push(
                path.file_name()
                    .map(|name| name.to_string_lossy().into_owned()),
            );
        } else {
            snapshots.push(None);
        }
    }

    struct WrittenRecord {
        change_index: usize,
        absolute: PathBuf,
        created_dirs: Vec<PathBuf>,
    }
    let mut written: Vec<WrittenRecord> = Vec::with_capacity(prepared.len());
    for (index, change) in prepared.iter().enumerate() {
        let result: Result<(PathBuf, Vec<PathBuf>), HostError> = if change.existing {
            let Some(absolute) = change.absolute.clone() else {
                return Err(HostError::new(
                    "E_V5_FILE_IO",
                    format!("缺少已解析的目标路径：{}", change.relative),
                ));
            };
            hostfs::atomic_write(&absolute, &change.output)
                .map(|_| (absolute, Vec::new()))
                .map_err(|error| {
                    HostError::new(
                        "E_V5_FILE_IO",
                        format!("写入文件失败：{}（{error}）", change.relative),
                    )
                })
        } else {
            let Some(plan) = change.plan.clone() else {
                return Err(HostError::new(
                    "E_V5_FILE_IO",
                    format!("缺少新建文件计划：{}", change.relative),
                ));
            };
            let (plan, created_dirs) =
                ensure_new_file_dirs(&workspace_root, plan, &change.relative)?;
            match write_new_file(&plan, &change.output) {
                Ok(()) => Ok((plan.absolute, created_dirs)),
                Err(error) => {
                    cleanup_created_dirs(&created_dirs);
                    Err(error)
                }
            }
        };
        match result {
            Ok((absolute, created_dirs)) => written.push(WrittenRecord {
                change_index: index,
                absolute,
                created_dirs,
            }),
            Err(error) => {
                for record in written.iter().rev() {
                    let previous = &prepared[record.change_index];
                    if previous.existing {
                        if let Some(raw) = &previous.previous_raw {
                            let _ = hostfs::atomic_write(&record.absolute, raw);
                        }
                    } else {
                        let _ = fs::remove_file(&record.absolute);
                        cleanup_created_dirs(&record.created_dirs);
                    }
                }
                return Err(error);
            }
        }
    }

    let total_bytes = prepared.iter().map(|change| change.size).sum();
    let applied = prepared
        .iter()
        .enumerate()
        .map(|(index, change)| AppliedChange {
            path: change.relative.clone(),
            action: change.action.clone(),
            version: change.version.clone(),
            size: change.size,
            snapshot: snapshots.get(index).cloned().flatten(),
        })
        .collect();
    drop(locks);
    Ok(ApplyOutcome {
        applied,
        total_bytes,
    })
}

pub fn undo_file(
    state: &V5State,
    workspace: &Workspace,
    scope_id: &str,
    path: &str,
) -> Result<SourceFile, HostError> {
    let (_, scope) = workspace.find_scope(scope_id).ok_or_else(|| {
        HostError::new(
            "E_V5_SCOPE_NOT_FOUND",
            format!("测试作用域 {scope_id} 不在当前工作区模型中，请重新扫描。"),
        )
    })?;
    let mut resolved = resolve(workspace, scope, path)?;
    let _lock = state.lock(
        &file_lock_name(&workspace.id, &resolved.relative),
        FILE_LOCK_TIMEOUT,
    )?;
    resolved = resolve(workspace, scope, path)?;
    if !resolved.writable {
        return Err(HostError::new(
            "E_V5_FILE_READ_ONLY",
            resolved
                .read_only_reason
                .unwrap_or_else(|| "该文件当前只读。".to_string()),
        ));
    }
    let Some(backup) = latest_snapshot(state, &workspace.id, &resolved.relative)? else {
        return Err(HostError::new(
            "E_V5_NO_SNAPSHOT",
            format!("没有可撤销的保存快照：{}", resolved.relative),
        ));
    };
    let raw = fs::read(&backup).map_err(|error| {
        HostError::new(
            "E_V5_FILE_IO",
            format!("读取撤销快照失败：{}（{error}）", backup.display()),
        )
    })?;
    hostfs::atomic_write(&resolved.absolute, &raw).map_err(|error| {
        HostError::new(
            "E_V5_FILE_IO",
            format!("恢复撤销快照失败：{}（{error}）", resolved.relative),
        )
    })?;
    let _ = fs::remove_file(&backup);
    decode_source(&resolved, &raw, true, None)
}

pub fn list_snapshots(
    state: &V5State,
    workspace: &Workspace,
    scope_id: &str,
    path: &str,
) -> Result<Vec<SnapshotEntry>, HostError> {
    let (_, scope) = workspace.find_scope(scope_id).ok_or_else(|| {
        HostError::new(
            "E_V5_SCOPE_NOT_FOUND",
            format!("测试作用域 {scope_id} 不在当前工作区模型中，请重新扫描。"),
        )
    })?;
    let resolved = resolve(workspace, scope, path)?;
    let directory = snapshot_dir(state, &workspace.id, &resolved.relative);
    if !directory.is_dir() {
        return Ok(Vec::new());
    }
    let mut files = snapshot_files(&directory);
    files.reverse();
    let mut entries = Vec::new();
    for file in files {
        let Ok(metadata) = fs::metadata(&file) else {
            continue;
        };
        let Some(id) = file.file_name().map(|value| value.to_string_lossy().into_owned())
        else {
            continue;
        };
        let saved_at = metadata
            .modified()
            .ok()
            .and_then(|value| value.duration_since(std::time::UNIX_EPOCH).ok())
            .map(|value| iso8601_from_unix(value.as_secs()))
            .unwrap_or_else(|| "1970-01-01T00:00:00Z".into());
        entries.push(SnapshotEntry {
            id,
            saved_at,
            size: metadata.len(),
        });
    }
    Ok(entries)
}

pub fn restore_snapshot(
    state: &V5State,
    workspace: &Workspace,
    scope_id: &str,
    path: &str,
    snapshot_id: &str,
) -> Result<SourceFile, HostError> {
    let (_, scope) = workspace.find_scope(scope_id).ok_or_else(|| {
        HostError::new(
            "E_V5_SCOPE_NOT_FOUND",
            format!("测试作用域 {scope_id} 不在当前工作区模型中，请重新扫描。"),
        )
    })?;
    let mut resolved = resolve(workspace, scope, path)?;
    let _lock = state.lock(
        &file_lock_name(&workspace.id, &resolved.relative),
        FILE_LOCK_TIMEOUT,
    )?;
    resolved = resolve(workspace, scope, path)?;
    if !resolved.writable {
        return Err(HostError::new(
            "E_V5_FILE_READ_ONLY",
            resolved
                .read_only_reason
                .unwrap_or_else(|| "该文件当前只读。".to_string()),
        ));
    }
    let snapshot_path = Path::new(snapshot_id);
    if snapshot_path.components().count() != 1
        || snapshot_path
            .extension()
            .map(|value| value != "bak")
            .unwrap_or(true)
    {
        return Err(HostError::new(
            "E_V5_NO_SNAPSHOT",
            format!("无效的保存快照：{snapshot_id}"),
        ));
    }
    let directory = snapshot_dir(state, &workspace.id, &resolved.relative);
    let backup = directory.join(snapshot_path);
    if !backup.is_file() {
        return Err(HostError::new(
            "E_V5_NO_SNAPSHOT",
            format!("保存快照不存在：{snapshot_id}"),
        ));
    }
    let raw = fs::read(&backup).map_err(|error| {
        HostError::new(
            "E_V5_FILE_IO",
            format!("读取历史快照失败：{}（{error}）", snapshot_id),
        )
    })?;
    if let Ok(current) = fs::read(&resolved.absolute) {
        let _ = snapshot(state, &workspace.id, &resolved.relative, &current);
    }
    hostfs::atomic_write(&resolved.absolute, &raw).map_err(|error| {
        HostError::new(
            "E_V5_FILE_IO",
            format!("恢复历史快照失败：{}（{error}）", resolved.relative),
        )
    })?;
    decode_source(&resolved, &raw, true, None)
}

pub(crate) fn resolve_read(
    workspace: &Workspace,
    scope_id: &str,
    path: &str,
) -> Result<(PathBuf, String), HostError> {
    let (_, scope) = workspace.find_scope(scope_id).ok_or_else(|| {
        HostError::new(
            "E_V5_SCOPE_NOT_FOUND",
            format!("测试作用域 {scope_id} 不在当前工作区模型中，请重新扫描。"),
        )
    })?;
    let resolved = resolve(workspace, scope, path)?;
    Ok((resolved.absolute, resolved.relative))
}

/// Resolve a path for draft storage without reading its bytes. Returns the
/// canonical relative path, current write permission and the read-only reason.
pub(crate) fn write_state(
    workspace: &Workspace,
    scope_id: &str,
    path: &str,
) -> Result<(String, bool, Option<String>), HostError> {
    let (_, scope) = workspace.find_scope(scope_id).ok_or_else(|| {
        HostError::new(
            "E_V5_SCOPE_NOT_FOUND",
            format!("测试作用域 {scope_id} 不在当前工作区模型中，请重新扫描。"),
        )
    })?;
    let resolved = resolve(workspace, scope, path)?;
    Ok((resolved.relative, resolved.writable, resolved.read_only_reason))
}

fn snapshot(
    state: &V5State,
    workspace_id: &str,
    relative: &str,
    raw: &[u8],
) -> Result<PathBuf, HostError> {
    let directory = snapshot_dir(state, workspace_id, relative);
    fs::create_dir_all(&directory).map_err(|error| {
        HostError::new(
            "E_V5_STATE",
            format!("无法创建编辑快照目录：{error}"),
        )
    })?;
    let stamp = now_stamp_micros();
    let mut candidate = directory.join(format!("{stamp}.bak"));
    let mut suffix = 1;
    while candidate.exists() {
        candidate = directory.join(format!("{stamp}-{suffix}.bak"));
        suffix += 1;
    }
    fs::write(&candidate, raw).map_err(|error| {
        HostError::new(
            "E_V5_FILE_IO",
            format!("写入编辑快照失败：{error}"),
        )
    })?;
    prune_snapshots(&directory);
    Ok(candidate)
}

fn latest_snapshot(
    state: &V5State,
    workspace_id: &str,
    relative: &str,
) -> Result<Option<PathBuf>, HostError> {
    let directory = snapshot_dir(state, workspace_id, relative);
    if !directory.is_dir() {
        return Ok(None);
    }
    let mut files = Vec::new();
    let entries = fs::read_dir(&directory).map_err(|error| {
        HostError::new(
            "E_V5_STATE",
            format!("无法读取编辑快照目录：{error}"),
        )
    })?;
    for entry in entries.filter_map(Result::ok) {
        let path = entry.path();
        if path
            .extension()
            .map(|value| value == "bak")
            .unwrap_or(false)
        {
            files.push(path);
        }
    }
    files.sort();
    Ok(files.pop())
}

fn prune_snapshots(directory: &Path) {
    let Ok(entries) = fs::read_dir(directory) else {
        return;
    };
    let mut files: Vec<PathBuf> = entries
        .filter_map(Result::ok)
        .map(|entry| entry.path())
        .filter(|path| {
            path.extension()
                .map(|value| value == "bak")
                .unwrap_or(false)
        })
        .collect();
    files.sort();
    if files.len() <= SNAPSHOT_KEEP {
        return;
    }
    let excess = files.len().saturating_sub(SNAPSHOT_KEEP);
    for path in files.into_iter().take(excess) {
        let _ = fs::remove_file(path);
    }
}

fn snapshot_files(directory: &Path) -> Vec<PathBuf> {
    let Ok(entries) = fs::read_dir(directory) else {
        return Vec::new();
    };
    let mut files: Vec<PathBuf> = entries
        .filter_map(Result::ok)
        .map(|entry| entry.path())
        .filter(|path| {
            path.extension()
                .map(|value| value == "bak")
                .unwrap_or(false)
        })
        .collect();
    files.sort();
    files
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::v5::model::{
        Component, GitKind, ItemStatus, Role, TestScope, Workspace, SCANNER_VERSION,
    };
    use serde_json::Value;
    use std::sync::atomic::{AtomicU64, Ordering};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_dir(label: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!(
            "autotest-v5-file-{label}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::SeqCst)
        ));
        fs::create_dir_all(&path).expect("temp dir");
        path
    }

    fn write_bytes(root: &Path, relative: &str, bytes: &[u8]) {
        let path = root.join(relative);
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent).expect("parent");
        }
        fs::write(path, bytes).expect("write");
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
    fn read_write_conflict_undo_preserves_bom_and_crlf() {
        let root = temp_dir("project");
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        state.ensure().expect("state");
        let workspace = fixture(&root);
        let original = b"\xef\xbb\xbfdef test_old():\r\n    assert True\r\n";
        write_bytes(&root, "tests/test_a.py", original);
        let read = read_file(&workspace, "scope-test", "tests/test_a.py").expect("read");
        assert_eq!(read.text, "def test_old():\n    assert True\n");
        assert_eq!(read.eol, "crlf");
        assert!(read.bom);
        assert!(read.writable);
        assert_eq!(read.version, textio::text_version(&read.text));

        let next = write_file(
            &state,
            &workspace,
            "scope-test",
            "tests/test_a.py",
            "def test_new():\n    assert 2 == 2\n",
            Some(&read.version),
        )
        .expect("write");
        assert_eq!(next.text, "def test_new():\n    assert 2 == 2\n");
        assert_eq!(next.eol, "crlf");
        assert!(next.bom);
        let raw = fs::read(root.join("tests/test_a.py")).expect("raw");
        assert!(raw.starts_with(textio::UTF8_BOM));
        assert!(raw.windows(2).any(|pair| pair == b"\r\n"));

        let stale = write_file(
            &state,
            &workspace,
            "scope-test",
            "tests/test_a.py",
            "def test_stale():\n",
            Some(&read.version),
        )
        .expect_err("conflict");
        assert_eq!(stale.code, "E_V5_FILE_CONFLICT");

        let restored = undo_file(&state, &workspace, "scope-test", "tests/test_a.py")
            .expect("undo");
        assert_eq!(restored.text, "def test_old():\n    assert True\n");
        assert_eq!(restored.eol, "crlf");
        assert!(restored.bom);
        let raw = fs::read(root.join("tests/test_a.py")).expect("raw");
        assert_eq!(raw, original);
        let missing = undo_file(&state, &workspace, "scope-test", "tests/test_a.py")
            .expect_err("no snapshot");
        assert_eq!(missing.code, "E_V5_NO_SNAPSHOT");
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn snapshot_history_lists_and_restores_an_older_save() {
        let root = temp_dir("history");
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        state.ensure().expect("state");
        let workspace = fixture(&root);
        write_bytes(&root, "tests/test_a.py", b"def test_v1():\n    pass\n");
        let v1 = read_file(&workspace, "scope-test", "tests/test_a.py").expect("read v1");
        let v2 = write_file(
            &state,
            &workspace,
            "scope-test",
            "tests/test_a.py",
            "def test_v2():\n    pass\n",
            Some(&v1.version),
        )
        .expect("write v2");
        let v3 = write_file(
            &state,
            &workspace,
            "scope-test",
            "tests/test_a.py",
            "def test_v3():\n    pass\n",
            Some(&v2.version),
        )
        .expect("write v3");
        assert_eq!(v3.text, "def test_v3():\n    pass\n");

        let history = list_snapshots(&state, &workspace, "scope-test", "tests/test_a.py")
            .expect("history");
        assert_eq!(history.len(), 2);
        assert!(history[0].saved_at.ends_with('Z'));
        assert!(history[0].size > 0);

        let restored = restore_snapshot(
            &state,
            &workspace,
            "scope-test",
            "tests/test_a.py",
            &history[1].id,
        )
        .expect("restore v1");
        assert_eq!(restored.text, "def test_v1():\n    pass\n");
        assert_eq!(
            fs::read_to_string(root.join("tests/test_a.py")).expect("read restored"),
            "def test_v1():\n    pass\n"
        );
        let after =
            list_snapshots(&state, &workspace, "scope-test", "tests/test_a.py").expect("after");
        assert_eq!(after.len(), 3);
        let invalid = restore_snapshot(
            &state,
            &workspace,
            "scope-test",
            "tests/test_a.py",
            "../outside.bak",
        )
        .expect_err("invalid snapshot");
        assert_eq!(invalid.code, "E_V5_NO_SNAPSHOT");
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn reads_are_contained_and_code_writes_fail_closed() {
        let root = temp_dir("readonly");
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        state.ensure().expect("state");
        let workspace = fixture(&root);
        write_bytes(&root, "src/app.py", b"print('business')\n");
        write_bytes(&root, "tests/test_a.py", b"def test_a():\n    pass\n");

        let outside = read_file(&workspace, "scope-test", "../outside.py").expect_err("outside");
        assert_eq!(outside.code, "E_V5_FILE_OUTSIDE");
        let forbidden =
            read_file(&workspace, "scope-test", ".git/config").expect_err("forbidden");
        assert_eq!(forbidden.code, "E_V5_FILE_FORBIDDEN");
        let missing =
            read_file(&workspace, "scope-test", "tests/missing.py").expect_err("missing");
        assert_eq!(missing.code, "E_V5_FILE_NOT_FOUND");

        let source = read_file(&workspace, "scope-test", "src/app.py").expect("source");
        assert!(!source.writable);
        assert!(source
            .read_only_reason
            .as_deref()
            .unwrap_or("")
            .contains("可编辑"));
        let denied = write_file(
            &state,
            &workspace,
            "scope-test",
            "src/app.py",
            "changed\n",
            Some(&source.version),
        )
        .expect_err("denied");
        assert_eq!(denied.code, "E_V5_FILE_READ_ONLY");
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn create_file_creates_missing_directories_level_by_level() {
        let root = temp_dir("create");
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        state.ensure().expect("state");
        let workspace = fixture(&root);
        write_bytes(&root, "tests/.keep", b"");
        write_bytes(&root, "src/.keep", b"");

        let created = create_file(
            &state,
            &workspace,
            "scope-test",
            "tests/new_case.py",
            "def test_new():\n    pass\n",
        )
        .expect("create");
        assert_eq!(created.path, "tests/new_case.py");
        assert!(created.writable);
        assert_eq!(
            fs::read_to_string(root.join("tests/new_case.py")).expect("read"),
            "def test_new():\n    pass\n"
        );
        let exists = create_file(
            &state,
            &workspace,
            "scope-test",
            "tests/new_case.py",
            "overwrite\n",
        )
        .expect_err("exists");
        assert_eq!(exists.code, "E_V5_FILE_EXISTS");

        let nested = create_file(
            &state,
            &workspace,
            "scope-test",
            "tests/smoke/deep/new.py",
            "pass\n",
        )
        .expect("nested dirs created");
        assert_eq!(nested.path, "tests/smoke/deep/new.py");
        assert!(root.join("tests/smoke/deep/new.py").is_file());
        // Missing data root is also created under the writable roots.
        let data = create_file(&state, &workspace, "scope-test", "data/sub/rows.yaml", "a: []\n")
            .expect("data root created");
        assert_eq!(data.path, "data/sub/rows.yaml");
        assert!(root.join("data/sub/rows.yaml").is_file());

        write_bytes(&root, "tests/blocker", b"file");
        let parent_file = create_file(
            &state,
            &workspace,
            "scope-test",
            "tests/blocker/new.py",
            "pass\n",
        )
        .expect_err("parent is a file");
        assert_eq!(parent_file.code, "E_V5_FILE_PARENT_MISSING");

        let read_only = create_file(
            &state,
            &workspace,
            "scope-test",
            "src/new.py",
            "pass\n",
        )
        .expect_err("read only");
        assert_eq!(read_only.code, "E_V5_FILE_READ_ONLY");
        let outside = create_file(
            &state,
            &workspace,
            "scope-test",
            "../outside.py",
            "pass\n",
        )
        .expect_err("outside");
        assert_eq!(outside.code, "E_V5_FILE_OUTSIDE");
        let forbidden = create_file(
            &state,
            &workspace,
            "scope-test",
            "tests/__pycache__/new.py",
            "pass\n",
        )
        .expect_err("forbidden");
        assert_eq!(forbidden.code, "E_V5_FILE_FORBIDDEN");
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn config_files_require_explicit_permission() {
        let root = temp_dir("config");
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        state.ensure().expect("state");
        let workspace = fixture(&root);
        write_bytes(&root, "tests/pytest.ini", b"[pytest]\n");
        write_bytes(&root, "tests/conftest.py", b"# conftest\n");

        let source = read_file(&workspace, "scope-test", "tests/pytest.ini").expect("read");
        assert!(!source.writable);
        assert!(source
            .read_only_reason
            .as_deref()
            .unwrap_or("")
            .contains("配置"));
        let denied = write_file(
            &state,
            &workspace,
            "scope-test",
            "tests/pytest.ini",
            "[pytest]\naddopts = -q\n",
            Some(&source.version),
        )
        .expect_err("config write denied");
        assert_eq!(denied.code, "E_V5_FILE_READ_ONLY");

        let change = FileChange {
            path: "tests/pytest.ini".into(),
            action: Some("replace".into()),
            content: "[pytest]\naddopts = -q\n".into(),
            expected_version: Some(source.version.clone()),
        };
        let denied_batch = apply_changes(
            &state,
            &workspace,
            "scope-test",
            &[change.clone()],
            &ApplyOptions::default(),
        )
        .expect_err("config batch denied");
        assert_eq!(denied_batch.code, "E_V5_FILE_READ_ONLY");
        let allowed = apply_changes(
            &state,
            &workspace,
            "scope-test",
            &[change],
            &ApplyOptions {
                allow_config_edits: true,
            },
        )
        .expect("config batch allowed");
        assert_eq!(allowed.applied.len(), 1);
        assert!(allowed.applied[0].snapshot.is_some());
        assert_eq!(
            fs::read_to_string(root.join("tests/pytest.ini")).expect("read"),
            "[pytest]\naddopts = -q\n"
        );

        let new_config = FileChange {
            path: "tests/tox.ini".into(),
            action: Some("create".into()),
            content: "# created\n".into(),
            expected_version: None,
        };
        let denied_create = apply_changes(
            &state,
            &workspace,
            "scope-test",
            &[new_config.clone()],
            &ApplyOptions::default(),
        )
        .expect_err("new config denied");
        assert_eq!(denied_create.code, "E_V5_FILE_READ_ONLY");
        assert!(!root.join("tests/tox.ini").exists());
        apply_changes(
            &state,
            &workspace,
            "scope-test",
            &[new_config],
            &ApplyOptions {
                allow_config_edits: true,
            },
        )
        .expect("new config allowed");
        assert_eq!(
            fs::read_to_string(root.join("tests/tox.ini")).expect("read"),
            "# created\n"
        );
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn apply_changes_creates_and_replaces_atomically_with_snapshots() {
        let root = temp_dir("apply");
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        state.ensure().expect("state");
        let workspace = fixture(&root);
        write_bytes(&root, "tests/test_a.py", b"def test_a():\n    assert True\n");
        let before = read_file(&workspace, "scope-test", "tests/test_a.py").expect("read");

        let changes = vec![
            FileChange {
                path: "tests/new/deep/test_b.py".into(),
                action: Some("create".into()),
                content: "def test_b():\n    pass\n".into(),
                expected_version: None,
            },
            FileChange {
                path: "tests/test_a.py".into(),
                action: Some("replace".into()),
                content: "def test_a():\n    assert 2 == 2\n".into(),
                expected_version: Some(before.version.clone()),
            },
            FileChange {
                path: "data/rows.yaml".into(),
                action: None,
                content: "\"group\":\n  - value: \"1\"\n".into(),
                expected_version: None,
            },
        ];
        let outcome = apply_changes(
            &state,
            &workspace,
            "scope-test",
            &changes,
            &ApplyOptions::default(),
        )
        .expect("apply");
        assert_eq!(outcome.applied.len(), 3);
        let paths: Vec<&str> = outcome
            .applied
            .iter()
            .map(|item| item.path.as_str())
            .collect();
        assert_eq!(
            paths,
            vec![
                "data/rows.yaml",
                "tests/new/deep/test_b.py",
                "tests/test_a.py"
            ]
        );
        assert_eq!(outcome.applied[0].action, "create");
        assert!(outcome.applied[0].snapshot.is_none());
        assert_eq!(outcome.applied[2].action, "replace");
        assert!(outcome.applied[2].snapshot.is_some());
        assert_eq!(
            outcome.applied[2].version,
            textio::text_version("def test_a():\n    assert 2 == 2\n")
        );
        assert_eq!(
            outcome.total_bytes,
            outcome.applied.iter().map(|item| item.size).sum::<u64>()
        );
        assert_eq!(
            fs::read_to_string(root.join("tests/test_a.py")).expect("read"),
            "def test_a():\n    assert 2 == 2\n"
        );
        assert_eq!(
            fs::read_to_string(root.join("tests/new/deep/test_b.py")).expect("read"),
            "def test_b():\n    pass\n"
        );
        assert_eq!(
            fs::read_to_string(root.join("data/rows.yaml")).expect("read"),
            "\"group\":\n  - value: \"1\"\n"
        );
        let history = list_snapshots(&state, &workspace, "scope-test", "tests/test_a.py")
            .expect("history");
        assert_eq!(history.len(), 1);

        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn apply_changes_rejects_conflicts_duplicates_and_invalid_requests() {
        let root = temp_dir("apply-errors");
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        state.ensure().expect("state");
        let workspace = fixture(&root);
        write_bytes(&root, "tests/test_a.py", b"def test_a():\n    pass\n");
        let current = read_file(&workspace, "scope-test", "tests/test_a.py").expect("read");

        let conflict = apply_changes(
            &state,
            &workspace,
            "scope-test",
            &[FileChange {
                path: "tests/test_a.py".into(),
                action: Some("replace".into()),
                content: "changed\n".into(),
                expected_version: Some("stale-version".into()),
            }],
            &ApplyOptions::default(),
        )
        .expect_err("conflict");
        assert_eq!(conflict.code, "E_V5_FILE_CONFLICT");
        assert_eq!(
            conflict
                .data
                .as_ref()
                .and_then(|value| value.get("currentVersion"))
                .and_then(Value::as_str),
            Some(current.version.as_str())
        );

        let exists = apply_changes(
            &state,
            &workspace,
            "scope-test",
            &[FileChange {
                path: "tests/test_a.py".into(),
                action: Some("create".into()),
                content: "x\n".into(),
                expected_version: None,
            }],
            &ApplyOptions::default(),
        )
        .expect_err("exists");
        assert_eq!(exists.code, "E_V5_FILE_EXISTS");

        let missing = apply_changes(
            &state,
            &workspace,
            "scope-test",
            &[FileChange {
                path: "tests/missing.py".into(),
                action: Some("replace".into()),
                content: "x\n".into(),
                expected_version: None,
            }],
            &ApplyOptions::default(),
        )
        .expect_err("missing");
        assert_eq!(missing.code, "E_V5_FILE_NOT_FOUND");

        let duplicate = apply_changes(
            &state,
            &workspace,
            "scope-test",
            &[
                FileChange {
                    path: "tests/dup.py".into(),
                    action: Some("create".into()),
                    content: "a\n".into(),
                    expected_version: None,
                },
                FileChange {
                    path: "tests/./dup.py".into(),
                    action: Some("create".into()),
                    content: "b\n".into(),
                    expected_version: None,
                },
            ],
            &ApplyOptions::default(),
        )
        .expect_err("duplicate");
        assert_eq!(duplicate.code, "E_V5_FILE_DUPLICATE");

        let create_with_version = apply_changes(
            &state,
            &workspace,
            "scope-test",
            &[FileChange {
                path: "tests/fresh.py".into(),
                action: Some("create".into()),
                content: "a\n".into(),
                expected_version: Some("v".into()),
            }],
            &ApplyOptions::default(),
        )
        .expect_err("create with version");
        assert_eq!(create_with_version.code, "E_V5_FILE_CONFLICT");

        let outside = apply_changes(
            &state,
            &workspace,
            "scope-test",
            &[FileChange {
                path: "../outside.py".into(),
                action: None,
                content: "a\n".into(),
                expected_version: None,
            }],
            &ApplyOptions::default(),
        )
        .expect_err("outside");
        assert_eq!(outside.code, "E_V5_FILE_OUTSIDE");

        let read_only = apply_changes(
            &state,
            &workspace,
            "scope-test",
            &[FileChange {
                path: "src/app.py".into(),
                action: Some("create".into()),
                content: "a\n".into(),
                expected_version: None,
            }],
            &ApplyOptions::default(),
        )
        .expect_err("read only");
        assert_eq!(read_only.code, "E_V5_FILE_READ_ONLY");

        let binary = apply_changes(
            &state,
            &workspace,
            "scope-test",
            &[FileChange {
                path: "tests/nul.py".into(),
                action: Some("create".into()),
                content: "a\0b".into(),
                expected_version: None,
            }],
            &ApplyOptions::default(),
        )
        .expect_err("nul");
        assert_eq!(binary.code, "E_V5_FILE_BINARY");

        let too_many: Vec<FileChange> = (0..MAX_APPLY_CHANGES + 1)
            .map(|index| FileChange {
                path: format!("tests/many_{index}.py"),
                action: Some("create".into()),
                content: "pass\n".into(),
                expected_version: None,
            })
            .collect();
        let limit = apply_changes(
            &state,
            &workspace,
            "scope-test",
            &too_many,
            &ApplyOptions::default(),
        )
        .expect_err("limit");
        assert_eq!(limit.code, "E_V5_APPLY_LIMIT");

        let unknown_action = apply_changes(
            &state,
            &workspace,
            "scope-test",
            &[FileChange {
                path: "tests/action.py".into(),
                action: Some("delete".into()),
                content: "x\n".into(),
                expected_version: None,
            }],
            &ApplyOptions::default(),
        )
        .expect_err("action");
        assert_eq!(unknown_action.code, "E_INVALID_PARAMS");

        // Failed batches leave the tree untouched.
        assert_eq!(
            fs::read_to_string(root.join("tests/test_a.py")).expect("read"),
            "def test_a():\n    pass\n"
        );
        assert!(!root.join("tests/dup.py").exists());
        assert!(!root.join("tests/many_0.py").exists());
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[cfg(windows)]
    #[test]
    fn apply_changes_rolls_back_already_written_files_on_failure() {
        let root = temp_dir("apply-rollback");
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        state.ensure().expect("state");
        let workspace = fixture(&root);
        write_bytes(&root, "tests/test_a.py", b"def test_a():\n    pass\n");
        write_bytes(&root, "tests/test_b.py", b"def test_b():\n    pass\n");
        let mut permissions = fs::metadata(root.join("tests/test_b.py"))
            .expect("metadata")
            .permissions();
        permissions.set_readonly(true);
        fs::set_permissions(root.join("tests/test_b.py"), permissions).expect("readonly");

        let error = apply_changes(
            &state,
            &workspace,
            "scope-test",
            &[
                FileChange {
                    path: "tests/test_a.py".into(),
                    action: Some("replace".into()),
                    content: "def test_a():\n    assert False\n".into(),
                    expected_version: None,
                },
                FileChange {
                    path: "tests/test_b.py".into(),
                    action: Some("replace".into()),
                    content: "def test_b():\n    assert False\n".into(),
                    expected_version: None,
                },
                FileChange {
                    path: "tests/new/test_c.py".into(),
                    action: Some("create".into()),
                    content: "def test_c():\n    pass\n".into(),
                    expected_version: None,
                },
            ],
            &ApplyOptions::default(),
        )
        .expect_err("second write fails");
        assert_eq!(error.code, "E_V5_FILE_IO");
        // The first replace was rolled back; the later new file was never written.
        assert_eq!(
            fs::read_to_string(root.join("tests/test_a.py")).expect("read a"),
            "def test_a():\n    pass\n"
        );
        assert!(!root.join("tests/new/test_c.py").exists());

        let mut permissions = fs::metadata(root.join("tests/test_b.py"))
            .expect("metadata")
            .permissions();
        permissions.set_readonly(false);
        let _ = fs::set_permissions(root.join("tests/test_b.py"), permissions);
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn symlinked_directories_cannot_escape_the_workspace() {
        let root = temp_dir("symlink-root");
        let outside = temp_dir("symlink-outside");
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        state.ensure().expect("state");
        let workspace = fixture(&root);
        write_bytes(&root, "tests/.keep", b"");

        let link = root.join("tests/link");
        #[cfg(windows)]
        let created = std::os::windows::fs::symlink_dir(&outside, &link).is_ok();
        #[cfg(not(windows))]
        let created = std::os::unix::fs::symlink(&outside, &link).is_ok();
        if !created {
            // Symlink creation is privilege-gated on Windows; skip quietly.
            let _ = fs::remove_dir_all(&root);
            let _ = fs::remove_dir_all(&outside);
            let _ = fs::remove_dir_all(&state_root);
            return;
        }
        let error = create_file(
            &state,
            &workspace,
            "scope-test",
            "tests/link/escaped.py",
            "pass\n",
        )
        .expect_err("symlink escape");
        assert_eq!(error.code, "E_V5_FILE_OUTSIDE");
        assert!(!outside.join("escaped.py").exists());
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&outside);
        let _ = fs::remove_dir_all(&state_root);
    }
}

fn snapshot_dir(state: &V5State, workspace_id: &str, relative: &str) -> PathBuf {
    let mut hasher = Sha256::new();
    hasher.update(workspace_id.as_bytes());
    hasher.update([0]);
    hasher.update(relative.as_bytes());
    let digest = format!("{:x}", hasher.finalize());
    state
        .workspace_dir(workspace_id)
        .join("edits")
        .join(&digest[..32])
}

fn file_lock_name(workspace_id: &str, relative: &str) -> String {
    let mut hasher = Sha256::new();
    hasher.update(workspace_id.as_bytes());
    hasher.update([0]);
    hasher.update(relative.as_bytes());
    let digest = format!("{:x}", hasher.finalize());
    format!("v5-file-{}", &digest[..32])
}
