//! Read-only file discovery for V5 workspaces.
//!
//! Discovery is Git-aware: tracked + untracked files from `git ls-files`
//! (respecting ignore rules) plus nested repositories. Without Git it falls
//! back to a bounded directory walk. Nothing here executes project code and no
//! symlink or excluded directory is traversed.

use std::collections::BTreeSet;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

use crate::error::HostError;
use super::model::{GitKind, WorkspaceWarning};
use super::scan_control::ScanControl;

pub const DEFAULT_MAX_FILES: usize = 50_000;
pub const DEFAULT_MAX_DIRS: usize = 30_000;
pub const DEFAULT_MAX_DEPTH: usize = 24;

/// Directory names that are never part of a workspace scan. Name comparison is
/// case-insensitive because this list also applies on Windows and macOS.
pub const EXCLUDED_DIRS: &[&str] = &[
    ".git",
    ".autotest",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    ".nox",
    ".cache",
    "node_modules",
    "dist",
    "build",
    "target",
    "vendor",
    ".next",
    ".nuxt",
    ".output",
    ".svelte-kit",
    ".turbo",
    ".parcel-cache",
    "coverage",
    "out",
    "bin",
    "obj",
];

#[derive(Debug, Clone, Default)]
pub struct FileEnumeration {
    /// Workspace-relative POSIX paths, sorted and de-duplicated.
    pub files: Vec<String>,
    pub dirs: usize,
    pub truncated: bool,
    pub warnings: Vec<WorkspaceWarning>,
    pub git_root: Option<PathBuf>,
    pub git_kind: GitKind,
    /// All repository roots found at/under the scan root, including the top
    /// repository when it is the scan root itself.
    pub git_repos: Vec<(PathBuf, GitKind)>,
}

#[derive(Debug, Clone, Copy)]
pub struct Limits {
    pub max_files: usize,
    pub max_dirs: usize,
    pub max_depth: usize,
}

impl Default for Limits {
    fn default() -> Self {
        Self {
            max_files: DEFAULT_MAX_FILES,
            max_dirs: DEFAULT_MAX_DIRS,
            max_depth: DEFAULT_MAX_DEPTH,
        }
    }
}

/// Find the nearest repository at or above `start`.
pub fn find_git_repo(start: &Path) -> Option<(PathBuf, GitKind)> {
    let mut current = Some(start);
    while let Some(directory) = current {
        let marker = directory.join(".git");
        if let Ok(metadata) = fs::metadata(&marker) {
            let kind = if metadata.is_dir() {
                GitKind::Directory
            } else {
                GitKind::File
            };
            return Some((normalize_absolute(directory), kind));
        }
        current = directory.parent();
    }
    None
}

/// Enumerate workspace files according to the V5 discovery rules.
pub fn enumerate(
    root: &Path,
    ignored_dirs: &[String],
    limits: Limits,
) -> Result<FileEnumeration, HostError> {
    enumerate_with_control(root, ignored_dirs, limits, None)
}

