"""Run service v2 over RPC: async start/status/cancel, ledger, import."""

from __future__ import annotations

import base64
import sys
import time
from pathlib import Path

import pytest

from autotest_core.errors import RpcError
from autotest_core.methods import build_registry
from autotest_core.services.project import open_project
from tests.helpers import make_context, new_temp_dir, write_project_file

FAKE_ADAPTER = Path(__file__).resolve().parents[1] / "conformance" / "fake_adapter.py"

REPORT = """import pathlib, sys
print("run output")
out = pathlib.Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
(out / "junit.xml").write_text('''<testsuite>
  <testcase classname="tests/user" name="TestA" time="0.1" file="tests/user_test.go"/>
</testsuite>''', encoding="utf-8")
"""

SLEEP = """import time
time.sleep(30)
"""

CASE_UNIT = {
    "kind": "case",
    "uri": "tests/user_test.go",
    "version": "v1",
    "payload": {
        "cases": [
            {
                "key": "tests/user.TestA",
                "title": "TestA",
                "locator": {"uri": "tests/user_test.go", "line": 1},
                "resultKeys": ["junit:tests/user#TestA"],
                "traits": {},
            }
        ]
    },
}


def make_project(script_body: str = REPORT, *, artifacts: str = "copy"):
    root = new_temp_dir() / "project"
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "user_test.go").write_text("package tests", encoding="utf-8")
    script = root / "report.py"
    script.write_text(script_body, encoding="utf-8")
    write_project_file(
        root,
        'schemaVersion: 2\nengine: { id: "run-engine" }\n'
        'roots: [{ id: "cases", kind: "testCase", path: "tests" }]\n',
    )
    (root / "autotest.engine.yaml").write_text(
        f"""
schemaVersion: 2
id: "run-engine"
version: "1.0.0"
kind: "project"
protocol: "2.1"
language: {{ id: "go", extensions: [".go"] }}
runtime: {{ kind: "go" }}
execution:
  mode: "command"
  argv: ["{sys.executable.replace(chr(92), "/")}", "{script.name}", "{{resultsDir}}"]
  results: {{ format: "junit", dir: "out/junit", clean: "run", artifacts: "{artifacts}" }}
analysis:
  adapter: {{ command: ["{sys.executable.replace(chr(92), "/")}", "{str(FAKE_ADAPTER).replace(chr(92), "/")}"] }}
  provides: ["cases"]
""",
        encoding="utf-8",
    )
    context = make_context(new_temp_dir())
    open_project(context, str(root))
    build_registry().invoke("engine.trust", context, {"engineId": "run-engine"})
    context.workspace_v2.apply([CASE_UNIT])
    return root, context


