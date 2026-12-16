use super::run_command::build_plan;
use super::run_command::keep_env;
use super::*;
use crate::ledger::Ledger;
use std::path::PathBuf;

fn temp_dir(label: &str) -> PathBuf {
    static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
    let path = std::env::temp_dir().join(format!(
        "autotest-host-run-{label}-{}-{}",
        std::process::id(),
        COUNTER.fetch_add(1, std::sync::atomic::Ordering::SeqCst)
    ));
    std::fs::create_dir_all(&path).expect("temp dir");
    path
}

fn manifest() -> EngineManifest {
    crate::manifest::parse_manifest_text(
        r#"schemaVersion: 2
id: "run-demo"
kind: "installed"
protocol: "2.1"
language: { id: "python", extensions: [".py"] }
runtime: { kind: "python" }
execution:
  mode: "command"
  argv: ["{python}", "-m", "pytest"]
  results:
    format: "junit"
    dir: ".autotest/results"
authoring:
  roots:
    - rootKind: "testCase"
"#,
        Path::new("autotest.engine.yaml"),
    )
    .expect("manifest")
}

const JUNIT: &str = r#"<?xml version="1.0" encoding="UTF-8"?>
<testsuites>
  <testsuite name="suite">
    <testcase classname="pkg.user" name="TestCreateUser" time="0.01">
      <system-out>hello</system-out>
    </testcase>
    <testcase classname="pkg.user" name="TestListUsers" time="0.02">
      <failure message="boom">trace</failure>
    </testcase>
    <testcase classname="pkg.order" name="TestCreateOrder" time="0.03">
      <skipped message="later"/>
    </testcase>
  </testsuite>
</testsuites>
"#;

#[test]
fn parses_statuses_durations_and_output() {
    let directory = temp_dir("parse");
    std::fs::write(directory.join("junit.xml"), JUNIT).expect("junit");
    let entries = parse_junit(&directory).expect("parse");
    assert_eq!(entries.len(), 3);
    assert_eq!(entries[0]["status"], "passed");
    assert_eq!(entries[0]["durationMs"], 10);
    assert_eq!(entries[0]["stdout"], "hello");
    assert_eq!(entries[1]["status"], "failed");
    assert_eq!(entries[1]["message"], "boom");
    assert_eq!(entries[1]["details"], "trace");
    assert_eq!(entries[2]["status"], "skipped");
    assert_eq!(
        entries[2]["resultKeys"][0],
        "junit:pkg.order#TestCreateOrder"
    );
    let _ = std::fs::remove_dir_all(&directory);
}

#[test]
fn rejects_mismatched_xml_tags() {
    let directory = temp_dir("bad-xml");
    std::fs::write(
        directory.join("junit.xml"),
        "<testsuite><testcase name=\"x\"></testsuite>",
    )
    .expect("junit");
    let error = parse_junit(&directory).expect_err("mismatched tags");
    assert_eq!(error.code, "E_RESULTS");
    let _ = std::fs::remove_dir_all(&directory);
}

#[test]
fn joins_by_key_alias_and_title() {
    let cases = vec![
        json!({
            "key": "pkg.user.TestCreateUser",
            "title": "test create user",
            "locator": { "uri": "pkg/user_test.py" },
            "resultKeys": ["junit:pkg.user#TestCreateUser"],
        }),
        json!({
            "key": "pkg.user.TestListUsers",
            "title": "TestListUsers",
            "locator": { "uri": "pkg/user_test.py" },
            "resultKeys": [],
        }),
    ];
    let entries = vec![
        json!({
            "resultKeys": ["junit:pkg.user#TestCreateUser"],
            "title": "TestCreateUser",
            "file": "pkg/user_test.py",
            "status": "passed",
            "durationMs": 10,
        }),
        json!({
            "resultKeys": [],
            "title": "TestListUsers[1]",
            "file": "pkg/user_test.py",
            "status": "failed",
            "durationMs": 20,
        }),
        json!({
            "resultKeys": ["junit:other#Nope"],
            "title": "Nope",
            "status": "passed",
            "durationMs": 1,
        }),
    ];
    let join = join_results(
        &cases,
        &entries,
        &["key".into(), "resultKeys".into(), "title".into()],
    );
    assert_eq!(join.matched.len(), 2);
    assert_eq!(join.unmatched.len(), 1);
    assert_eq!(join.matched[0]["matchedBy"], "alias");
    assert_eq!(join.matched[1]["matchedBy"], "heuristic");
    let counts = results_counts(&entries, &join);
    assert_eq!(counts["total"], 3);
    assert_eq!(counts["passed"], 1);
    assert_eq!(counts["failed"], 1);
    assert_eq!(counts["unmatched"], 1);
}