/// Enumerate with cooperative cancellation and deadline checks.
pub fn enumerate_with_control(
    root: &Path,
    ignored_dirs: &[String],
    limits: Limits,
    control: Option<&ScanControl>,
) -> Result<FileEnumeration, HostError> {
    let root = root
        .canonicalize()
        .map(normalize_absolute_path)
        .map_err(|error| {
            HostError::new(
                "E_V5_ROOT",
                format!("工作区目录无法读取（{}）：{error}", root.display()),
            )
        })?;
    if !root.is_dir() {
        return Err(HostError::new(
            "E_V5_ROOT",
            format!("工作区路径不是目录：{}", root.display()),
        ));
    }
    check_control(control)?;

    let top_repo = find_git_repo(&root);
    let mut result = FileEnumeration {
        git_root: top_repo.as_ref().map(|(path, _)| path.clone()),
        git_kind: top_repo.as_ref().map(|(_, kind)| *kind).unwrap_or(GitKind::None),
        git_repos: top_repo
            .iter()
            .map(|(path, kind)| (path.clone(), *kind))
            .collect(),
        ..Default::default()
    };

    let mut files: BTreeSet<String> = BTreeSet::new();
    let top_root = top_repo.as_ref().map(|(path, _)| path.as_path());

    // A walk is always needed to find nested worktrees/submodules. When there
    // is no top repository it also supplies the candidate file set.
    let collect_walk_files = top_root.is_none();
    let walk = walk_tree(
        &root,
        ignored_dirs,
        limits,
        collect_walk_files,
        top_root,
        control,
    )?;
    result.dirs = walk.dirs;
    result.truncated = walk.truncated;
    result.warnings.extend(walk.warnings);
    for repo in &walk.nested_repos {
        if !result
            .git_repos
            .iter()
            .any(|(path, _)| same_path(path, repo))
        {
            result
                .git_repos
                .push((repo.clone(), repo_kind(repo).unwrap_or(GitKind::Directory)));
        }
    }

    if collect_walk_files {
        files.extend(walk.files.iter().cloned());
    } else if let Some(top) = top_root {
        check_control(control)?;
        match git_files_under(&root, top) {
            Ok(found) => files.extend(found),
            Err(error) => {
                result.warnings.push(WorkspaceWarning {
                    code: "git_fallback".into(),
                    message: format!(
                        "git ls-files 不可用（{error}），改用有界目录遍历；忽略规则可能不完整。"
                    ),
                    path: None,
                });
                let fallback = walk_tree(&root, ignored_dirs, limits, true, top_root, control)?;
                result.dirs = result.dirs.max(fallback.dirs);
                result.truncated |= fallback.truncated;
                result.warnings.extend(fallback.warnings);
                files.extend(fallback.files);
            }
        }
        check_control(control)?;
    }

    // Nested repositories are enumerated through their own git: the outer
    // repository only records a gitlink, not the files inside it.
    for (repo, _) in &result.git_repos {
        check_control(control)?;
        if top_root.map(|top| same_path(top, repo)).unwrap_or(false) {
            continue;
        }
        let relative_repo = relative_dir(&root, repo);
        let nested_prefix = if relative_repo == "." {
            String::new()
        } else {
            format!("{relative_repo}/")
        };
        let displaced: Vec<String> = if nested_prefix.is_empty() {
            Vec::new()
        } else {
            let mut displaced = Vec::new();
            files.retain(|file| {
                if file.starts_with(&nested_prefix) {
                    displaced.push(file.clone());
                    false
                } else {
                    true
                }
            });
            displaced
        };
        match git_files_under(repo, repo) {
            Ok(found) => {
                for file in found {
                    let combined = join_rel(&relative_repo, &file);
                    if !path_excluded(&combined, ignored_dirs) {
                        files.insert(combined);
                    }
                }
            }
            Err(error) => {
                files.extend(displaced);
                result.warnings.push(WorkspaceWarning {
                    code: "git_submodule_fallback".into(),
                    message: format!(
                        "嵌套仓库 {} 无法用 git ls-files 枚举（{error}）；保留目录遍历结果。",
                        repo.display()
                    ),
                    path: Some(relative_repo),
                });
            }
        }
    }

    let mut final_files = BTreeSet::new();
    let mut checked = 0usize;
    for path in files {
        checked += 1;
        if checked % 512 == 0 {
            check_control(control)?;
        }
        if path.is_empty() || path_excluded(&path, ignored_dirs) {
            continue;
        }
        let absolute = root.join(&path);
        let metadata = match fs::symlink_metadata(&absolute) {
            Ok(metadata) => metadata,
            Err(_) => continue,
        };
        if metadata.file_type().is_symlink() || !metadata.is_file() {
            continue;
        }
        final_files.insert(path);
        if final_files.len() >= limits.max_files {
            result.truncated = true;
            break;
        }
    }
    result.files = final_files.into_iter().collect();
    check_control(control)?;
    Ok(result)
}