def wait_for(registry, context, run_id: str, expected: set[str], timeout: float = 15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = registry.invoke("run.status", context, {"runId": run_id})
        if status.get("status") in expected or status.get("state") in expected:
            return status
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not reach {expected}: {status}")


def test_run_start_persists_ledger_entry() -> None:
    _, context = make_project()
    registry = build_registry()
    started = registry.invoke("run.start", context, {"label": "all"})
    assert started["runId"].startswith("run-")
    assert started["state"] == "running"

    status = wait_for(registry, context, started["runId"], {"passed", "failed"})
    assert status["status"] == "passed"
    assert status["state"] == "succeeded"
    assert "logTail" not in status
    assert "logLines" not in status
    assert status["counts"]["total"] == 1
    assert status["counts"]["passed"] == 1
    assert status["cases"][0]["key"] == "tests/user.TestA"

    latest = registry.invoke("run.latest", context, {})
    assert latest["run"]["id"] == started["runId"]
    listing = registry.invoke("run.list", context, {})
    assert [run["id"] for run in listing["runs"]] == [started["runId"]]
    assert listing["activeRunId"] is None
    history = registry.invoke("run.history", context, {})
    entry = history["index"]["runs"][0]
    assert entry["status"] == "passed"
    # ``run.history`` now serves the same rich document as ``workspace.runs``.
    assert entry["passRate"] == 100
    assert entry["counts"]["total"] == 1
    assert entry["counts"]["passed"] == 1
    assert entry["suites"][0]["name"] == "未分组"
    assert entry["artifactEntries"]
    assert history["full"] is True
    assert history["index"]["source"]["maxRuns"] == 50
    assert history["index"]["notes"] == []

    runs = registry.invoke("workspace.runs", context, {})
    assert history["version"] == runs["version"]
    limited = registry.invoke("workspace.runs", context, {"limit": 1})
    assert len(limited["index"]["runs"]) == 1
    assert limited["index"]["source"]["maxRuns"] == 1
    assert runs["index"]["runs"][0]["id"] == started["runId"]
    unchanged = registry.invoke(
        "workspace.runs", context, {"since": runs["version"]}
    )
    assert unchanged["unchanged"] is True
    assert unchanged["index"]["runs"] == []
    assert runs["index"]["runs"][0]["status"] == "passed"
    assert runs["index"]["runs"][0]["counts"]["total"] == 1
    assert runs["index"]["runs"][0]["cases"][0]["id"] == "tests/user.TestA"
    artifacts = runs["index"]["runs"][0]["artifacts"]
    assert artifacts["other"] >= 1
    assert artifacts["bytes"] > 0
    entries = runs["index"]["runs"][0]["artifactEntries"]
    assert any(entry["name"] == "junit.xml" for entry in entries)
    suites = runs["index"]["runs"][0]["suites"]
    assert suites == [
        {
            "name": "未分组",
            "total": 1,
            "passed": 1,
            "failed": 0,
            "skipped": 0,
            "durationMs": 100,
            "startedAt": runs["index"]["runs"][0]["startedAt"],
        }
    ]

    log = registry.invoke("run.log", context, {"runId": started["runId"]})
    assert "run output" in log["text"]
    assert log["path"].endswith("/run.log")
    assert log["lines"] >= 1
    assert "chars" not in log
    persisted = registry.invoke("run.status", context, {"runId": started["runId"]})
    assert "logTail" not in persisted
    assert "logLines" not in persisted
    with_tail = registry.invoke(
        "run.status",
        context,
        {"runId": started["runId"], "includeTail": True},
    )
    assert "run output" in "\n".join(with_tail["logTail"])

    context.runs_v2.ledger.write_artifact(
        "run-engine", started["runId"], "note.txt", b"hello artifact"
    )
    attachment = registry.invoke(
        "run.attachment",
        context,
        {"runId": started["runId"], "path": "note.txt"},
    )
    assert attachment["mime"].startswith("text/plain")
    assert base64.b64decode(attachment["base64"]) == b"hello artifact"
    with pytest.raises(RpcError):
        registry.invoke(
            "run.attachment",
            context,
            {"runId": started["runId"], "path": "../escape.txt"},
        )


def test_adapter_mode_uses_executor_protocol() -> None:
    root, _ = make_project()
    manifest_path = root / "autotest.engine.yaml"
    manifest_path.write_text(
        manifest_path.read_text(encoding="utf-8").replace(
            'execution:\n  mode: "command"',
            'execution:\n  mode: "adapter"',
        ),
        encoding="utf-8",
    )
    context = make_context(new_temp_dir())
    open_project(context, str(root))
    (root / "note.txt").write_text("adapter attachment", encoding="utf-8")
    registry = build_registry()
    registry.invoke("engine.trust", context, {"engineId": "run-engine"})
    started = registry.invoke("run.start", context, {})
    status = wait_for(registry, context, started["runId"], {"passed"})
    assert status["state"] == "succeeded"
    assert status["counts"]["total"] == 1
    assert status["cases"][0]["key"] == "pkg/user.TestCreateUser"
    assert status["command"] == ["fake-runner", "--adapter"]
    assert status["mode"] == "adapter"
    attachment = registry.invoke(
        "run.attachment",
        context,
        {"runId": started["runId"], "path": "attachments/note.txt"},
    )
    assert base64.b64decode(attachment["base64"]) == b"adapter attachment"
    assert status["attachments"][0]["mime"].startswith("text/plain")
    runs = registry.invoke("workspace.runs", context, {})
    entries = runs["index"]["runs"][0]["artifactEntries"]
    assert any(item["name"] == "attachments/note.txt" for item in entries)
    step = runs["index"]["runs"][0]["cases"][0]["steps"][0]
    assert step["name"] == "call"
    assert step["startedAt"] == "2026-01-01T00:00:00Z"
    assert step["parameters"] == [
        {"name": "url", "value": "/users"},
        {"name": "method", "value": "POST"},
    ]
    assert step["steps"][0]["name"] == "post"
    body = step["attachments"][0]
    assert body["name"] == "body.json"
    assert body["source"] == "attachments/body.json"
    assert body["kind"] == "json"
    assert body["size"] > 0
    case_attachment = runs["index"]["runs"][0]["cases"][0]["attachments"][0]
    assert case_attachment["name"] == "case.txt"
    assert case_attachment["source"] == "attachments/case.txt"
    assert case_attachment["kind"] == "text"
    log = registry.invoke("run.log", context, {"runId": started["runId"]})
    assert "adapter log" in log["text"]
    context.close()


def test_run_import_without_running() -> None:
    root, context = make_project()
    (root / "out" / "junit").mkdir(parents=True)
    (root / "out" / "junit" / "junit.xml").write_text(
        '<testsuite><testcase classname="tests/user" name="TestA"/></testsuite>',
        encoding="utf-8",
    )
    registry = build_registry()
    run = registry.invoke("run.import", context, {"dir": "out/junit"})
    assert run["source"] == "import"
    assert run["status"] == "passed"
    assert run["command"] == []
    assert run["counts"]["passed"] == 1
    assert run["importedFrom"] == "out/junit"
    assert run["importFormat"] == "junit"
    imported = registry.invoke("workspace.runs", context, {})
    entry = imported["index"]["runs"][0]
    assert entry["importedFrom"] == "out/junit"
    assert entry["importFormat"] == "junit"


def test_run_import_uses_requested_directory() -> None:
    root, context = make_project()
    (root / "ci" / "junit").mkdir(parents=True)
    (root / "ci" / "junit" / "junit.xml").write_text(
        '<testsuite><testcase classname="tests/user" name="TestA"/></testsuite>',
        encoding="utf-8",
    )
    registry = build_registry()
    run = registry.invoke("run.import", context, {"dir": "ci/junit"})
    assert run["results"] == {"format": "junit", "dir": "ci/junit"}
    assert run["counts"]["total"] == 1


def test_reference_artifacts_are_read_in_place() -> None:
    _, context = make_project(artifacts="reference")
    registry = build_registry()
    started = registry.invoke("run.start", context, {})
    wait_for(registry, context, started["runId"], {"passed"})
    attachment = registry.invoke(
        "run.attachment",
        context,
        {"runId": started["runId"], "path": "junit.xml"},
    )
    assert b"<testsuite" in base64.b64decode(attachment["base64"])
    current = context.runs_v2.ledger.find(started["runId"])
    assert current["artifacts"]["mode"] == "reference"


def test_run_import_rejects_outside_project() -> None:
    _, context = make_project()
    registry = build_registry()
    with pytest.raises(RpcError) as excinfo:
        registry.invoke("run.import", context, {"dir": str(new_temp_dir())})
    assert excinfo.value.data["code"] == "E_OUTSIDE_ROOT"


def test_start_without_engine_fails() -> None:
    root = new_temp_dir() / "no-engine"
    root.mkdir()
    write_project_file(
        root, 'schemaVersion: 2\nroots: [{ id: "cases", kind: "testCase", path: "tests" }]\n'
    )
    context = make_context(new_temp_dir())
    open_project(context, str(root))
    registry = build_registry()
    with pytest.raises(RpcError) as excinfo:
        registry.invoke("run.start", context, {})
    assert excinfo.value.data["code"] == "E_ENGINE_NOT_FOUND"


def test_busy_and_cancel() -> None:
    _, context = make_project(SLEEP)
    registry = build_registry()
    started = registry.invoke("run.start", context, {})
    with pytest.raises(RpcError) as excinfo:
        registry.invoke("run.start", context, {})
    assert excinfo.value.data["code"] == "E_RUN_BUSY"

    canceled = registry.invoke("run.cancel", context, {"runId": started["runId"]})
    assert canceled["state"] == "canceling"
    status = wait_for(registry, context, started["runId"], {"canceled"})
    assert status["state"] == "canceled"
    assert status["status"] == "canceled"
    listing = registry.invoke("run.list", context, {})
    assert listing["activeRunId"] is None