#[test]
fn ambiguous_title_matches_are_left_unmatched() {
    let cases = vec![
        json!({
            "key": "pkg.user#one",
            "title": "same title",
            "locator": { "uri": "pkg/user_test.py" },
            "resultKeys": [],
        }),
        json!({
            "key": "pkg.user#two",
            "title": "same title",
            "locator": { "uri": "pkg/user_test.py" },
            "resultKeys": [],
        }),
    ];
    let entries = vec![json!({
        "resultKeys": [],
        "title": "same title",
        "file": "pkg/user_test.py",
        "status": "passed",
    })];
    let join = join_results(
        &cases,
        &entries,
        &["key".into(), "resultKeys".into(), "title".into()],
    );
    assert!(join.matched.is_empty());
    assert_eq!(join.unmatched.len(), 1);
}

#[test]
fn rejects_an_explicit_target_list_larger_than_the_batch_limit() {
    let base = temp_dir("many-targets");
    let targets: Vec<String> = (0..101)
        .map(|index| format!("tests/test_{index}.py"))
        .collect();
    let error = build_plan(&manifest(), &base, "python", &targets, &json!({}), None)
        .err()
        .expect("101 targets must be rejected");
    assert_eq!(error.code, "E_VALIDATION");
    assert!(error.message.contains("最多运行 100"));
    let _ = std::fs::remove_dir_all(&base);
}

#[test]
fn imports_a_results_directory_into_the_ledger() {
    let base = temp_dir("import");
    let project = base.join("project");
    let app_data = base.join("appdata");
    let results = project.join(".autotest").join("results");
    std::fs::create_dir_all(&results).expect("results dir");
    std::fs::write(results.join("junit.xml"), JUNIT).expect("junit");

    let manifest = manifest();
    let run =
        import_results(&manifest, &project, &[], &app_data, &results, "nightly").expect("import");
    assert_eq!(run["source"], "import");
    assert_eq!(run["mode"], "import");
    assert_eq!(run["status"], "passed");
    assert_eq!(run["importedFrom"], ".autotest/results");
    assert_eq!(run["results"]["format"], "junit");
    assert_eq!(run["counts"]["total"], 3);
    assert_eq!(run["counts"]["unmatched"], 3);
    assert_eq!(run["artifacts"]["mode"], "copy");
    assert_eq!(run["artifacts"]["files"], 1);

    let run_id = run["id"].as_str().expect("run id");
    assert!(run_record_path(&app_data, "run-demo", run_id).is_file());
    let index = Ledger::new(&app_data, "run-demo").index(50, None);
    assert_eq!(index["index"]["runs"].as_array().map(Vec::len), Some(1));
    assert_eq!(index["index"]["runs"][0]["label"], "nightly");
    let status = run_status(&app_data, "run-demo", run_id, false).expect("status");
    assert_eq!(status["status"], "passed");
    assert!(status.get("logTail").is_none());
    assert!(status.get("logLines").is_none());
    let status = run_status(&app_data, "run-demo", run_id, true).expect("status with tail");
    assert_eq!(status["logTail"], json!([]));
    assert_eq!(status["logLines"], 0);
    let log = run_log(&app_data, "run-demo", run_id).expect("log");
    assert_eq!(log["text"], "");
    assert_eq!(log["lines"], 0);
    assert!(log.get("chars").is_none());
    let attachment =
        run_attachment(&app_data, "run-demo", run_id, "results/junit.xml").expect("attachment");
    assert_eq!(attachment["mime"], "text/xml");
    let encoded = attachment["base64"].as_str().expect("base64");
    assert!(encoded.starts_with("PD94bWw"));
    let traversal = run_attachment(&app_data, "run-demo", run_id, "../x");
    assert_eq!(traversal.expect_err("traversal").code, "E_OUTSIDE_ROOT");
    let missing = run_attachment(&app_data, "run-demo", run_id, "results/nope.png");
    assert_eq!(missing.expect_err("missing").code, "E_NOT_FOUND");
    let _ = std::fs::remove_dir_all(&base);
}