fn walk_tree(
    root: &Path,
    ignored_dirs: &[String],
    limits: Limits,
    collect_files: bool,
    top_repo: Option<&Path>,
    control: Option<&ScanControl>,
) -> Result<WalkOutcome, HostError> {
    let mut outcome = WalkOutcome::default();
    let mut stack: Vec<(PathBuf, usize)> = vec![(PathBuf::new(), 0)];

    while let Some((relative, depth)) = stack.pop() {
        check_control(control)?;
        if outcome.dirs >= limits.max_dirs {
            outcome.truncated = true;
            outcome.warnings.push(WorkspaceWarning {
                code: "dir_limit".into(),
                message: format!(
                    "目录数量超过上限 {}；结果已截断，可提高限制或缩小工作区。",
                    limits.max_dirs
                ),
                path: if relative.as_os_str().is_empty() {
                    None
                } else {
                    Some(relative_to_posix(&relative))
                },
            });
            break;
        }
        outcome.dirs += 1;
        let absolute = if relative.as_os_str().is_empty() {
            root.to_path_buf()
        } else {
            root.join(&relative)
        };

        if let Some(kind) = repo_kind(&absolute) {
            let is_top = top_repo
                .map(|top| same_path(top, &absolute))
                .unwrap_or(false);
            if !is_top {
                let normalized = normalize_absolute(&absolute);
                if !outcome
                    .nested_repos
                    .iter()
                    .any(|existing| same_path(existing, &normalized))
                {
                    outcome.nested_repos.push(normalized);
                }
                let _ = kind;
            }
        }

        let entries = match fs::read_dir(&absolute) {
            Ok(entries) => entries,
            Err(error) => {
                if !relative.as_os_str().is_empty() {
                    outcome.warnings.push(WorkspaceWarning {
                        code: "read_dir".into(),
                        message: format!("无法读取目录：{error}"),
                        path: Some(relative_to_posix(&relative)),
                    });
                }
                continue;
            }
        };
        let mut items: Vec<fs::DirEntry> = entries.filter_map(Result::ok).collect();
        items.sort_by_key(|entry| entry.file_name());

        for entry in items {
            let name = entry.file_name().to_string_lossy().into_owned();
            let child_relative = relative.join(&name);
            let child_rel = relative_to_posix(&child_relative);
            let file_type = match entry.file_type() {
                Ok(file_type) => file_type,
                Err(_) => continue,
            };
            if file_type.is_symlink() {
                continue;
            }
            if file_type.is_dir() {
                if name == ".git" || is_excluded_name(&name) {
                    continue;
                }
                if is_ignored(&child_rel, ignored_dirs) {
                    continue;
                }
                if depth >= limits.max_depth {
                    outcome.truncated = true;
                    outcome.warnings.push(WorkspaceWarning {
                        code: "depth_limit".into(),
                        message: format!(
                            "目录深度超过上限 {}；更深的目录未扫描。",
                            limits.max_depth
                        ),
                        path: Some(child_rel),
                    });
                    continue;
                }
                stack.push((child_relative, depth + 1));
            } else if file_type.is_file() {
                if collect_files && !path_excluded(&child_rel, ignored_dirs) {
                    outcome.files.insert(child_rel);
                    if outcome.files.len() >= limits.max_files {
                        outcome.truncated = true;
                        outcome.warnings.push(WorkspaceWarning {
                            code: "file_limit".into(),
                            message: format!(
                                "文件数量超过上限 {}；结果已截断。",
                                limits.max_files
                            ),
                            path: None,
                        });
                        return Ok(outcome);
                    }
                }
            }
        }
    }
    Ok(outcome)
}

fn check_control(control: Option<&ScanControl>) -> Result<(), HostError> {
    match control {
        Some(control) => control.check(),
        None => Ok(()),
    }
}

fn git_files_under(scan_root: &Path, repo_root: &Path) -> Result<Vec<String>, String> {
    let prefix = if same_path(scan_root, repo_root) {
        String::new()
    } else {
        let output = run_git(scan_root, &["rev-parse", "--show-prefix"])
            .map_err(|error| format!("git rev-parse --show-prefix: {error}"))?;
        String::from_utf8_lossy(&output).trim().replace('\\', "/")
    };

    let raw = run_git(
        scan_root,
        &[
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
            "--full-name",
        ],
    )
    .map_err(|error| format!("git ls-files: {error}"))?;
    let text = String::from_utf8_lossy(&raw);
    let mut files = Vec::new();
    for entry in text.split('\0') {
        if entry.is_empty() {
            continue;
        }
        let normalized = entry.replace('\\', "/");
        let relative = if prefix.is_empty() {
            normalized
        } else if let Some(rest) = normalized.strip_prefix(&prefix) {
            rest.to_string()
        } else {
            // A repository can report entries outside a subdirectory; V5 must
            // not silently expand the scan root.
            continue;
        };
        if !relative.is_empty() {
            files.push(relative);
        }
    }
    Ok(files)
}

