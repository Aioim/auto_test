//! Read-only Git facts for one project root.
//!
//! One `git status --porcelain=v2 --branch -z` call covers branch, HEAD,
//! ahead/behind, tracked/staged/untracked/ignored entries and the counts the UI
//! needs. Git is invoked as a child process (not linked as a library) so a
//! pathological repository can never crash the host.
//!
//! Mirrors the sidecar's `services/git.py`, including the Windows hardening:
//! stdin is `DEVNULL` (a git shim would otherwise wait on the inherited JSON-RPC
//! pipe) and stdout/stderr go to temporary files (a grandchild holding a pipe's
//! write end would make a pipe read wait forever).

use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

use serde_json::{json, Value};

use crate::time::now_iso8601;

/// Repository config can run programs (`fsmonitor`, hooks); read-only queries
/// disable both and keep the pager out of the way.
const GIT_CONFIG: [&str; 6] = [
    "-c",
    "core.fsmonitor=false",
    "-c",
    "core.hooksPath=",
    "-c",
    "core.pager=cat",
];
const MAX_FILES: usize = 5000;
const GIT_TIMEOUT: Duration = Duration::from_secs(10);

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

/// One finished git invocation.
#[derive(Debug, Clone)]
pub struct GitOutput {
    pub code: i32,
    pub stdout: String,
    pub stderr: String,
}

/// Collect branch/HEAD/ahead-behind and working-tree entries.
///
/// A directory that is not a repository (or a machine without git) is reported
/// as `available:false` with a reason; it never throws.
pub fn status(root: &Path) -> Value {
    let generated_at = now_iso8601();

    let top = run_git(root, &["rev-parse", "--show-toplevel"]);
    if top.code != 0 {
        return json!({
            "available": false,
            "root": Value::Null,
            "reason": first_line(&top.stderr).unwrap_or_else(|| "不是 Git 仓库".to_string()),
            "generatedAt": generated_at,
        });
    }
    let repo_root = PathBuf::from(first_line(&top.stdout).unwrap_or_default());
    let repo_root = crate::paths::simplify_path(repo_root.canonicalize().unwrap_or(repo_root));

    let status = run_git(
        &repo_root,
        &[
            "status",
            "--porcelain=v2",
            "--branch",
            "-z",
            "--untracked-files=all",
            "--ignored=matching",
        ],
    );
    if status.code != 0 {
        return json!({
            "available": false,
            "root": repo_root.to_string_lossy(),
            "reason": first_line(&status.stderr).unwrap_or_else(|| "git status 失败".to_string()),
            "generatedAt": generated_at,
        });
    }

    let headers = status_headers(&status.stdout);
    let mut head = headers.get("branch.oid").cloned().unwrap_or_default();
    if head == "(initial)" || head == "(unknown)" {
        head.clear();
    }
    let mut branch = headers.get("branch.head").cloned().unwrap_or_default();
    if branch == "(detached)" || branch == "(unknown)" {
        branch = "HEAD".to_string();
    }
    let upstream = headers
        .get("branch.upstream")
        .cloned()
        .filter(|value| !value.is_empty());
    let (ahead, behind) = parse_ahead_behind(headers.get("branch.ab"));

    let (files, truncated) = parse_porcelain_v2(&status.stdout);
    let dirty = !files.is_empty();
    let counts = counts(&files);

    json!({
        "available": true,
        "root": repo_root.to_string_lossy(),
        "branch": if branch.is_empty() { "unknown".to_string() } else { branch },
        "head": head,
        "headShort": head.chars().take(7).collect::<String>(),
        "upstream": upstream,
        "ahead": ahead,
        "behind": behind,
        "dirty": dirty,
        "files": files,
        "truncated": truncated,
        "counts": counts,
        "generatedAt": generated_at,
    })
}

