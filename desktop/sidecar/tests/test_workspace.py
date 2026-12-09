"""Workspace service + RPC: baseline, watch-driven delta, refresh and failure."""

from __future__ import annotations

import json
import os
import threading
import time
import unittest

from autotest_core.errors import RpcError
from autotest_core.methods import build_registry
from autotest_core.services.engine import worker_env
from autotest_core.services.project import open_project
from autotest_core.services.workspace import WorkspaceService

from .helpers import make_context, make_engine, new_temp_dir, write_script

WORKER = """\
import argparse, hashlib, json
from datetime import datetime
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--request", required=True)
parser.add_argument("--out", required=True)
args = parser.parse_args()
request = json.loads(Path(args.request).read_text(encoding="utf-8"))
engine = Path(request["engineRoot"])
mode = request.get("mode") or "all"
kinds = request.get("kinds") or []
files = request.get("files") or {}
log = engine / ".tmp" / "worker-calls.jsonl"
log.parent.mkdir(parents=True, exist_ok=True)
with log.open("a", encoding="utf-8") as handle:
    handle.write(json.dumps({"mode": mode, "kinds": kinds, "files": files}) + "\\n")

def version(path: Path) -> str:
    return hashlib.sha1(path.read_bytes()).hexdigest()[:16] if path.exists() else "missing"

def case_targets():
    if mode == "files":
        return list(files.get("cases") or [])
    return [p.relative_to(engine).as_posix() for p in (engine / "tests").rglob("test_*.py")]

def data_targets():
    if mode == "files":
        return list(files.get("data") or [])
    return [p.relative_to(engine).as_posix() for p in (engine / "test_data" / "test_cases").rglob("*.yaml")]

units = []
if "cases" in kinds:
    for rel in case_targets():
        path = engine / rel
        if not path.is_file():
            continue
        token = version(path)
        rows = [
            {
                "id": rel + "::test_x",
                "file": rel,
                "func": "test_x",
                "className": None,
                "param": None,
                "lastRun": None,
            }
        ]
        units.append({
            "kind": "cases",
            "uri": rel,
            "version": token + "-cases",
            "inputs": [rel, "tests/conftest.py"],
            "payload": {
                "rows": rows,
                "ranges": {rel + "::::test_x": [1, 2]},
                "bindings": [],
                "junitKeys": {rel + "::test_x": [rel[:-3].replace("/", ".") + "::test_x"]},
                "sourceHash": token,
            },
            "warnings": [],
        })
if "data" in kinds:
    for rel in data_targets():
        path = engine / rel
        if not path.is_file():
            continue
        units.append({
            "kind": "data",
            "uri": rel,
            "version": version(path) + "-data",
            "inputs": [rel],
            "payload": {
                "groups": [
                    {
                        "file": rel.split("test_data/test_cases/")[-1],
                        "group": "demo",
                        "position": 1,
                        "form": "list",
                        "desc": "",
                        "rows": [{"name": "alpha"}],
                        "fields": ["name"],
                    }
                ]
            },
            "warnings": [],
        })
if "dataMeta" in kinds:
    units.append({"kind": "dataMeta", "uri": "$data-meta", "version": "meta-v1", "inputs": [], "payload": {"meta": {}}, "warnings": []})
if "junit" in kinds:
    units.append({"kind": "junit", "uri": "$junit", "version": "junit-v1", "inputs": [], "payload": {"results": {}, "source": None}, "warnings": []})
if "git" in kinds:
    units.append({"kind": "git", "uri": "$git", "version": "git-v1", "inputs": [], "payload": {"repo": {"available": False, "error": "fake"}, "files": {}}, "warnings": []})
if "runs" in kinds:
    units.append({"kind": "runs", "uri": "$runs", "version": "runs-v1", "inputs": [], "payload": {"generatedAt": "2026-01-01T00:00:00+08:00", "source": {"resultFiles": 0}, "repo": None, "runs": [], "notes": []}, "warnings": []})

Path(args.out).write_text(json.dumps({
    "schemaVersion": 1,
    "generatedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
    "units": units,
    "meta": {"pytest": "test", "env": "beta"},
    "warnings": [],
    "stale": [],
}), encoding="utf-8")
"""


