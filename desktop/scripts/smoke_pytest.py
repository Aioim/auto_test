"""Real-process smoke test for the pytest-only flow.

Spawns the sidecar over NDJSON (the same transport the desktop uses), opens a
fresh pytest project with **no engine manifest**, collects cases, runs the whole
suite and one selected case, then validates and probes the interpreter. It ends
with the repo's bundled sample project (`engine/`) opened and validated, and
prints a short PASS report.

Run with the repo venv (from the repo root or anywhere):

    python desktop/scripts/smoke_pytest.py

Exit code 0 means every stage passed. This exercises the real subprocess and
stdio boundaries, which the in-process unit tests cannot (it is how the
"probe inherited the protocol stdin" hang was found).
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SIDECAR = REPO / "desktop" / "sidecar"
PYTHON = sys.executable
TMP = REPO / ".tmp" / f"smoke-{uuid.uuid4().hex[:8]}"


class Sidecar:
    def __init__(self) -> None:
        TMP.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["AUTOTEST_PYTHON"] = PYTHON
        env["AUTOTEST_SIDECAR_LOG_LEVEL"] = "WARNING"
        self.proc = subprocess.Popen(
            [
                PYTHON,
                "-m",
                "autotest_core",
                "--app-data",
                str(TMP / "appdata"),
                "--state-file",
                str(TMP / "state.json"),
            ],
            cwd=str(SIDECAR),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        self.lines: queue.Queue[str | None] = queue.Queue()
        self.errors: list[str] = []
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()
        self.next_id = 0

    def _read(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def _read_err(self) -> None:
        assert self.proc.stderr is not None
        for line in self.proc.stderr:
            self.errors.append(line.rstrip())

    def call(self, method: str, params: dict | None = None, timeout: float = 90.0):
        self.next_id += 1
        request = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params:
            request["params"] = params
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            remaining = max(0.05, deadline - time.monotonic())
            try:
                line = self.lines.get(timeout=remaining)
            except queue.Empty:
                break
            if line is None:
                break
            frame = json.loads(line)
            if frame.get("id") != self.next_id:
                continue
            if "error" in frame:
                raise AssertionError(f"{method} -> {frame['error']}")
            return frame.get("result")
        raise AssertionError(f"{method} timed out; stderr={self.errors[-10:]}")

    def close(self) -> int:
        try:
            self.call("shutdown", timeout=10)
        except Exception:
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        return self.proc.returncode or 0


def make_project() -> Path:
    root = TMP / "proj"
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / "test_data" / "cases").mkdir(parents=True, exist_ok=True)
    (root / "pytest.ini").write_text("[pytest]\naddopts = -q\n", encoding="utf-8")
    (root / "tests" / "test_math.py").write_text(
        "def test_add():\n    assert 1 + 1 == 2\n\n"
        "def test_sub():\n    assert 3 - 1 == 2\n",
        encoding="utf-8",
    )
    (root / "test_data" / "cases" / "users.yaml").write_text(
        "create:\n  - {name: admin}\n", encoding="utf-8"
    )
    return root


def wait_run(client: Sidecar, run_id: str, timeout: float = 90.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = client.call("run.status", {"runId": run_id})
        if status.get("state") not in ("running", "canceling"):
            return status
        time.sleep(0.2)
    raise AssertionError(f"run {run_id} did not finish")


def main() -> int:
    root = make_project()
    client = Sidecar()
    checks: list[str] = []
    started_at = time.time()
    try:
        def step(name: str) -> None:
            print(f"[{time.time() - started_at:6.2f}s] {name}", flush=True)

        step("project.open")
        opened = client.call("project.open", {"path": str(root)})["project"]
        assert opened["engine"]["id"] == "builtin-pytest", opened["engine"]
        assert opened["python"], opened["python"]
        assert not (root / "autotest.engine.yaml").exists()
        assert (root / ".autotest" / "autotest.project.yaml").is_file()
        checks.append(
            f"open: engine={opened['engine']['id']} python={opened['python']} "
            f"roots={[r['id'] for r in opened['roots']]}"
        )

        workspace = client.call("workspace.open")
        assert workspace["available"] == {
            "cases": True,
            "data": True,
            "run": True,
            "edit": True,
        }, workspace["available"]
        checks.append(f"workspace: available={workspace['available']}")

        step("project.python.detect")
        detected = client.call("project.python.detect")
        first = detected["candidates"][0]
        assert first["ok"] and first["pytest"], first
        checks.append(
            f"detect: {first['path']} python={first['version']} pytest={first['pytest']} "
            f"source={first['source']}"
        )

        step("workspace.get")
        collected = client.call("workspace.get", {"kind": "cases"})
        keys = [
            (unit.get("keyPrefix") or "") + case["key"]
            for unit in collected["units"]
            for case in unit["payload"]["cases"]
        ]
        assert keys == ["tests/test_math.py::test_add", "tests/test_math.py::test_sub"], keys
        checks.append(f"collect: cases={keys}")

        started = client.call("run.start", {"label": "smoke-all"})
        status = wait_run(client, started["runId"])
        assert status["state"] == "succeeded", status
        assert status["counts"]["total"] == 2, status["counts"]
        assert status["counts"]["passed"] == 2, status["counts"]
        assert status["counts"]["unmatched"] == 0, status["counts"]
        run = client.call("run.latest")["run"]
        command = " ".join(run.get("command") or [])
        assert PYTHON.replace("\\", "/") in command.replace("\\", "/"), command
        assert "--junitxml" in command, command
        checks.append(f"run(all): passed={status['counts']['passed']} command={command}")

        started = client.call(
            "run.start",
            {"targets": ["tests/test_math.py::test_add"], "label": "smoke-one"},
        )
        status = wait_run(client, started["runId"])
        assert status["state"] == "succeeded", status
        assert status["counts"]["total"] == 1, status["counts"]
        checks.append(f"run(case): passed={status['counts']['passed']}")

        validation = client.call("project.validate")
        by_name = {item["name"]: item for item in validation["checks"]}
        assert by_name["engine"]["status"] == "ok", by_name["engine"]
        assert by_name["python"]["status"] == "ok", by_name["python"]
        assert by_name["tool:pytest"]["status"] == "ok", by_name["tool:pytest"]
        checks.append(
            f"validate: engine={by_name['engine']['message']} "
            f"python={by_name['python']['message']} "
            f"pytest={by_name['tool:pytest']['message']}"
        )

        doctor = client.call("engine.doctor")
        assert doctor["ok"] is True, doctor
        assert doctor["python"], doctor
        checks.append(f"doctor: ok python={doctor['python']}")

        # Real sample project shipped with the repo: no run (its suite is big),
        # but open/validate/doctor must be clean against the bundled engine.
        sample = REPO / "engine"
        sample_opened = client.call("project.open", {"path": str(sample)})["project"]
        assert sample_opened["engine"]["id"] == "builtin-pytest", sample_opened["engine"]
        sample_validation = client.call("project.validate")
        names = {item["name"]: item for item in sample_validation["checks"]}
        assert names["engine"]["status"] == "ok", names["engine"]
        assert names["python"]["status"] == "ok", names["python"]
        checks.append(
            f"sample(engine/): roots={[r['id'] for r in sample_opened['roots']]} "
            f"engine={names['engine']['message']}"
        )
    except Exception:
        print("SMOKE FAILED", flush=True)
        if client.errors:
            print("stderr tail:", flush=True)
            for line in client.errors[-30:]:
                print(f"  {line}", flush=True)
        raise
    finally:
        code = client.close()

    print("SMOKE OK")
    for line in checks:
        print(f"  - {line}")
    if client.errors:
        print("stderr tail:")
        for line in client.errors[-8:]:
            print(f"  {line}")
    return 0 if code == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