/// Unified diff of the working tree, optionally limited to one repo-relative
/// path. Mirrors the sidecar's `git.diff` (512 KB cap, `tracked` honesty for
/// untracked files).
pub fn diff(root: &Path, path: Option<&str>) -> Value {
    let status = status(root);
    if !status
        .get("available")
        .and_then(Value::as_bool)
        .unwrap_or(false)
    {
        return json!({
            "available": false,
            "reason": status.get("reason").cloned().unwrap_or(Value::Null),
            "patch": "",
            "truncated": false,
        });
    }
    let repo_root = PathBuf::from(
        status
            .get("root")
            .and_then(Value::as_str)
            .unwrap_or_else(|| root.to_str().unwrap_or(".")),
    );
    let mut args: Vec<&str> = vec![
        "diff",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        "--unified=3",
        "--",
    ];
    if let Some(path) = path {
        args.push(path);
    }
    let output = run_git(&repo_root, &args);
    if output.code != 0 && output.code != 1 {
        let reason = output
            .stderr
            .lines()
            .next()
            .map(str::trim)
            .filter(|line| !line.is_empty())
            .unwrap_or("git diff 失败");
        return json!({
            "available": false,
            "reason": reason,
            "patch": "",
            "truncated": false,
        });
    }
    const MAX_BYTES: usize = 512 * 1024;
    let mut patch = output.stdout;
    let truncated = patch.len() > MAX_BYTES;
    if truncated {
        patch = String::from_utf8_lossy(&patch.as_bytes()[..MAX_BYTES]).into_owned();
    }
    let tracked = !patch.is_empty() || is_tracked(&repo_root, path);
    json!({
        "available": true,
        "root": repo_root.to_string_lossy(),
        "path": path,
        "patch": patch,
        "tracked": tracked,
        "truncated": truncated,
    })
}

fn is_tracked(repo_root: &Path, path: Option<&str>) -> bool {
    let Some(path) = path else {
        return true;
    };
    let output = run_git(repo_root, &["ls-files", "--error-unmatch", "--", path]);
    output.code == 0 && !output.stdout.trim().is_empty()
}

/// True when `path` is inside a Git work tree.
pub fn is_repo(path: &Path) -> bool {
    run_git(path, &["rev-parse", "--is-inside-work-tree"]).code == 0
}

/// Run one read-only git command with a bounded wait.
pub fn run_git(root: &Path, args: &[&str]) -> GitOutput {
    let stdout_path = temp_path("out");
    let stderr_path = temp_path("err");
    let stdout_file = match std::fs::File::create(&stdout_path) {
        Ok(file) => file,
        Err(error) => return GitOutput::failure(error),
    };
    let stderr_file = match std::fs::File::create(&stderr_path) {
        Ok(file) => file,
        Err(error) => return GitOutput::failure(error),
    };

    let mut command = Command::new("git");
    command
        .arg("-C")
        .arg(root)
        .args(GIT_CONFIG)
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::from(stdout_file))
        .stderr(Stdio::from(stderr_file))
        .env("GIT_TERMINAL_PROMPT", "0")
        .env("GIT_PAGER", "cat")
        .env("GIT_OPTIONAL_LOCKS", "0");
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(CREATE_NO_WINDOW);
    }

    let mut child = match command.spawn() {
        Ok(child) => child,
        Err(error) => {
            let _ = std::fs::remove_file(&stdout_path);
            let _ = std::fs::remove_file(&stderr_path);
            return GitOutput::failure(error);
        }
    };

    let deadline = Instant::now() + GIT_TIMEOUT;
    let status = loop {
        match child.try_wait() {
            Ok(Some(status)) => break Some(status),
            Ok(None) => {
                if Instant::now() >= deadline {
                    kill_tree(child.id());
                    let _ = child.wait();
                    break None;
                }
                std::thread::sleep(Duration::from_millis(10));
            }
            Err(_) => {
                let _ = child.kill();
                let _ = child.wait();
                break None;
            }
        }
    };

    let stdout = read_text_file(&stdout_path);
    let stderr = read_text_file(&stderr_path);
    let _ = std::fs::remove_file(&stdout_path);
    let _ = std::fs::remove_file(&stderr_path);

    match status {
        Some(status) => GitOutput {
            code: status.code().unwrap_or(-1),
            stdout,
            stderr,
        },
        None => GitOutput {
            code: 124,
            stdout,
            stderr: if stderr.is_empty() {
                format!(
                    "git {} 超时（> {GIT_TIMEOUT:?}）",
                    args.first().unwrap_or(&"")
                )
            } else {
                stderr
            },
        },
    }
}

impl GitOutput {
    fn failure(error: std::io::Error) -> Self {
        Self {
            code: 127,
            stdout: String::new(),
            stderr: error.to_string(),
        }
    }
}

fn temp_path(suffix: &str) -> PathBuf {
    static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
    let counter = COUNTER.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
    std::env::temp_dir().join(format!(
        "autotest-git-{}-{counter}-{}.{suffix}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|duration| duration.as_nanos())
            .unwrap_or(0)
    ))
}

fn read_text_file(path: &Path) -> String {
    std::fs::read(path)
        .map(|bytes| String::from_utf8_lossy(&bytes).into_owned())
        .unwrap_or_default()
}

fn first_line(text: &str) -> Option<String> {
    text.lines()
        .map(str::trim)
        .find(|line| !line.is_empty())
        .map(str::to_string)
}