#[test]
fn an_empty_results_directory_is_a_successful_import() {
    let base = temp_dir("empty");
    let project = base.join("project");
    let results = project.join(".autotest").join("results");
    std::fs::create_dir_all(&results).expect("results dir");
    let run = import_results(
        &manifest(),
        &project,
        &[],
        &base.join("appdata"),
        &results,
        "",
    )
    .expect("import");
    assert_eq!(run["counts"]["total"], 0);
    assert_eq!(run["cases"], json!([]));
    let _ = std::fs::remove_dir_all(&base);
}

#[test]
fn a_missing_results_directory_is_a_successful_empty_import() {
    let base = temp_dir("missing");
    let project = base.join("project");
    std::fs::create_dir_all(&project).expect("project");
    let run = import_results(
        &manifest(),
        &project,
        &[],
        &base.join("appdata"),
        &project.join(".autotest").join("does-not-exist"),
        "",
    )
    .expect("missing import");
    assert_eq!(run["counts"]["total"], 0);
    assert!(run.get("artifacts").is_none());
    let _ = std::fs::remove_dir_all(&base);
}

#[test]
fn import_rejects_a_non_junit_format() {
    let mut manifest = manifest();
    manifest.execution.results.as_mut().expect("results").format = "allure".to_string();
    let base = temp_dir("format");
    let error = import_results(&manifest, &base, &[], &base.join("appdata"), &base, "")
        .expect_err("non-junit");
    assert_eq!(error.code, "E_UNSUPPORTED");
    let _ = std::fs::remove_dir_all(&base);
}

#[test]
fn env_whitelist_matches_prefixes_case_insensitively() {
    assert!(keep_env("HTTP_PROXY"));
    assert!(keep_env("http_proxy"));
    assert!(keep_env("PATH"));
    assert!(keep_env("pythonpath"));
    assert!(!keep_env("SECRET_TOKEN"));
}

#[test]
fn set_cases_replaces_the_catalog_snapshot() {
    let base = temp_dir("cases");
    let service = RunService::new(
        base.join("project"),
        base.join("appdata"),
        manifest(),
        "python".into(),
        Vec::new(),
        None,
        None,
    );
    assert!(service.cases_snapshot().is_empty());
    service.set_cases(vec![json!({ "key": "pkg#new" })]);
    assert_eq!(service.cases_snapshot()[0]["key"], "pkg#new");
    let _ = std::fs::remove_dir_all(&base);
}

#[cfg(windows)]
#[test]
fn runs_a_windows_batch_file_through_cmd() {
    let base = temp_dir("cmd");
    let project = base.join("project");
    std::fs::create_dir_all(&project).expect("project");
    std::fs::write(
            project.join("script.py"),
            r#"import pathlib
d = pathlib.Path(".autotest/results")
d.mkdir(parents=True, exist_ok=True)
(d / "junit.xml").write_text('<testsuite tests="1"><testcase classname="pkg" name="cmd" time="0.01"/></testsuite>')
print("from batch")
"#,
        )
        .expect("script");
    std::fs::write(project.join("run.cmd"), "@echo off\r\npython script.py\r\n").expect("batch");
    let text = r#"schemaVersion: 2
id: "cmd-demo"
kind: "installed"
protocol: "2.1"
language: { id: "python", extensions: [".py"] }
runtime: { kind: "python" }
execution:
  mode: "command"
  argv: ["run.cmd"]
  results:
    format: "junit"
    dir: ".autotest/results"
authoring:
  roots:
    - rootKind: "testCase"
"#;
    let manifest = crate::manifest::parse_manifest_text(text, Path::new("autotest.engine.yaml"))
        .expect("manifest");
    let service = RunService::new(
        project,
        base.join("appdata"),
        manifest,
        "python".into(),
        Vec::new(),
        None,
        None,
    );
    let started = service
        .start(&json!({ "label": "cmd", "timeoutSec": 10 }))
        .expect("start");
    let run_id = started["runId"].as_str().expect("run id");
    let status = wait_for(&service, run_id);
    assert_eq!(status["state"], "succeeded", "{status}");
    assert_eq!(status["counts"]["total"], 1);
    let command = status["command"].as_array().expect("command");
    assert_eq!(command[1], "/d");
    assert_eq!(command[2], "/s");
    assert_eq!(command[3], "/c");
    let _ = std::fs::remove_dir_all(&base);
}