fn run_git(directory: &Path, args: &[&str]) -> Result<Vec<u8>, String> {
    let output = Command::new("git")
        .arg("-C")
        .arg(directory)
        .args(args)
        .output()
        .map_err(|error| error.to_string())?;
    if !output.status.success() {
        return Err(String::from_utf8_lossy(&output.stderr).trim().to_string());
    }
    Ok(output.stdout)
}

fn repo_kind(directory: &Path) -> Option<GitKind> {
    let marker = directory.join(".git");
    let metadata = fs::symlink_metadata(marker).ok()?;
    if metadata.is_dir() {
        Some(GitKind::Directory)
    } else if metadata.is_file() {
        Some(GitKind::File)
    } else {
        None
    }
}

fn normalize_absolute(path: &Path) -> PathBuf {
    let text = path.to_string_lossy();
    if let Some(rest) = text.strip_prefix(r"\\?\") {
        return PathBuf::from(rest);
    }
    path.to_path_buf()
}

fn normalize_absolute_path(path: PathBuf) -> PathBuf {
    normalize_absolute(&path)
}

pub fn relative_to_posix(path: &Path) -> String {
    let mut parts = Vec::new();
    for component in path.components() {
        use std::path::Component;
        match component {
            Component::CurDir => {}
            Component::ParentDir => parts.push("..".to_string()),
            Component::Normal(value) => parts.push(value.to_string_lossy().into_owned()),
            Component::RootDir | Component::Prefix(_) => {}
        }
    }
    parts.join("/")
}

pub fn relative_dir(root: &Path, path: &Path) -> String {
    let root = normalize_absolute(root);
    let path = normalize_absolute(path);
    match path.strip_prefix(&root) {
        Ok(relative) => {
            let rel = relative_to_posix(relative);
            if rel.is_empty() {
                ".".into()
            } else {
                rel
            }
        }
        Err(_) => ".".into(),
    }
}

pub fn join_rel(parent: &str, child: &str) -> String {
    match (parent, child) {
        ("", _) | (".", _) => child.to_string(),
        (_, "") | (_, ".") => parent.to_string(),
        _ => format!("{parent}/{child}"),
    }
}

pub fn path_excluded(path: &str, ignored_dirs: &[String]) -> bool {
    if is_ignored(path, ignored_dirs) {
        return true;
    }
    path.split('/').any(|segment| {
        segment != "." && segment != ".." && is_excluded_name(segment)
    })
}

pub fn is_ignored(path: &str, ignored_dirs: &[String]) -> bool {
    ignored_dirs.iter().any(|ignored| {
        let ignored = ignored.trim_matches('/');
        !ignored.is_empty()
            && (path == ignored || path.starts_with(&format!("{ignored}/")))
    })
}

fn is_excluded_name(name: &str) -> bool {
    EXCLUDED_DIRS
        .iter()
        .any(|excluded| excluded.eq_ignore_ascii_case(name))
}

fn same_path(left: &Path, right: &Path) -> bool {
    let left = normalize_absolute(left);
    let right = normalize_absolute(right);
    if cfg!(windows) {
        left.to_string_lossy()
            .eq_ignore_ascii_case(&right.to_string_lossy())
    } else {
        left == right
    }
}