fn kill_tree(pid: u32) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        let _ = Command::new("taskkill")
            .args(["/PID", &pid.to_string(), "/T", "/F"])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(CREATE_NO_WINDOW)
            .status();
    }
    #[cfg(not(windows))]
    {
        let _ = Command::new("kill")
            .args(["-KILL", &pid.to_string()])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }
}

fn status_headers(raw: &str) -> std::collections::HashMap<String, String> {
    let mut headers = std::collections::HashMap::new();
    for token in raw.split('\0') {
        let Some(body) = token.strip_prefix("# ") else {
            continue;
        };
        let mut parts = body.splitn(2, ' ');
        if let (Some(key), Some(value)) = (parts.next(), parts.next()) {
            headers.insert(key.to_string(), value.trim().to_string());
        }
    }
    headers
}

fn parse_ahead_behind(value: Option<&String>) -> (u64, u64) {
    let Some(value) = value else {
        return (0, 0);
    };
    // `+3 -1`
    let mut ahead = 0;
    let mut behind = 0;
    for part in value.split_whitespace() {
        if let Some(rest) = part.strip_prefix('+') {
            ahead = rest.parse().unwrap_or(0);
        } else if let Some(rest) = part.strip_prefix('-') {
            behind = rest.parse().unwrap_or(0);
        }
    }
    (ahead, behind)
}

/// Parse `git status --porcelain=v2 --branch -z`.
fn parse_porcelain_v2(raw: &str) -> (Vec<Value>, bool) {
    let tokens: Vec<&str> = raw.split('\0').collect();
    let mut files: Vec<Value> = Vec::new();
    let mut index = 0;
    while index < tokens.len() {
        let entry = tokens[index];
        index += 1;
        if entry.is_empty() || entry.starts_with("# ") {
            continue;
        }
        let (code, path) = if let Some(rest) = entry.strip_prefix("1 ") {
            let parts: Vec<&str> = rest.splitn(8, ' ').collect();
            if parts.len() != 8 {
                continue;
            }
            (parts[0], parts[7])
        } else if let Some(rest) = entry.strip_prefix("2 ") {
            let parts: Vec<&str> = rest.splitn(9, ' ').collect();
            if parts.len() != 9 {
                continue;
            }
            index += 1; // original path token
            (parts[0], parts[8])
        } else if let Some(rest) = entry.strip_prefix("u ") {
            let parts: Vec<&str> = rest.splitn(10, ' ').collect();
            if parts.len() != 10 {
                continue;
            }
            (parts[0], parts[9])
        } else if let Some(rest) = entry.strip_prefix("? ") {
            ("??", rest)
        } else if let Some(rest) = entry.strip_prefix("! ") {
            ("!!", rest)
        } else {
            continue;
        };

        let code_chars: Vec<char> = code.chars().collect();
        files.push(json!({
            "path": path.replace('\\', "/"),
            "index": code_chars.first().copied().unwrap_or('.').to_string(),
            "worktree": code_chars.get(1).copied().unwrap_or('.').to_string(),
            "status": status_label(code),
        }));
    }

    let truncated = files.len() > MAX_FILES;
    if truncated {
        files.sort_by_key(|file| status_priority(file["status"].as_str().unwrap_or("modified")));
        files.truncate(MAX_FILES);
    }
    (files, truncated)
}

fn status_label(code: &str) -> &'static str {
    // porcelain=v2 uses "." for "unchanged" (v1 used a space).
    if code == "??" {
        return "untracked";
    }
    if code == "!!" {
        return "ignored";
    }
    if code.contains('U') || code == "AA" || code == "DD" {
        return "conflicted";
    }
    match code.chars().next() {
        Some(first) if first != '.' && first != ' ' && first != '?' => "staged",
        _ => "modified",
    }
}

fn status_priority(status: &str) -> u8 {
    match status {
        "conflicted" | "staged" | "modified" => 0,
        "untracked" => 1,
        _ => 2,
    }
}

