//! Parity test: the Rust host must answer `fs.*` / `git.status` exactly like the
//! Python sidecar for the same project.
//!
//! It runs the real `python -m autotest_core` against a temporary project, then
//! opens the same project through [`HostProject`] and compares the fields the
//! WebView consumes (paths, text, versions, EOL, listing, git entries, write
//! results and conflict details).
//!
//! Skipped (with a printed reason) when Python, the sidecar package, or the
//! bundled engine checkout is unavailable.

use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};
use std::sync::Arc;

use serde_json::{json, Value};

use super::edit::EditBackups;
use super::manifest::load_manifest;
use super::paths::{simplify_path, PathPolicy};
use super::project::{write_project_file, ProjectRoot};
use super::state::HostProject;
use super::workspace::Workspace;

struct TempBase {
    path: PathBuf,
}

impl TempBase {
    fn new() -> Self {
        let path = std::env::temp_dir().join(format!(
            "autotest-parity-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|duration| duration.as_nanos())
                .unwrap_or(0)
        ));
        std::fs::create_dir_all(&path).expect("temp base");
        Self { path }
    }
}

impl Drop for TempBase {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.path);
    }
}

fn python_binary() -> Option<String> {
    if let Ok(raw) = std::env::var("AUTOTEST_PYTHON") {
        if !raw.trim().is_empty() {
            return Some(raw);
        }
    }
    let status = Command::new("python")
        .arg("--version")
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status();
    matches!(status, Ok(status) if status.success()).then(|| "python".to_string())
}

fn repo_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .to_path_buf()
}

fn sidecar_dir() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("sidecar")
}

fn engine_dir() -> PathBuf {
    repo_root().join("engines").join("builtin-pytest")
}

fn python_ready(python: &str) -> bool {
    Command::new(python)
        .args(["-c", "import autotest_core"])
        .current_dir(sidecar_dir())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .map(|status| status.success())
        .unwrap_or(false)
}

/// Minimal NDJSON client for the sidecar.
struct Sidecar {
    child: Child,
    stdin: Option<ChildStdin>,
    reader: BufReader<ChildStdout>,
    next_id: u64,
}

impl Sidecar {
    fn spawn(python: &str, app_data: &Path) -> Self {
        let mut command = Command::new(python);
        command
            .arg("-m")
            .arg("autotest_core")
            .current_dir(sidecar_dir())
            .env("AUTOTEST_BUILTIN_ENGINE", engine_dir())
            .env("AUTOTEST_APP_DATA", app_data)
            .env("PYTHONUTF8", "1")
            .env("PYTHONIOENCODING", "utf-8")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        let mut child = command.spawn().expect("spawn sidecar");
        let stdin = child.stdin.take().expect("sidecar stdin");
        let stdout = child.stdout.take().expect("sidecar stdout");
        Self {
            child,
            stdin: Some(stdin),
            reader: BufReader::new(stdout),
            next_id: 0,
        }
    }

    fn call(&mut self, method: &str, params: Value) -> Value {
        self.next_id += 1;
        let id = self.next_id;
        let line = json!({
            "jsonrpc": "2.0",
            "id": id,
            "method": method,
            "params": params,
        })
        .to_string();
        let stdin = self.stdin.as_mut().expect("sidecar stdin open");
        stdin.write_all(line.as_bytes()).expect("write request");
        stdin.write_all(b"\n").expect("write newline");
        stdin.flush().expect("flush");

        loop {
            let mut line = String::new();
            let read = self.reader.read_line(&mut line).expect("read response");
            assert!(read > 0, "sidecar exited before answering {method}");
            let value: Value = serde_json::from_str(line.trim()).expect("json response");
            if value.get("id").and_then(Value::as_u64) == Some(id) {
                return value;
            }
        }
    }

    fn result(&mut self, method: &str, params: Value) -> Value {
        let response = self.call(method, params);
        if let Some(error) = response.get("error") {
            panic!("sidecar {method} failed: {error}");
        }
        response.get("result").cloned().unwrap_or(Value::Null)
    }

    fn error(&mut self, method: &str, params: Value) -> Value {
        let response = self.call(method, params);
        response
            .get("error")
            .cloned()
            .unwrap_or_else(|| panic!("sidecar {method} unexpectedly succeeded: {response}"))
    }
}

impl Drop for Sidecar {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn setup_project(base: &Path) -> (PathBuf, PathBuf) {
    let project = base.join("project");
    let app_data = base.join("appdata");
    std::fs::create_dir_all(project.join("tests").join("sub")).expect("tests dir");
    std::fs::create_dir_all(project.join("test_data")).expect("data dir");
    // The sidecar reference still auto-binds the bundled engine from pytest
    // evidence (the Rust host now treats the bundled engine as implicit once
    // roots are configured). Give the fixture that evidence so both hosts
    // resolve the same engine for the fs/git parity assertions.
    std::fs::write(project.join("pytest.ini"), "[pytest]\n").expect("pytest.ini");

    std::fs::write(
        project.join("tests").join("a.py"),
        "def test_a():\n    pass\n",
    )
    .expect("a.py");
    std::fs::write(
        project.join("tests").join("eol.py"),
        b"\xef\xbb\xbfa\r\nb\r\n",
    )
    .expect("eol.py");
    std::fs::write(project.join("tests").join("blob.bin"), b"a\0b").expect("blob");
    std::fs::write(project.join("tests").join("latin1.py"), b"a\xff\xfeb\r\n").expect("latin1.py");
    std::fs::write(project.join("tests").join("sub").join("b.py"), "b = 1\n").expect("b.py");
    std::fs::write(project.join("test_data").join("demo.yaml"), "x: 1\n").expect("demo.yaml");