#[derive(Default)]
struct WalkOutcome {
    files: BTreeSet<String>,
    dirs: usize,
    truncated: bool,
    warnings: Vec<WorkspaceWarning>,
    nested_repos: Vec<PathBuf>,
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicU64, Ordering};
    use std::time::{SystemTime, UNIX_EPOCH};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_dir(label: &str) -> PathBuf {
        let root = std::env::temp_dir().join(format!(
            "autotest-v5-files-{label}-{}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::SeqCst),
            SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map(|duration| duration.as_nanos())
                .unwrap_or(0)
        ));
        fs::create_dir_all(&root).expect("temp root");
        root
    }

    fn write(root: &Path, relative: &str, text: &str) {
        let path = root.join(relative);
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent).expect("parent");
        }
        fs::write(path, text).expect("write");
    }

    fn git(root: &Path, args: &[&str]) -> bool {
        Command::new("git")
            .arg("-C")
            .arg(root)
            .args(args)
            .output()
            .map(|output| output.status.success())
            .unwrap_or(false)
    }

    #[test]
    fn no_git_walk_excludes_dependency_and_output_dirs() {
        let root = temp_dir("walk");
        write(&root, "src/main.py", "print('ok')\n");
        write(&root, "tests/test_a.py", "def test_a():\n    pass\n");
        write(&root, "node_modules/pkg/index.js", "ignored\n");
        write(&root, ".venv/Lib/site-packages/x.py", "ignored\n");
        write(&root, "dist/app.js", "ignored\n");
        write(&root, "custom/ignored.txt", "ignored\n");
        let found = enumerate(&root, &["custom".into()], Limits::default()).expect("scan");
        assert_eq!(
            found.files,
            vec!["src/main.py".to_string(), "tests/test_a.py".to_string()]
        );
        assert!(found.warnings.iter().all(|warning| warning.code != "git_fallback"));
        assert!(found.git_root.is_none());
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn walk_respects_limits() {
        let root = temp_dir("limits");
        for index in 0..20 {
            write(&root, &format!("a/{index}.txt"), "x");
        }
        let found = enumerate(
            &root,
            &[],
            Limits {
                max_files: 5,
                max_dirs: 4,
                max_depth: 2,
            },
        )
        .expect("scan");
        assert!(found.files.len() <= 5);
        assert!(found.truncated);
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn git_discovery_skips_ignored_and_keeps_untracked() {
        let root = temp_dir("git");
        git(&root, &["init", "-q"]);
        write(&root, ".gitignore", "ignored/\n*.log\n");
        write(&root, "src/main.py", "print('ok')\n");
        write(&root, "untracked.py", "x = 1\n");
        write(&root, "ignored/secret.py", "x = 1\n");
        write(&root, "debug.log", "log\n");
        git(&root, &["add", ".gitignore", "src/main.py"]);
        let found = enumerate(&root, &[], Limits::default()).expect("scan");
        assert_eq!(found.git_kind, GitKind::Directory);
        assert!(found.files.contains(&"src/main.py".into()));
        assert!(found.files.contains(&"untracked.py".into()));
        assert!(!found.files.contains(&"ignored/secret.py".into()));
        assert!(!found.files.contains(&"debug.log".into()));
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn scanning_a_subdirectory_does_not_expand_to_the_git_root() {
        let root = temp_dir("subdir");
        git(&root, &["init", "-q"]);
        write(&root, "outside.txt", "outside\n");
        write(&root, "app/inside.txt", "inside\n");
        let found = enumerate(&root.join("app"), &[], Limits::default()).expect("scan");
        assert_eq!(found.files, vec!["inside.txt".to_string()]);
        assert_eq!(
            found.git_root.as_deref(),
            Some(normalize_absolute(&root).as_path())
        );
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn nested_repository_is_enumerated() {
        let root = temp_dir("nested");
        git(&root, &["init", "-q"]);
        write(&root, "root.txt", "root\n");
        let nested = root.join("sub");
        fs::create_dir_all(&nested).expect("sub");
        git(&nested, &["init", "-q"]);
        write(&nested, "nested.txt", "nested\n");
        let found = enumerate(&root, &[], Limits::default()).expect("scan");
        assert!(found.files.contains(&"root.txt".into()));
        assert!(found.files.contains(&"sub/nested.txt".into()));
        assert!(found.git_repos.len() >= 2);
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn cancellation_and_deadline_abort_enumeration() {
        let root = temp_dir("control");
        write(&root, "src/main.py", "print('ok')\n");
        let control = std::sync::Arc::new(crate::v5::scan_control::ScanControl::new(None));
        control.cancel();
        let error = enumerate_with_control(
            &root,
            &[],
            Limits::default(),
            Some(control.as_ref()),
        )
        .expect_err("canceled");
        assert_eq!(error.code, crate::v5::scan_control::CANCELLED);
        let deadline = std::time::Instant::now()
            .checked_sub(std::time::Duration::from_secs(1))
            .expect("past");
        let control = crate::v5::scan_control::ScanControl::new(Some(deadline));
        let error = enumerate_with_control(&root, &[], Limits::default(), Some(&control))
            .expect_err("timed out");
        assert_eq!(error.code, crate::v5::scan_control::TIMEOUT);
        let _ = fs::remove_dir_all(&root);
    }
}