#[cfg(windows)]
#[test]
fn job_object_terminates_descendants_without_taskkill() {
    use std::io::{BufRead, BufReader};
    use std::process::{Command, Stdio};

    let base = temp_dir("job");
    let marker = base.join("survivor.txt");
    let child_script = base.join("child.py");
    let root_script = base.join("root.py");
    std::fs::write(
        &child_script,
        "import pathlib, sys, time\ntime.sleep(1.5)\npathlib.Path(sys.argv[1]).write_text('alive')\n",
    )
    .expect("child script");
    std::fs::write(
        &root_script,
        "import subprocess, sys, time\nsubprocess.Popen([sys.executable, sys.argv[1], sys.argv[2]])\nprint('spawned', flush=True)\ntime.sleep(30)\n",
    )
    .expect("root script");
    let mut child = Command::new("python")
        .arg("-u")
        .arg(&root_script)
        .arg(&child_script)
        .arg(&marker)
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .expect("python");
    let Some(job) = ProcessJob::attach(&child) else {
        let _ = child.kill();
        let _ = child.wait();
        panic!("Windows job object could not be attached");
    };
    let stdout = child.stdout.take().expect("stdout");
    let mut line = String::new();
    BufReader::new(stdout)
        .read_line(&mut line)
        .expect("spawned line");
    assert_eq!(line.trim(), "spawned");
    assert!(job.terminate(), "terminate job");
    let _ = child.wait();
    drop(job);
    std::thread::sleep(Duration::from_millis(2000));
    assert!(
        !marker.exists(),
        "a descendant survived the job termination"
    );
    let _ = std::fs::remove_dir_all(&base);
}

#[test]
fn wake_keeps_cancel_and_finish_signals_until_the_worker_reads_them() {
    let wake = Wake::new();
    let seen = wake.revision();
    wake.cancel();
    assert!(wake.is_cancelled());
    assert_ne!(wake.wait_change(seen, None), seen);

    let seen = wake.revision();
    // Deliberately set before waiting: the revision check must make the
    // notification sticky, just like a notification that arrives during wait.
    wake.finish();
    assert!(wake.is_finished());
    let woken = wake.wait_change(seen, None);
    assert_ne!(woken, seen);
    assert_eq!(
        wake.wait_change(woken, Some(Instant::now() + Duration::from_millis(1))),
        woken
    );
}

#[test]
fn wake_releases_a_blocked_worker_as_soon_as_finish_arrives() {
    let wake = Wake::new();
    let seen = wake.revision();
    let signal = wake.clone();
    let sender = std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(40));
        signal.finish();
    });
    let woken = wake.wait_change(seen, Some(Instant::now() + Duration::from_secs(2)));
    sender.join().expect("sender");
    assert_ne!(woken, seen);
    assert!(wake.is_finished());
}

#[cfg(any(windows, unix))]
#[test]
fn process_handle_terminates_after_child_moves_to_a_waiter() {
    use std::process::{Command, Stdio};

    let Ok(mut child) = Command::new("python")
        .args(["-c", "import time; time.sleep(30)"])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
    else {
        eprintln!("skip: python unavailable");
        return;
    };
    let handle = ProcessHandle::from_child(&child).expect("process handle");
    assert!(
        handle.terminate(),
        "terminate through the duplicated handle"
    );
    let status = child.wait().expect("wait after termination");
    assert!(!status.success(), "terminated child must not succeed");
}