    write_project_file(
        &project,
        &[
            ProjectRoot {
                id: "tests".into(),
                kind: "testCase".into(),
                path: "tests".into(),
            },
            ProjectRoot {
                id: "test_data".into(),
                kind: "testData".into(),
                path: "test_data".into(),
            },
        ],
        Some("builtin-pytest"),
    )
    .expect("project file");

    // A real repository so `git.status` is comparable.
    let run_git = |args: &[&str], env: &[(&str, &str)]| {
        let mut command = Command::new("git");
        command
            .args(args)
            .current_dir(&project)
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        for (key, value) in env {
            command.env(key, value);
        }
        assert!(
            command
                .status()
                .map(|status| status.success())
                .unwrap_or(false),
            "git {args:?} failed"
        );
    };
    run_git(&["init", "-b", "main"], &[]);
    run_git(&["add", "."], &[]);
    run_git(
        &["commit", "-m", "init"],
        &[
            ("GIT_AUTHOR_NAME", "parity"),
            ("GIT_AUTHOR_EMAIL", "parity@example.com"),
            ("GIT_COMMITTER_NAME", "parity"),
            ("GIT_COMMITTER_EMAIL", "parity@example.com"),
        ],
    );

    (project, app_data)
}

/// A project bound to a throw-away engine package whose analyzer is the
/// conformance fake adapter: both hosts run the exactly same, deterministic
/// analysis.
fn setup_fake_workspace(base: &Path, python: &str) -> (PathBuf, PathBuf, PathBuf) {
    let project = base.join("ws-project");
    let app_data = base.join("ws-appdata");
    let engine = base.join("ws-engine");
    std::fs::create_dir_all(project.join("tests")).expect("tests dir");
    std::fs::create_dir_all(project.join("test_data")).expect("data dir");
    std::fs::create_dir_all(&engine).expect("engine dir");
    std::fs::write(
        project.join("pytest.ini"),
        "[pytest]\naddopts = -q --junitxml=old.xml\n",
    )
    .expect("pytest.ini");
    std::fs::write(
        project.join("run_fake.py"),
        r#"import pathlib
d = pathlib.Path(".autotest/results")
d.mkdir(parents=True, exist_ok=True)
(d / "junit.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n<testsuite tests="2"><testcase classname="pkg.user" name="TestCreateUser" time="0.01"/><testcase classname="pkg.user" name="TestListUsers" time="0.02"><failure message="boom">trace</failure></testcase></testsuite>')
print("live output line")
"#,
    )
    .expect("run script");

    let fake_adapter = sidecar_dir().join("conformance").join("fake_adapter.py");
    let python = python.replace('\\', "/");
    let fake_adapter = fake_adapter.to_string_lossy().replace('\\', "/");
    let manifest = format!(
        r#"schemaVersion: 2
id: "fake-conformance"
kind: "installed"
protocol: "2.1"
language:
  id: "python"
  extensions: [".py"]
runtime:
  kind: "python"
analysis:
  adapter:
    command: ["{python}", "{fake_adapter}"]
  provides: ["cases", "data"]
  schema: 1
execution:
  mode: "command"
  argv: ["{python}", "run_fake.py"]
  results:
    format: "junit"
    dir: ".autotest/results"
authoring:
  roots:
    - rootKind: "testCase"
watch:
  extensions: [".py"]
"#
    );
    std::fs::write(engine.join("autotest.engine.yaml"), manifest).expect("manifest");

    write_project_file(
        &project,
        &[
            ProjectRoot {
                id: "tests".into(),
                kind: "testCase".into(),
                path: "tests".into(),
            },
            ProjectRoot {
                id: "test_data".into(),
                kind: "testData".into(),
                path: "test_data".into(),
            },
        ],
        Some("fake-conformance"),
    )
    .expect("project file");

    (project, app_data, engine)
}

fn same_path(left: &str, right: &str) -> bool {
    left == right || left.eq_ignore_ascii_case(right)
}

fn assert_stat(py: &Value, host: &Value) {
    for field in [
        "exists", "kind", "size", "version", "rootId", "rootKind", "writable",
    ] {
        assert_eq!(py.get(field), host.get(field), "stat.{field}");
    }
    for field in ["path", "projectPath"] {
        let py_text = py.get(field).and_then(Value::as_str).unwrap_or("");
        let host_text = host.get(field).and_then(Value::as_str).unwrap_or("");
        assert_eq!(py_text, host_text, "stat.{field}");
    }
    let py_abs = py.get("absolutePath").and_then(Value::as_str).unwrap_or("");
    let host_abs = host
        .get("absolutePath")
        .and_then(Value::as_str)
        .unwrap_or("");
    assert!(
        same_path(py_abs, host_abs),
        "stat.absolutePath: {py_abs} != {host_abs}"
    );
}

fn assert_read_text(py: &Value, host: &Value) {
    for field in [
        "text", "version", "size", "eol", "rootId", "rootKind", "writable",
    ] {
        assert_eq!(py.get(field), host.get(field), "readText.{field}");
    }
    let py_abs = py.get("absolutePath").and_then(Value::as_str).unwrap_or("");
    let host_abs = host
        .get("absolutePath")
        .and_then(Value::as_str)
        .unwrap_or("");
    assert!(same_path(py_abs, host_abs), "readText.absolutePath");
}

fn assert_list(py: &Value, host: &Value) {
    assert_eq!(py.get("path"), host.get("path"), "list.path");
    assert_eq!(py.get("truncated"), host.get("truncated"), "list.truncated");
    let py_entries: Vec<&Value> = py
        .get("entries")
        .and_then(Value::as_array)
        .map(|items| items.iter().collect())
        .unwrap_or_default();
    let host_entries: Vec<&Value> = host
        .get("entries")
        .and_then(Value::as_array)
        .map(|items| items.iter().collect())
        .unwrap_or_default();
    assert_eq!(py_entries.len(), host_entries.len(), "list entry count");
    for (py_entry, host_entry) in py_entries.iter().zip(host_entries.iter()) {
        for field in ["path", "kind", "size"] {
            assert_eq!(
                py_entry.get(field),
                host_entry.get(field),
                "list entry {field}"
            );
        }
    }
}

fn py_error_code(error: &Value) -> Option<&str> {
    error
        .get("data")
        .and_then(|data| data.get("code"))
        .and_then(Value::as_str)
        .or_else(|| error.get("message").and_then(Value::as_str))
}

#[test]
fn host_matches_the_sidecar_for_fs_and_git() {
    crate::isolate_git_discovery();
    let Some(python) = python_binary() else {
        eprintln!("skip: python unavailable");
        return;
    };
    if !sidecar_dir().join("autotest_core").is_dir() {
        eprintln!("skip: sidecar package unavailable");
        return;
    }
    if !engine_dir().join("autotest.engine.yaml").is_file() {
        eprintln!("skip: bundled engine checkout unavailable");
        return;
    }
    if !python_ready(&python) {
        eprintln!("skip: cannot import autotest_core");
        return;
    }

    let base = TempBase::new();
    let (project, app_data) = setup_project(&base.path);
    let mut sidecar = Sidecar::spawn(&python, &app_data);

    // `project.open` runs the sidecar reference; the host opens the same
    // project with its implicit bundled engine (no trust record needed).
    sidecar.result("project.open", json!({ "path": project.to_string_lossy() }));

    let host = HostProject::open(&project, &app_data, &[engine_dir()]).expect("host open");
    assert_eq!(
        host.engine.as_ref().map(|engine| engine.id.as_str()),
        Some("builtin-pytest")
    );

    // -- fs.stat -----------------------------------------------------------
    for (root_id, path) in [
        ("tests", "a.py"),
        ("tests", "eol.py"),
        ("tests", "missing.py"),
        ("tests", "."),
    ] {
        let py = sidecar.result("fs.stat", json!({ "rootId": root_id, "path": path }));
        let rust = host.fs_stat(Some(root_id), path).expect("host stat");
        assert_stat(&py, &rust);
    }

    // -- fs.readText -------------------------------------------------------
    let py = sidecar.result(
        "fs.readText",
        json!({ "rootId": "tests", "path": "eol.py" }),
    );
    let rust = host
        .fs_read_text(Some("tests"), "eol.py")
        .expect("host read");
    assert_read_text(&py, &rust);
    assert_eq!(rust["text"], "a\nb\n");
    assert_eq!(rust["eol"], "crlf");

    // Invalid UTF-8 uses the same replacement characters (the version is a hash
    // of that text, so a mismatch would make saves conflict).
    let py = sidecar.result(
        "fs.readText",
        json!({ "rootId": "tests", "path": "latin1.py" }),
    );
    let rust = host
        .fs_read_text(Some("tests"), "latin1.py")
        .expect("host read latin1");
    assert_read_text(&py, &rust);
    assert_eq!(rust["text"], "a\u{fffd}\u{fffd}b\n");

    // The engine package is a read-only extra root; a path that matches no
    // project root falls back to it, exactly like Python.
    let py = sidecar.result("fs.stat", json!({ "path": "scripts/adapter_v2.py" }));
    let rust = host
        .fs_stat(None, "scripts/adapter_v2.py")
        .expect("host engine stat");
    assert_stat(&py, &rust);
    assert_eq!(rust["rootId"], "engine");
    assert_eq!(rust["writable"], false);

    let py = sidecar.result("fs.readText", json!({ "path": "scripts/adapter_v2.py" }));
    let rust = host
        .fs_read_text(None, "scripts/adapter_v2.py")
        .expect("host engine read");
    assert_read_text(&py, &rust);

    // Escapes fail with the same token on both sides.
    let py = sidecar.error(
        "fs.readText",
        json!({ "rootId": "tests", "path": "../outside.py" }),
    );
    let rust = host
        .fs_read_text(Some("tests"), "../outside.py")
        .expect_err("escape is rejected");
    assert_eq!(py_error_code(&py), Some(rust.code.as_str()));

    // -- fs.list -----------------------------------------------------------
    let py = sidecar.result(
        "fs.list",
        json!({ "rootId": "tests", "path": ".", "recursive": true, "globs": ["*.py"] }),
    );
    let rust = host
        .fs_list(Some("tests"), ".", true, &["*.py".to_string()], 5000)
        .expect("host list");
    assert_list(&py, &rust);

    // -- fs.writeText: restore BOM + CRLF exactly like Python ---------------
    let py_write = sidecar.result(
        "fs.writeText",
        json!({ "rootId": "tests", "path": "eol.py", "text": "a\nB\n" }),
    );
    let py_bytes = std::fs::read(project.join("tests").join("eol.py")).expect("py bytes");
    std::fs::write(
        project.join("tests").join("eol.py"),
        b"\xef\xbb\xbfa\r\nb\r\n",
    )
    .expect("reset eol");

    let host_write = host
        .fs_write_text(Some("tests"), "eol.py", "a\nB\n", None, false)
        .expect("host write");
    let host_bytes = std::fs::read(project.join("tests").join("eol.py")).expect("host bytes");
    for field in ["version", "size", "eol", "path", "rootId", "writable"] {
        assert_eq!(
            py_write.get(field),
            host_write.get(field),
            "writeText.{field}"
        );
    }
    assert_eq!(py_bytes, host_bytes, "written bytes must match");

    // -- fs.writeText: a brand-new file is LF without BOM -------------------
    let py_new = sidecar.result(
        "fs.writeText",
        json!({ "rootId": "tests", "path": "new.py", "text": "x\r\ny\r\n" }),
    );
    let py_new_bytes = std::fs::read(project.join("tests").join("new.py")).expect("py new");
    std::fs::remove_file(project.join("tests").join("new.py")).expect("remove new");
    let host_new = host
        .fs_write_text(Some("tests"), "new.py", "x\r\ny\r\n", None, false)
        .expect("host new");
    let host_new_bytes = std::fs::read(project.join("tests").join("new.py")).expect("host new");
    assert_eq!(py_new.get("eol"), host_new.get("eol"), "new file eol");
    assert_eq!(
        py_new.get("version"),
        host_new.get("version"),
        "new file version"
    );
    assert_eq!(py_new_bytes, host_new_bytes, "new file bytes must match");
    assert_eq!(host_new_bytes, b"x\ny\n");

    // -- fs.writeText: stale version reports the same conflict detail -------
    let py_conflict = sidecar.error(
        "fs.writeText",
        json!({ "rootId": "tests", "path": "eol.py", "text": "z\n", "expectedVersion": "deadbeefdeadbeef" }),
    );
    let host_conflict = host
        .fs_write_text(
            Some("tests"),
            "eol.py",
            "z\n",
            Some("deadbeefdeadbeef"),
            false,
        )
        .expect_err("stale version conflicts");
    assert_eq!(
        py_error_code(&py_conflict),
        Some(host_conflict.code.as_str()),
        "conflict code"
    );
    let py_detail = py_conflict
        .get("data")
        .and_then(|data| data.get("detail"))
        .and_then(Value::as_str);
    let host_detail = host_conflict
        .data
        .as_ref()
        .and_then(|data| data.get("detail"))
        .and_then(Value::as_str);
    assert_eq!(py_detail, host_detail, "conflict detail");

    // -- edit.undo: shared snapshots, both directions ----------------------
    let undo_file = project.join("tests").join("undo.py");
    std::fs::write(&undo_file, "v0\n").expect("undo baseline");

    // Python writes and undoes its own save.
    let py_write = sidecar.result(
        "fs.writeText",
        json!({ "rootId": "tests", "path": "undo.py", "text": "v1\n" }),
    );
    let py_undo = sidecar.result("edit.undo", json!({ "rootId": "tests", "path": "undo.py" }));
    assert_eq!(std::fs::read(&undo_file).expect("read"), b"v0\n");

    // The host writes the same content; its snapshot must be readable by Python.
    let host_write = host
        .fs_write_text(Some("tests"), "undo.py", "v1\n", None, false)
        .expect("host write");
    assert_eq!(py_write.get("version"), host_write.get("version"));
    sidecar.result("edit.undo", json!({ "rootId": "tests", "path": "undo.py" }));
    assert_eq!(std::fs::read(&undo_file).expect("read"), b"v0\n");

    // The host undoes its own save; the response matches Python's.
    host.fs_write_text(Some("tests"), "undo.py", "v2\n", None, false)
        .expect("host write 2");
    let host_undo = host.undo(Some("tests"), "undo.py").expect("host undo");
    for field in ["path", "size", "version"] {
        assert_eq!(py_undo.get(field), host_undo.get(field), "undo.{field}");
    }
    assert_eq!(std::fs::read(&undo_file).expect("read"), b"v0\n");

    // No snapshot left: the same stable error token.
    let py_none = sidecar.error(
        "edit.undo",
        json!({ "rootId": "tests", "path": "plain.py" }),
    );
    let host_none = host
        .undo(Some("tests"), "plain.py")
        .expect_err("nothing to undo");
    assert_eq!(py_error_code(&py_none), Some(host_none.code.as_str()));

    // -- fs.readText on a binary file reports the same code -----------------
    let py_binary = sidecar.error(
        "fs.readText",
        json!({ "rootId": "tests", "path": "blob.bin" }),
    );
    let host_binary = host
        .fs_read_text(Some("tests"), "blob.bin")
        .expect_err("binary read fails");
    assert_eq!(py_error_code(&py_binary), Some(host_binary.code.as_str()));

    // -- git.status --------------------------------------------------------
    let py_git = sidecar.result("git.status", json!({}));
    let host_git = host.git_status();
    assert_eq!(py_git.get("available"), host_git.get("available"));
    assert_eq!(py_git.get("branch"), host_git.get("branch"));
    assert_eq!(py_git.get("head"), host_git.get("head"));
    assert_eq!(py_git.get("dirty"), host_git.get("dirty"));
    assert_eq!(py_git.get("counts"), host_git.get("counts"));
    let mut py_files: Vec<(String, String)> = py_git
        .get("files")
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .map(|item| {
                    (
                        item.get("path")
                            .and_then(Value::as_str)
                            .unwrap_or("")
                            .to_string(),
                        item.get("status")
                            .and_then(Value::as_str)
                            .unwrap_or("")
                            .to_string(),
                    )
                })
                .collect()
        })
        .unwrap_or_default();
    let mut host_files: Vec<(String, String)> = host_git
        .get("files")
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .map(|item| {
                    (
                        item.get("path")
                            .and_then(Value::as_str)
                            .unwrap_or("")
                            .to_string(),
                        item.get("status")
                            .and_then(Value::as_str)
                            .unwrap_or("")
                            .to_string(),
                    )
                })
                .collect()
        })
        .unwrap_or_default();
    py_files.sort();
    host_files.sort();
    assert_eq!(py_files, host_files, "git status files");

    let py_diff = sidecar.result("git.diff", json!({ "path": "tests/a.py" }));
    let host_diff = host.git_diff(None, "tests/a.py").expect("host git diff");
    assert_eq!(py_diff, host_diff, "git.diff");
}