fn counts(files: &[Value]) -> Value {
    let mut staged = 0;
    let mut modified = 0;
    let mut untracked = 0;
    let mut conflicted = 0;
    for file in files {
        match file["status"].as_str() {
            Some("staged") => staged += 1,
            Some("modified") => modified += 1,
            Some("untracked") => untracked += 1,
            Some("conflicted") => conflicted += 1,
            _ => {}
        }
    }
    json!({
        "staged": staged,
        "modified": modified,
        "untracked": untracked,
        "conflicted": conflicted,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    struct TempDir {
        path: PathBuf,
    }

    impl TempDir {
        fn new(label: &str) -> Self {
            static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
            let path = std::env::temp_dir().join(format!(
                "autotest-host-git-{label}-{}-{}",
                std::process::id(),
                COUNTER.fetch_add(1, std::sync::atomic::Ordering::SeqCst)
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

    fn git_available() -> bool {
        crate::isolate_git_discovery();
        Command::new("git")
            .arg("--version")
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .map(|status| status.success())
            .unwrap_or(false)
    }

    fn init_repo(directory: &Path) {
        let output = Command::new("git")
            .args(["init", "-b", "main"])
            .current_dir(directory)
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .expect("git init");
        assert!(output.success());
        std::fs::write(directory.join("a.txt"), "one\n").expect("write file");
        let status = Command::new("git")
            .args(["add", "."])
            .current_dir(directory)
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .expect("git add");
        assert!(status.success());
        let commit = Command::new("git")
            .args(["commit", "-m", "init"])
            .current_dir(directory)
            .env("GIT_AUTHOR_NAME", "test")
            .env("GIT_AUTHOR_EMAIL", "test@example.com")
            .env("GIT_COMMITTER_NAME", "test")
            .env("GIT_COMMITTER_EMAIL", "test@example.com")
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .expect("git commit");
        assert!(commit.success());
    }

    #[test]
    fn a_clean_repository_reports_branch_head_and_no_changes() {
        if !git_available() {
            eprintln!("skip: git unavailable");
            return;
        }
        let temp = TempDir::new("clean");
        init_repo(temp.path());
        let value = status(temp.path());
        assert_eq!(value["available"], true);
        assert_eq!(value["branch"], "main");
        assert_eq!(value["dirty"], false);
        assert_eq!(value["files"].as_array().map(Vec::len), Some(0));
        assert_eq!(value["headShort"].as_str().map(str::len), Some(7));
        assert_eq!(
            value["generatedAt"].as_str().map(str::len),
            Some("2026-12-14T00:00:00Z".len())
        );
    }

    #[test]
    fn modified_and_untracked_files_are_reported() {
        if !git_available() {
            eprintln!("skip: git unavailable");
            return;
        }
        let temp = TempDir::new("dirty");
        init_repo(temp.path());
        std::fs::write(temp.path().join("a.txt"), "two\n").expect("modify");
        std::fs::write(temp.path().join("new.py"), "x = 1\n").expect("untracked");

        let value = status(temp.path());
        assert_eq!(value["available"], true);
        assert_eq!(value["dirty"], true);
        let files = value["files"].as_array().expect("files");
        let paths: Vec<&str> = files
            .iter()
            .filter_map(|file| file["path"].as_str())
            .collect();
        assert!(paths.contains(&"a.txt"), "{paths:?}");
        assert!(paths.contains(&"new.py"), "{paths:?}");
        let statuses: Vec<&str> = files
            .iter()
            .filter_map(|file| file["status"].as_str())
            .collect();
        assert!(statuses.contains(&"modified"), "{statuses:?}");
        assert!(statuses.contains(&"untracked"), "{statuses:?}");
        assert_eq!(value["counts"]["modified"], 1);
        assert_eq!(value["counts"]["untracked"], 1);
    }

    #[test]
    fn a_non_repository_is_unavailable_not_an_error() {
        if !git_available() {
            eprintln!("skip: git unavailable");
            return;
        }
        let temp = TempDir::new("norepo");
        let value = status(temp.path());
        assert_eq!(value["available"], false);
        assert_eq!(value["root"], Value::Null);
        assert!(value["reason"].as_str().unwrap_or("").len() > 0);
    }

    #[test]
    fn porcelain_v2_parsing_covers_staged_untracked_and_ignored() {
        let raw = concat!(
            "# branch.oid 0123456789abcdef\0",
            "# branch.head main\0",
            "# branch.ab +2 -1\0",
            "1 M. N... 100644 100644 100644 abc def a.txt\0",
            "1 .M N... 100644 100644 100644 abc def b.txt\0",
            "? new.py\0",
            "! ignored.log\0",
        );
        let (files, truncated) = parse_porcelain_v2(raw);
        assert!(!truncated);
        let statuses: Vec<&str> = files
            .iter()
            .filter_map(|file| file["status"].as_str())
            .collect();
        assert_eq!(statuses, vec!["staged", "modified", "untracked", "ignored"]);

        let headers = status_headers(raw);
        assert_eq!(headers.get("branch.head").map(String::as_str), Some("main"));
        assert_eq!(parse_ahead_behind(headers.get("branch.ab")), (2, 1));
    }
}