fn live_manifest(script: &str) -> EngineManifest {
    let text = format!(
        r#"schemaVersion: 2
id: "run-demo"
kind: "installed"
protocol: "2.1"
language: {{ id: "python", extensions: [".py"] }}
runtime: {{ kind: "python" }}
execution:
  mode: "command"
  argv:
    - "{{python}}"
    - "-c"
    - |
{script}
  results:
    format: "junit"
    dir: ".autotest/results"
authoring:
  roots:
    - rootKind: "testCase"
"#
    );
    crate::manifest::parse_manifest_text(&text, Path::new("autotest.engine.yaml"))
        .expect("live manifest")
}

fn wait_for(service: &RunService, run_id: &str) -> Value {
    for _ in 0..200 {
        let status = service.status(run_id, true).expect("status");
        if status["state"] != json!("running") {
            return status;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    panic!("run did not finish");
}

#[test]
fn starts_a_command_and_writes_a_live_run() {
    let base = temp_dir("live");
    let project = base.join("project");
    std::fs::create_dir_all(&project).expect("project");
    let script = r#"      import pathlib
      d = pathlib.Path(".autotest/results")
      d.mkdir(parents=True, exist_ok=True)
      (d / "junit.xml").write_text('<testsuite tests="1"><testcase classname="pkg.user" name="TestLive" time="0.02"/></testsuite>')
      print("hello from run")"#;
    let events: Arc<Mutex<Vec<Value>>> = Arc::new(Mutex::new(Vec::new()));
    let sink_events = events.clone();
    let sink: EventSink = Some(Arc::new(move |event: &str, payload: Value| {
        sink_events
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .push(json!({ "event": event, "payload": payload }));
    }));
    let service = RunService::new(
        project,
        base.join("appdata"),
        live_manifest(script),
        "python".into(),
        vec![json!({
            "key": "pkg.user#TestLive",
            "title": "TestLive",
            "locator": { "uri": "pkg/user_test.py" },
            "resultKeys": ["junit:pkg.user#TestLive"],
        })],
        sink,
        None,
    );
    let started = service
        .start(&json!({ "label": "live", "env": "dev" }))
        .expect("start");
    let run_id = started["runId"].as_str().expect("run id");
    assert_eq!(started["state"], "running");
    let status = wait_for(&service, run_id);
    assert_eq!(status["state"], "succeeded", "{status}");
    assert_eq!(status["status"], "passed");
    assert_eq!(status["counts"]["total"], 1);
    assert_eq!(status["env"], "dev");
    assert_eq!(status["cases"][0]["key"], "pkg.user#TestLive");
    let tail = status["logTail"].as_array().expect("log tail");
    assert!(tail.iter().any(|line| line == "hello from run"));
    let status = service.status(run_id, false).expect("status without tail");
    assert_eq!(status["state"], "succeeded");
    assert!(status.get("logTail").is_none());
    assert!(status.get("logLines").is_none());
    let log = service.log(run_id);
    assert!(log["text"].as_str().unwrap().contains("hello from run"));
    assert_eq!(log["lines"], 1);
    assert!(log.get("chars").is_none());
    let index = Ledger::new(&base.join("appdata"), "run-demo").index(50, None);
    assert_eq!(index["index"]["runs"].as_array().map(Vec::len), Some(1));
    let events = events.lock().unwrap();
    assert!(events.iter().any(|event| event["event"] == "run.finished"));
    let _ = std::fs::remove_dir_all(&base);
}

#[test]
fn a_second_start_is_busy_and_cancel_stops_the_run() {
    let base = temp_dir("cancel");
    let project = base.join("project");
    std::fs::create_dir_all(&project).expect("project");
    let script = "      import time\n      time.sleep(30)";
    let service = RunService::new(
        project,
        base.join("appdata"),
        live_manifest(script),
        "python".into(),
        Vec::new(),
        None,
        None,
    );
    let started = service.start(&json!({})).expect("start");
    let run_id = started["runId"].as_str().expect("run id");
    let plain = service.status(run_id, false).expect("plain status");
    assert_eq!(plain["state"], "running");
    assert!(plain.get("logTail").is_none());
    assert!(plain.get("logLines").is_none());
    let busy = service.start(&json!({})).expect_err("busy");
    assert_eq!(busy.code, "E_RUN_BUSY");
    std::thread::sleep(Duration::from_millis(300));
    let canceled = service.cancel(run_id).expect("cancel");
    assert_eq!(canceled["state"], "canceling");
    let status = wait_for(&service, run_id);
    assert_eq!(status["state"], "canceled", "{status}");
    let _ = std::fs::remove_dir_all(&base);
}

#[test]
fn command_timeout_terminates_the_waited_child() {
    let base = temp_dir("timeout");
    let project = base.join("project");
    std::fs::create_dir_all(&project).expect("project");
    let script = "      import time\n      time.sleep(30)";
    let service = RunService::new(
        project,
        base.join("appdata"),
        live_manifest(script),
        "python".into(),
        Vec::new(),
        None,
        None,
    );
    let started = service.start(&json!({ "timeoutSec": 1 })).expect("start");
    let run_id = started["runId"].as_str().expect("run id");
    let at = Instant::now();
    let status = wait_for(&service, run_id);
    assert_eq!(status["state"], "canceled", "{status}");
    assert!(
        at.elapsed() < Duration::from_secs(8),
        "timeout took too long"
    );
    let _ = std::fs::remove_dir_all(&base);
}

#[test]
fn adapter_mode_runs_through_the_analyzer_process() {
    let fake = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("sidecar")
        .join("conformance")
        .join("fake_adapter.py");
    if !fake.is_file() {
        eprintln!("skip: fake_adapter.py unavailable");
        return;
    }
    let fake = fake.to_string_lossy().replace('\\', "/");
    let text = format!(
        r#"schemaVersion: 2
id: "adapter-demo"
kind: "installed"
protocol: "2.1"
language: {{ id: "python", extensions: [".py"] }}
runtime: {{ kind: "python" }}
analysis:
  adapter:
    command: ["{{python}}", "{fake}"]
  provides: ["cases", "data"]
  schema: 1
execution:
  mode: "adapter"
  cwd: "."
authoring:
  roots:
    - rootKind: "testCase"
"#
    );
    let manifest = crate::manifest::parse_manifest_text(&text, Path::new("autotest.engine.yaml"))
        .expect("adapter manifest");
    let base = temp_dir("adapter");
    let project = base.join("project");
    std::fs::create_dir_all(&project).expect("project");
    std::fs::write(project.join("note.txt"), "adapter note").expect("note");
    let supervisor = crate::supervisor::AdapterSupervisor::default();
    let service = RunService::new(
        project,
        base.join("appdata"),
        manifest,
        "python".into(),
        Vec::new(),
        None,
        Some(supervisor.clone()),
    );
    let started = service
        .start(&json!({ "targets": [], "label": "adapter", "timeoutSec": 2 }))
        .expect("adapter start");
    let run_id = started["runId"].as_str().expect("run id");
    let status = wait_for(&service, run_id);
    assert_eq!(status["state"], "succeeded", "{status}");
    assert_eq!(status["mode"], "adapter");
    assert_eq!(status["counts"]["total"], 1);
    assert_eq!(status["cases"][0]["key"], "pkg/user.TestCreateUser");
    assert_eq!(status["attachments"][0]["path"], "attachments/note.txt");
    assert_eq!(
        status["cases"][0]["attachments"][0]["path"],
        "attachments/case.txt"
    );
    assert_eq!(
        status["cases"][0]["steps"][0]["attachments"][0]["path"],
        "attachments/body.json"
    );
    let attachment = crate::run::run_attachment(
        &base.join("appdata"),
        "adapter-demo",
        run_id,
        "attachments/note.txt",
    )
    .expect("adapter attachment");
    assert_eq!(attachment["mime"], "text/plain");
    let tail = status["logTail"].as_array().expect("log tail");
    assert!(tail.iter().any(|line| line == "adapter log"));
    let index = Ledger::new(&base.join("appdata"), "adapter-demo").index(50, None);
    assert_eq!(index["index"]["runs"].as_array().map(Vec::len), Some(1));
    supervisor.shutdown();
    let _ = std::fs::remove_dir_all(&base);
}
