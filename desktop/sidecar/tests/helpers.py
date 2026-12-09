"""Shared test helpers: fake engines, in-memory servers and CLI runner."""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import uuid
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from autotest_core.context import Context
from autotest_core.methods import build_registry
from autotest_core.registry import Registry
from autotest_core.server import SidecarServer
from autotest_core.state import StateStore

from . import TEST_TMP

ROOT = Path(__file__).resolve().parents[1]
PYTHON = sys.executable


def new_temp_dir() -> Path:
    """A unique directory under the workspace; never deleted on exit.

    The sandbox denies recursive deletes in the temp area, so tests use
    throw-away directories under ``.tmp/sidecar-tests`` instead.
    """
    path = TEST_TMP / f"case-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def make_engine(
    root: Path,
    *,
    worker_script: bool = True,
    test_files: dict[str, str] | None = None,
    worker_source: str | None = None,
) -> Path:
    """Create a minimal fake engine layout under ``root/engine``."""
    engine = root / "engine"
    (engine / "tests").mkdir(parents=True, exist_ok=True)
    (engine / "test_data" / "test_cases").mkdir(parents=True, exist_ok=True)
    (engine / "scripts").mkdir(parents=True, exist_ok=True)
    (engine / ".tmp").mkdir(parents=True, exist_ok=True)
    (engine / "pyproject.toml").write_text(
        '[project]\nname = "fake-engine"\nversion = "0.1.0"\n',
        encoding="utf-8",
    )
    (engine / "test_data" / "test_cases" / "demo.yaml").write_text(
        "demo:\n  - name: alpha\n    value: 1\n",
        encoding="utf-8",
    )
    for relative, source in (test_files or {"tests/test_ok.py": "def test_ok():\n    assert True\n"}).items():
        target = engine / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8")
    if worker_script:
        write_script(engine, "scripts/semantic_worker.py", worker_source or EMPTY_WORKER)
    return engine


def write_script(engine: Path, relative: str, source: str) -> Path:
    path = engine / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return path


#: Default fake worker: returns no units. Tests that need units write their own.
EMPTY_WORKER = """\
import argparse, json
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--request", required=True)
parser.add_argument("--out", required=True)
args = parser.parse_args()
request = json.loads(Path(args.request).read_text(encoding="utf-8"))
kinds = request.get("kinds") or []
units = []
if "git" in kinds:
    units.append({
        "kind": "git",
        "uri": "$git",
        "version": "git-v1",
        "inputs": [],
        "payload": {"repo": {"available": False, "error": "fake"}, "files": {}},
        "warnings": [],
    })
if "dataMeta" in kinds:
    units.append({"kind": "dataMeta", "uri": "$data-meta", "version": "meta-v1", "inputs": [], "payload": {"meta": {}}, "warnings": []})
if "junit" in kinds:
    units.append({"kind": "junit", "uri": "$junit", "version": "junit-v1", "inputs": [], "payload": {"results": {}, "source": None}, "warnings": []})
if "runs" in kinds:
    units.append({"kind": "runs", "uri": "$runs", "version": "runs-v1", "inputs": [], "payload": {"generatedAt": "2026-01-01T00:00:00+08:00", "source": {"resultFiles": 0}, "repo": None, "runs": [], "notes": []}, "warnings": []})
Path(args.out).write_text(json.dumps({"schemaVersion": 1, "generatedAt": "2026-01-01T00:00:00+08:00", "units": units, "meta": {"pytest": "test", "env": "beta"}, "warnings": [], "stale": []}), encoding="utf-8")
"""


def make_context(tmp: Path) -> Context:
    return Context.create(state=StateStore(tmp / "state.json"))


def run_lines(
    lines: Iterable[str],
    *,
    context: Context | None = None,
    registry: Registry | None = None,
    max_workers: int = 4,
    timeout: float = 10.0,
) -> list[dict[str, Any]]:
    """Run the server in-memory and return decoded response frames."""
    if context is None:
        context = make_context(new_temp_dir())
    return _run_lines(lines, context, registry, max_workers, timeout)


def _run_lines(
    lines: Iterable[str],
    context: Context,
    registry: Registry | None,
    max_workers: int,
    timeout: float,
) -> list[dict[str, Any]]:
    pending: queue.Queue[str | None] = queue.Queue()
    for line in lines:
        pending.put(line)
    pending.put(None)
    output: list[str] = []

    def read_line() -> str | None:
        return pending.get()

    def write_line(line: str) -> None:
        output.append(line)

    server = SidecarServer(
        registry or build_registry(),
        context,
        read_line=read_line,
        write_line=write_line,
        max_workers=max_workers,
    )
    thread = threading.Thread(target=server.serve, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        raise AssertionError("server did not stop in time")
    return [json.loads(line) for line in output]


def run_cli(
    args: list[str],
    *,
    input_lines: Iterable[str] | None = None,
    state: Path | None = None,
    timeout: float = 30.0,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    env["PYTHONIOENCODING"] = "utf-8"
    if state is not None:
        env["AUTOTEST_SIDECAR_STATE"] = str(state)
    text = None if input_lines is None else "\n".join(input_lines) + "\n"
    return subprocess.run(
        [PYTHON, "-m", "autotest_core", *args],
        input=text,
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def parse_stdout(completed: subprocess.CompletedProcess[str]) -> list[dict[str, Any]]:
    frames = []
    for line in completed.stdout.splitlines():
        line = line.strip()
        if line:
            frames.append(json.loads(line))
    return frames


def response_for(frames: list[Any], request_id: Any) -> dict[str, Any]:
    for frame in frames:
        if isinstance(frame, dict) and frame.get("id") == request_id and ("result" in frame or "error" in frame):
            return frame
    raise AssertionError(f"no response for id={request_id!r}: {frames!r}")