def invoke(context, method: str, params=None):
    return build_registry().invoke(method, context, params or {})


def wait_until(predicate, *, timeout: float = 20.0, interval: float = 0.2):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(interval)
    raise AssertionError("condition not met in time")


class WorkspaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = new_temp_dir()
        self.root = self.tmp / "demo"
        self.engine = make_engine(self.root, worker_script=False)
        write_script(self.engine, "scripts/semantic_worker.py", WORKER)
        (self.engine / "tests" / "conftest.py").write_text("", encoding="utf-8")
        self.context = make_context(self.tmp)
        self.context.snapshot_timeout = 20.0
        open_project(self.context, str(self.root))
        self.events: list[tuple[str, dict]] = []
        self.context.event_sink = lambda event_type, payload: self.events.append((event_type, payload))

    def tearDown(self) -> None:
        self.context.close()

    def _calls(self) -> list[dict]:
        path = self.engine / ".tmp" / "worker-calls.jsonl"
        if not path.is_file():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_open_builds_data_baseline_only(self) -> None:
        invoke(self.context, "workspace.open")
        # The data page is the first screen: cases/junit/Git must not delay it.
        data = invoke(self.context, "semantic.data")
        self.assertEqual(data["groups"][0]["group"], "demo")
        status = invoke(self.context, "workspace.status")
        self.assertEqual(status["phase"], "ready")
        self.assertIn("data", status["builtKinds"])
        self.assertIn("dataMeta", status["builtKinds"])
        self.assertEqual(status["completeKinds"], ["data", "dataMeta"])
        self.assertNotIn("cases", status["builtKinds"])
        self.assertNotIn("git", status["builtKinds"])

        # The first lazy read builds cases; junit is queued separately so the
        # case list does not wait for the report join.
        cases = invoke(self.context, "semantic.cases")
        self.assertIn("tests/test_ok.py", cases["files"])
        status = invoke(self.context, "workspace.status")
        self.assertIn("cases", status["builtKinds"])
        # junit is independent and may finish just after the cases response.
        wait_until(lambda: "junit" in invoke(self.context, "workspace.status")["builtKinds"])
        calls = self._calls()
        self.assertTrue(
            any(call["mode"] == "all" and call["kinds"] == ["cases"] for call in calls),
            calls,
        )
        self.assertTrue(
            any(call["mode"] == "all" and call["kinds"] == ["junit"] for call in calls),
            calls,
        )
        self.assertFalse(
            any({"cases", "junit", "git"} <= set(call["kinds"]) for call in calls),
            calls,
        )

        # Git is independent and lazy too.
        git = invoke(self.context, "semantic.git")
        self.assertIn("repo", git)
        status = invoke(self.context, "workspace.status")
        self.assertIn("git", status["builtKinds"])

    def test_data_request_reuses_bootstrap_plan(self) -> None:
        invoke(self.context, "workspace.open")
        invoke(self.context, "semantic.data")
        calls = self._calls()
        data_calls = [call for call in calls if call["mode"] == "all" and "data" in call["kinds"]]
        self.assertEqual(len(data_calls), 1, calls)

    def test_git_failure_does_not_fail_the_case_list(self) -> None:
        invoke(self.context, "workspace.open")
        invoke(self.context, "semantic.data")
        failing_git = WORKER.replace(
            "units = []",
            'if "git" in kinds:\n    raise SystemExit(2)\n\nunits = []',
        )
        write_script(self.engine, "scripts/semantic_worker.py", failing_git)

        results: dict[str, object] = {}

        def call(name: str) -> None:
            try:
                results[name] = invoke(self.context, "semantic." + name)
            except RpcError as exc:
                results[name] = exc

        threads = [
            threading.Thread(target=call, args=(name,))
            for name in ("cases", "git")
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertIsInstance(results["cases"], dict)
        self.assertIn("tests/test_ok.py", results["cases"]["files"])
        self.assertIsInstance(results["git"], RpcError)
        # A failed Git provider must not make an unrelated refresh fail.
        refreshed = invoke(self.context, "workspace.refresh", {"kinds": ["cases"]})
        self.assertIn("cases", refreshed["kinds"])

    def test_file_batch_cases_do_not_satisfy_full_read(self) -> None:
        invoke(self.context, "workspace.open")
        invoke(self.context, "semantic.data")
        (self.engine / "tests" / "test_late.py").write_text(
            "def test_late():\n    assert True\n",
            encoding="utf-8",
        )
        wait_until(
            lambda: "cases" in invoke(self.context, "workspace.status")["builtKinds"]
        )
        cases = invoke(self.context, "semantic.cases")
        self.assertIn("tests/test_ok.py", cases["files"])
        self.assertIn("tests/test_late.py", cases["files"])
        self.assertEqual(cases["full"], True)
        self.assertIn("cases", invoke(self.context, "workspace.status")["completeKinds"])

    def test_open_builds_and_rpc_reads(self) -> None:
        manifest = invoke(self.context, "workspace.open")
        self.assertIn(manifest["phase"], ("building", "ready"))
        cases = invoke(self.context, "semantic.cases")
        self.assertIn("tests/test_ok.py", cases["files"])
        self.assertEqual(cases["meta"]["caseCount"], 1)

        data = invoke(self.context, "semantic.data")
        self.assertEqual(data["groups"][0]["group"], "demo")

        git = invoke(self.context, "semantic.git")
        self.assertIn("repo", git)
        status = invoke(self.context, "workspace.status")
        self.assertEqual(status["phase"], "ready")
        self.assertIn("cases", status["builtKinds"])

        read = invoke(self.context, "fs.readText", {"path": "tests/test_ok.py"})
        self.assertIn("test_ok", read["text"])
        self.assertIn(read["eol"], ("lf", "crlf"))

        stat = invoke(self.context, "fs.stat", {"path": "tests/missing.py"})
        self.assertFalse(stat["exists"])

        watch = invoke(self.context, "watch.status")
        self.assertTrue(watch["watching"])

    def test_watch_updates_only_changed_file(self) -> None:
        invoke(self.context, "workspace.open")
        before = invoke(self.context, "semantic.cases")
        before_version = before["files"]["tests/test_ok.py"]["version"]

        target = self.engine / "tests" / "test_ok.py"
        target.write_text(
            "def test_ok():\n    assert True\n\ndef test_extra():\n    assert True\n",
            encoding="utf-8",
        )
        after = wait_until(
            lambda: (
                invoke(self.context, "semantic.cases")
                if invoke(self.context, "semantic.cases")["files"]["tests/test_ok.py"]["version"] != before_version
                else None
            )
        )
        self.assertEqual(after["files"]["tests/test_ok.py"]["version"] == before_version, False)

        calls = self._calls()
        file_calls = [call for call in calls if call["mode"] == "files"]
        self.assertTrue(file_calls, calls)
        self.assertIn("tests/test_ok.py", file_calls[-1]["files"]["cases"])
        changed = wait_until(
            lambda: [
                payload
                for kind, payload in self.events
                if kind == "workspace.changed" and "cases" in payload.get("kinds", {})
            ]
        )
        self.assertTrue(changed)
        case_delta = changed[-1]["kinds"]["cases"]
        self.assertEqual(list(case_delta["files"]), ["tests/test_ok.py"])

    def test_refresh_forces_full_rebuild(self) -> None:
        invoke(self.context, "workspace.open")
        invoke(self.context, "semantic.cases")
        before_calls = len(self._calls())

        result = invoke(self.context, "workspace.refresh", {"kinds": ["cases"]})

        self.assertTrue(result["kinds"]["cases"]["full"])
        calls = self._calls()[before_calls:]
        self.assertTrue(
            any(call["mode"] == "all" and "cases" in call["kinds"] for call in calls),
            calls,
        )

    def test_failure_keeps_previous_projection(self) -> None:
        invoke(self.context, "workspace.open")
        before = invoke(self.context, "semantic.cases")
        version = before["version"]

        write_script(
            self.engine,
            "scripts/semantic_worker.py",
            "import sys\nsys.stderr.write('boom')\nsys.exit(2)\n",
        )
        (self.engine / "tests" / "test_ok.py").write_text(
            "def test_ok():\n    assert True\n\ndef test_fail():\n    assert True\n",
            encoding="utf-8",
        )

        wait_until(lambda: invoke(self.context, "workspace.status")["lastError"])
        status = invoke(self.context, "workspace.status")
        self.assertIsNotNone(status["lastError"])
        self.assertEqual(status["phase"], "ready")
        still = invoke(self.context, "semantic.cases")
        self.assertEqual(still["version"], version)

    def test_project_switch_resets_workspace(self) -> None:
        invoke(self.context, "workspace.open")
        first = invoke(self.context, "semantic.cases")

        other_root = self.tmp / "other"
        other_engine = make_engine(
            other_root,
            worker_script=False,
            test_files={"tests/test_other.py": "def test_other():\n    assert True\n"},
        )
        write_script(other_engine, "scripts/semantic_worker.py", WORKER)
        open_project(self.context, str(other_root))
        manifest = invoke(self.context, "workspace.open")
        second = invoke(self.context, "semantic.cases")

        self.assertNotEqual(first["version"], second["version"])
        self.assertIn("tests/test_other.py", second["files"])
        self.assertTrue(manifest["workspaceId"])

    def test_semantic_delta_since_matches(self) -> None:
        invoke(self.context, "workspace.open")
        cases = invoke(self.context, "semantic.cases")
        data = invoke(self.context, "semantic.data")
        git = invoke(self.context, "semantic.git")
        runs = invoke(self.context, "semantic.runs")
        versions = {
            "cases": cases["version"],
            "data": data["version"],
            "git": git["version"],
            "runs": runs["version"],
        }
        delta = invoke(self.context, "semantic.delta", {"since": versions})
        self.assertEqual(delta["versions"]["cases"], versions["cases"])
        self.assertEqual(delta["kinds"], {})

    def test_invalid_params(self) -> None:
        with self.assertRaises(RpcError):
            invoke(self.context, "fs.readText", {})
        with self.assertRaises(RpcError):
            invoke(self.context, "workspace.refresh", {"kinds": "cases"})

    def test_schedule_stale_does_not_require_caller_to_hold_lock(self) -> None:
        # Regression: ``_schedule_stale`` used to call ``Condition.notify_all``
        # from the worker thread without holding the condition lock.
        service = WorkspaceService(None)  # type: ignore[arg-type]
        service._schedule_stale(["tests/test_ok.py"], service._generation)
        self.assertIsNotNone(service._dirty)

    def test_worker_env_excludes_unrelated_shell_secrets(self) -> None:
        os.environ["GITHUB_TOKEN"] = "secret"
        os.environ["AUTOTEST_TEST_VALUE"] = "kept"
        try:
            env = worker_env()
        finally:
            os.environ.pop("GITHUB_TOKEN", None)
            os.environ.pop("AUTOTEST_TEST_VALUE", None)

        self.assertNotIn("GITHUB_TOKEN", env)
        self.assertEqual(env["AUTOTEST_TEST_VALUE"], "kept")
        self.assertEqual(env["PYTHONUTF8"], "1")

    def test_refresh_reports_a_failed_rebuild(self) -> None:
        invoke(self.context, "workspace.open")
        invoke(self.context, "semantic.cases")
        write_script(
            self.engine,
            "scripts/semantic_worker.py",
            "import sys\nsys.stderr.write('boom')\nsys.exit(2)\n",
        )
        (self.engine / "tests" / "test_ok.py").write_text(
            "def test_ok():\n    assert True\n\ndef test_fail():\n    assert True\n",
            encoding="utf-8",
        )
        wait_until(lambda: invoke(self.context, "workspace.status")["lastError"])

        with self.assertRaises(RpcError) as caught:
            invoke(self.context, "workspace.refresh", {"kinds": ["cases"]})
        self.assertEqual(caught.exception.data["code"], "E_IO")


if __name__ == "__main__":
    unittest.main()