#[test]
fn host_matches_the_sidecar_for_workspace_projections() {
    crate::isolate_git_discovery();
    let Some(python) = python_binary() else {
        eprintln!("skip: python unavailable");
        return;
    };
    if !sidecar_dir()
        .join("conformance")
        .join("fake_adapter.py")
        .is_file()
    {
        eprintln!("skip: conformance fake adapter unavailable");
        return;
    }
    if !python_ready(&python) {
        eprintln!("skip: cannot import autotest_core");
        return;
    }

    let base = TempBase::new();
    let (project, app_data, engine) = setup_fake_workspace(&base.path, &python);
    let mut sidecar = Sidecar::spawn(&python, &app_data);

    // Register + trust the throw-away engine package, then open the project.
    sidecar.result(
        "engine.register",
        json!({ "root": engine.to_string_lossy() }),
    );
    sidecar.result("engine.trust", json!({ "engineId": "fake-conformance" }));
    sidecar.result("project.open", json!({ "path": project.to_string_lossy() }));

    let py_open = sidecar.result("workspace.open", json!({}));
    let mut py_cases = sidecar.result("workspace.get", json!({ "kind": "cases" }));
    let mut py_data = sidecar.result("workspace.get", json!({ "kind": "data" }));
    let py_unit = sidecar.result("workspace.unit", json!({ "uri": "file:pkg/user_test.go" }));
    let py_status = sidecar.result("workspace.status", json!({}));

    // The product no longer binds engines from the project descriptor. Build
    // the host project explicitly with the fake engine so the workspace
    // projections and adapter protocol remain comparable with the sidecar
    // reference, which still has project-level engine binding.
    let root = simplify_path(project.canonicalize().expect("canonical project"));
    let file = super::project::load_project_file(&root)
        .expect("load descriptor")
        .expect("descriptor");
    let fake_manifest = load_manifest(&engine).expect("fake manifest");
    let kinds = fake_manifest.authoring_kinds();
    let kind_refs: Vec<&str> = kinds.iter().map(String::as_str).collect();
    let policy = PathPolicy::build(&root, Some(fake_manifest.root()), &file.roots, &kind_refs)
        .expect("fake policy");
    let host_project = Arc::new(HostProject {
        root: root.clone(),
        file,
        engine: Some(fake_manifest),
        policy,
        app_data: app_data.clone(),
        backups: EditBackups::new(&root),
    });
    let workspace = Arc::new(Workspace::new(host_project, None));
    workspace.start_watching();
    let host_open = workspace.open();
    let mut host_cases = (*workspace.get("cases", None).expect("host cases")).clone();
    let mut host_data = (*workspace.get("data", None).expect("host data")).clone();
    let host_unit = workspace.unit("file:pkg/user_test.go").expect("host unit");
    let host_status = workspace.status();

    // The reference side still marks projections with a per-engine trust flag;
    // the product trusts the bundled engine implicitly and does not carry it.
    for projection in [&mut py_cases, &mut host_cases, &mut py_data, &mut host_data] {
        if let Some(object) = projection.as_object_mut() {
            object.remove("trusted");
        }
    }
    // The projections are the WebView contract: they must match byte for byte.
    assert_eq!(py_cases, host_cases, "cases projection");
    assert_eq!(py_data, host_data, "data projection");
    assert_eq!(py_unit, host_unit, "unit payload");
    assert_eq!(
        sidecar.result("project.roots", json!({})),
        workspace.project_roots(),
        "project.roots"
    );
    let path_values = json!(["tests", "test_data", "missing", "../outside", ""]);
    assert_eq!(
        sidecar.result(
            "project.paths",
            json!({ "path": project.to_string_lossy(), "paths": path_values })
        ),
        crate::project::check_project_paths(&project, path_values.as_array().unwrap())
            .expect("host paths"),
        "project.paths"
    );
    let py_info = sidecar.result("project.info", json!({}));
    let host_info = workspace.project_info();
    let mut py_project = py_info["project"].clone();
    let mut host_project = host_info["project"].clone();
    if let Some(object) = py_project.as_object_mut() {
        object.remove("openedAt");
    }
    if let Some(object) = host_project.as_object_mut() {
        object.remove("openedAt");
    }
    for project in [&mut py_project, &mut host_project] {
        if let Some(object) = project.as_object_mut() {
            // Warnings on the reference side are trust-related; the product no
            // longer has trust state and omits the field.
            object.remove("warnings");
            // These are derived from the engine object and each root's
            // writable flag; the host only sends the authoritative fields.
            object.remove("healthy");
            object.remove("engineRoot");
            object.remove("writableRoots");
        }
        if let Some(git) = project.get_mut("git").and_then(Value::as_object_mut) {
            git.remove("generatedAt");
        }
        // The reference side still reports per-engine trust; the product
        // relies on the bundled engine being app code and carries no trust.
        if let Some(engine) = project.get_mut("engine").and_then(Value::as_object_mut) {
            engine.remove("trusted");
            // The host now folds the complete engine facts into
            // ProjectSummary.engine and dropped project.info.engine. The
            // reference still splits the lean summary from the complete
            // top-level engine, so compare the shared summary fields here and
            // the complete facts below.
            engine.remove("runnable");
            engine.remove("editable");
            engine.remove("capabilities");
        }
        strip_descriptor_engine(project);
    }
    assert_eq!(py_project, host_project, "project.info.project");
    let mut py_config = py_info["config"].clone();
    let mut host_config = host_info["config"].clone();
    for config in [&mut py_config, &mut host_config] {
        if let Some(object) = config.as_object_mut() {
            // The reference side still records engineId; the product no longer
            // has a project-level engine, so that field is not part of the
            // shared contract anymore.
            object.remove("engineId");
        }
    }
    assert_eq!(py_config, host_config, "project.info.config");
    let mut py_engine = py_info["engine"].clone();
    let mut host_engine = host_info["project"]["engine"].clone();
    for engine in [&mut py_engine, &mut host_engine] {
        if let Some(object) = engine.as_object_mut() {
            object.remove("source");
            object.remove("trusted");
        }
    }
    assert_eq!(py_engine, host_engine, "project.info.project.engine");
    assert!(
        host_info.get("engine").is_none(),
        "project.info.engine is folded into project.engine"
    );
    assert!(
        host_info.get("registry").is_none(),
        "the product has no engine registry"
    );
    let mut py_validate = sidecar.result(
        "project.validate",
        json!({ "path": project.to_string_lossy() }),
    );
    let mut host_validate = workspace.validate_project();
    for validation in [&mut py_validate, &mut host_validate] {
        if let Some(object) = validation.as_object_mut() {
            // These were trust-era / duplicated engine fields; the product no
            // longer returns them from validation.
            object.remove("engine");
            object.remove("warnings");
            // The host always reported this legacy field as null and never
            // consumed it. The reference side still shapes a v1 summary in it.
            object.remove("projectFile");
        }
        strip_descriptor_engine(validation);
    }
    assert_eq!(py_validate, host_validate, "project.validate");
    assert_eq!(
        sidecar.result(
            "project.python.detect",
            json!({ "path": project.to_string_lossy() })
        ),
        workspace.detect_python(),
        "project.python.detect"
    );
    // The reference side still resolves an engine by id and reports engine
    // packages with their trust state; the product scans with the resolved
    // engine's language patterns only and never binds/reports engine packages.
    let mut py_scan = sidecar.result(
        "project.scan",
        json!({ "path": project.to_string_lossy(), "engineId": "fake-conformance" }),
    );
    if let Some(object) = py_scan.as_object_mut() {
        object.remove("engineId");
        object.remove("engines");
    }
    let scan_engine = load_manifest(&engine).expect("fake manifest for scan");
    assert_eq!(
        py_scan,
        crate::scan::scan_project(&project, Some(&scan_engine)),
        "project.scan"
    );
    let mut py_draft = sidecar.result(
        "draft.save",
        json!({ "path": "tests/a.py", "text": "hello", "version": "v1" }),
    );
    let mut host_draft = workspace
        .draft_save("tests/a.py", "hello", Some("v1"))
        .expect("host draft save");
    for draft in [&mut py_draft, &mut host_draft] {
        if let Some(draft) = draft.get_mut("draft").and_then(Value::as_object_mut) {
            draft.insert("updatedAt".into(), json!("redacted"));
        }
    }
    assert_eq!(py_draft, host_draft, "draft.save");
    assert_eq!(
        sidecar.result("draft.get", json!({ "path": "tests/a.py" })),
        workspace.draft_get("tests/a.py"),
        "draft.get"
    );
    // Python and the host share the app-data draft directory, so clearing from
    // the host removes the file the sidecar saved; the sidecar's second clear
    // must then report false.
    assert_eq!(
        workspace
            .draft_clear("tests/a.py")
            .expect("host draft clear")["cleared"],
        true,
        "draft.clear (host)"
    );
    assert_eq!(
        sidecar.result("draft.clear", json!({ "path": "tests/a.py" }))["cleared"],
        false,
        "draft.clear (shared store)"
    );
    assert_eq!(
        py_info["state"]["path"], host_info["state"]["path"],
        "project.info.state.path"
    );

    assert_eq!(py_open["workspaceId"], host_open["workspaceId"]);
    assert_eq!(py_open["available"], host_open["available"]);
    assert_eq!(py_open["version"], host_open["version"]);
    assert_eq!(py_open["roots"], host_open["roots"]);
    assert_eq!(py_open["engine"]["id"], host_open["engine"]["id"]);
    assert_eq!(py_open["engine"]["profile"], host_open["engine"]["profile"]);
    assert_eq!(py_open["engine"]["root"], host_open["engine"]["root"]);
    assert!(
        host_open.get("engineRoot").is_none(),
        "workspace.open keeps the engine root only under engine"
    );

    assert_eq!(py_status["available"], host_status["available"]);
    assert_eq!(py_status["counts"], host_status["counts"]);
    assert_eq!(py_status["version"], host_status["version"]);
    assert_eq!(py_status["engine"], host_status["engine"]);
    assert_eq!(py_status["executionMode"], host_status["executionMode"]);

    // -- workspace.data.rows: the only lazy-row entry point ------------------
    let py_rows = sidecar.result(
        "workspace.data.rows",
        json!({ "ids": ["testdata/users.csv#create"], "limit": 2 }),
    );
    let host_rows = workspace
        .data_rows(&["testdata/users.csv#create".to_string()], 0, 2)
        .expect("host rows");
    assert_eq!(py_rows, host_rows, "data.rows");

    // -- workspace.refresh: same delta shape and version bumps ---------------
    let py_refresh = sidecar.result("workspace.refresh", json!({ "kinds": ["data"] }));
    let host_refresh = workspace
        .refresh_delta(Some(&["data".to_string()]))
        .expect("host refresh");
    assert_eq!(py_refresh["reason"], host_refresh["reason"]);
    assert_eq!(py_refresh["changed"], host_refresh["changed"]);
    assert_eq!(py_refresh["versions"], host_refresh["versions"]);

    // A refresh clears the kind; the next get re-analyzes to the same content.
    let host_again = workspace.get("cases", None).expect("cases after refresh");
    assert_eq!(host_again["units"], py_cases["units"]);

    // -- workspace.runs: the Python host writes the ledger, Rust reads it ------
    let junit_dir = project.join(".autotest").join("import-junit");
    std::fs::create_dir_all(&junit_dir).expect("junit dir");
    std::fs::write(
        junit_dir.join("junit.xml"),
        r#"<?xml version="1.0" encoding="UTF-8"?>
<testsuite name="suite" tests="2" failures="1" errors="0" skipped="0">
  <testcase classname="pkg.user" name="TestCreateUser" time="0.01"/>
  <testcase classname="pkg.user" name="TestListUsers" time="0.02">
    <failure message="boom">trace</failure>
  </testcase>
</testsuite>
"#,
    )
    .expect("junit xml");
    let py_imported = sidecar.result(
        "run.import",
        json!({ "dir": junit_dir.to_string_lossy(), "label": "parity" }),
    );
    let py_runs = sidecar.result("workspace.runs", json!({}));
    let host_runs = workspace.runs(50, None);
    assert_eq!(
        without_generated_at(&py_runs),
        without_generated_at(&host_runs),
        "workspace.runs"
    );

    // -- workspace.status: the facts the status page reads -------------------
    let py_status = sidecar.result("workspace.status", json!({}));
    let host_status = workspace.status();
    for key in [
        "available",
        "counts",
        "version",
        "engine",
        "executionMode",
        "diagnostics",
    ] {
        assert_eq!(py_status[key], host_status[key], "status.{key}");
    }
    assert!(
        host_status.get("trust").is_none(),
        "the product carries no engine trust state"
    );
    assert_eq!(
        py_status["watch"]["watching"], host_status["watch"]["watching"],
        "status.watch.watching"
    );
    assert_eq!(
        py_status["ledger"]["runs"], host_status["ledger"]["runs"],
        "status.ledger.runs"
    );
    for key in ["state", "loaded", "engine", "protocol", "diagnostics"] {
        assert_eq!(
            py_status["analyzer"][key], host_status["analyzer"][key],
            "status.analyzer.{key}"
        );
    }

    // -- run.import: Rust writes the same record into its own ledger ----------
    let host_app_data = base.path.join("host-appdata");
    let host_imported = crate::run::import_results(
        workspace.project().engine.as_ref().expect("host engine"),
        &project,
        &workspace.index().case_payloads(),
        &host_app_data,
        &junit_dir,
        "parity",
    )
    .expect("host import");
    assert_eq!(
        without_volatile(&py_imported),
        without_volatile(&host_imported),
        "run.import"
    );

    // -- run.status / run.log for the imported run ---------------------------
    let host_run_id = host_imported["id"].as_str().expect("host run id");
    let py_run_id = py_imported["id"].as_str().expect("python run id");
    let mut py_status = sidecar.result("run.status", json!({ "runId": py_run_id }));
    py_status["runId"] = json!("RUN");
    let mut host_status =
        crate::run::run_status(&host_app_data, "fake-conformance", host_run_id, false)
            .expect("host run status");
    host_status["runId"] = json!("RUN");
    assert_eq!(
        without_volatile(&py_status),
        without_volatile(&host_status),
        "run.status"
    );
    // The log tail remains available only on explicit request.
    let mut py_status_tail = sidecar.result(
        "run.status",
        json!({ "runId": py_run_id, "includeTail": true }),
    );
    py_status_tail["runId"] = json!("RUN");
    let mut host_status_tail =
        crate::run::run_status(&host_app_data, "fake-conformance", host_run_id, true)
            .expect("host run status with tail");
    host_status_tail["runId"] = json!("RUN");
    assert_eq!(
        without_volatile(&py_status_tail),
        without_volatile(&host_status_tail),
        "run.status includeTail"
    );
    let mut py_log = sidecar.result("run.log", json!({ "runId": py_run_id }));
    py_log["runId"] = json!("RUN");
    let mut host_log =
        crate::run::run_log(&host_app_data, "fake-conformance", host_run_id).expect("host run log");
    host_log["runId"] = json!("RUN");
    assert_eq!(py_log, host_log, "run.log");
    let py_attachment = sidecar.result(
        "run.attachment",
        json!({ "runId": py_run_id, "path": "results/junit.xml" }),
    );
    let host_attachment = crate::run::run_attachment(
        &host_app_data,
        "fake-conformance",
        host_run_id,
        "results/junit.xml",
    )
    .expect("host attachment");
    assert_eq!(py_attachment, host_attachment, "run.attachment");

    // -- run.start (command mode): the live record matches Python ------------
    let py_start = sidecar.result(
        "run.start",
        json!({ "targets": [], "label": "parity-live" }),
    );
    let py_live_id = py_start["runId"]
        .as_str()
        .expect("python live run id")
        .to_string();
    let mut py_live = Value::Null;
    for _ in 0..200 {
        let status = sidecar.result("run.status", json!({ "runId": py_live_id }));
        if status["state"] != json!("running") {
            py_live = status;
            break;
        }
        std::thread::sleep(std::time::Duration::from_millis(50));
    }
    assert_ne!(py_live, Value::Null, "python live run finished");

    let service = crate::run::RunService::new(
        project.clone(),
        base.path.join("host-live-appdata"),
        workspace.project().engine.clone().expect("host engine"),
        python.clone(),
        workspace.index().case_payloads(),
        None,
        None,
    );
    let host_start = service
        .start(&json!({ "targets": [], "label": "parity-live" }))
        .expect("host live start");
    let host_live_id = host_start["runId"].as_str().expect("host live run id");
    let mut host_live = Value::Null;
    for _ in 0..200 {
        let status = service
            .status(host_live_id, false)
            .expect("host live status");
        if status["state"] != json!("running") {
            host_live = status;
            break;
        }
        std::thread::sleep(std::time::Duration::from_millis(50));
    }
    assert_ne!(host_live, Value::Null, "host live run finished");
    assert_eq!(
        normalized_live(&py_live),
        normalized_live(&host_live),
        "run.start"
    );

    // -- run.list / run.latest against the same ledger -----------------------
    assert_eq!(
        sidecar.result("run.list", json!({ "limit": 20 })),
        workspace.recent_runs(20),
        "run.list"
    );
    assert_eq!(
        sidecar.result("run.latest", json!({})),
        workspace.latest_run(),
        "run.latest"
    );

    // -- project.config.set: same store + descriptor result ------------------
    let roots_value = py_info["project"]["projectFileV2"]["roots"].clone();
    let py_config = sidecar.result(
        "project.config.set",
        json!({ "engineId": "fake-conformance", "roots": roots_value }),
    );
    let host_config = workspace
        .save_project_config(roots_value.as_array().expect("roots"), None)
        .expect("host config set");
    assert_eq!(
        normalized_config(&py_config),
        normalized_config(&host_config),
        "project.config.set"
    );
    let py_open = sidecar.result(
        "project.open",
        json!({ "path": project.to_string_lossy(), "save": false }),
    );
    let mut py_summary = py_open["project"].clone();
    let mut host_summary = workspace.project_summary();
    for summary in [&mut py_summary, &mut host_summary] {
        if let Some(object) = summary.as_object_mut() {
            object.remove("openedAt");
            // A failed sidecar state write is environment noise; the project
            // facts are what this comparison pins.
            object.remove("warnings");
            object.remove("healthy");
            object.remove("engineRoot");
            object.remove("writableRoots");
            if let Some(git) = object.get_mut("git").and_then(Value::as_object_mut) {
                git.remove("generatedAt");
            }
            if let Some(engine) = object.get_mut("engine").and_then(Value::as_object_mut) {
                engine.remove("trusted");
                // The host exposes the complete engine facts in the summary;
                // the reference keeps only the lean subset at this position.
                engine.remove("runnable");
                engine.remove("editable");
                engine.remove("capabilities");
            }
        }
        strip_descriptor_engine(summary);
    }
    assert_eq!(py_summary, host_summary, "project.open.project");

    workspace.close();
}

/// Drop volatile timestamps so two producers can be compared byte for byte.
fn without_generated_at(value: &Value) -> Value {
    match value {
        Value::Object(map) => Value::Object(
            map.iter()
                .filter(|(key, _value)| key.as_str() != "generatedAt")
                .map(|(key, value)| (key.clone(), without_generated_at(value)))
                .collect(),
        ),
        Value::Array(items) => Value::Array(items.iter().map(without_generated_at).collect()),
        other => other.clone(),
    }
}

/// The id and timestamps differ by construction; everything else must match.
fn without_volatile(value: &Value) -> Value {
    const VOLATILE: [&str; 5] = ["generatedAt", "id", "startedAt", "finishedAt", "importedAt"];
    match value {
        Value::Object(map) => Value::Object(
            map.iter()
                .filter(|(key, _value)| !VOLATILE.contains(&key.as_str()))
                .map(|(key, value)| (key.clone(), without_volatile(value)))
                .collect(),
        ),
        Value::Array(items) => Value::Array(items.iter().map(without_volatile).collect()),
        other => other.clone(),
    }
}

/// Live runs differ in id/timestamps/command/log path/duration; everything the
/// run center reads must still match.
fn normalized_live(value: &Value) -> Value {
    let mut value = value.clone();
    if let Value::Object(map) = &mut value {
        for key in [
            "id",
            "runId",
            "startedAt",
            "finishedAt",
            "log",
            "command",
            "durationMs",
        ] {
            map.remove(key);
        }
    }
    value
}

/// Timestamps differ between two writes; the persisted facts must not.
fn normalized_config(value: &Value) -> Value {
    let mut value = value.clone();
    if let Some(object) = value.as_object_mut() {
        object.remove("updatedAt");
        object.remove("engineId");
        if let Some(config) = object.get_mut("config").and_then(Value::as_object_mut) {
            config.remove("updatedAt");
            config.remove("engineId");
        }
    }
    value
}

/// The reference side still writes legacy engine metadata into descriptor
/// summaries. The product ignores it, so drop it before comparing.
fn strip_descriptor_engine(value: &mut Value) {
    for key in ["projectFile", "projectFileV2"] {
        if let Some(file) = value.get_mut(key).and_then(Value::as_object_mut) {
            file.remove("engine");
        }
    }
}
