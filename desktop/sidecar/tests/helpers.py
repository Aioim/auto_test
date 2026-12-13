"""Shared test helpers: v2 project fixtures, in-memory servers and CLI runner."""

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

ENGINE_FILE = "autotest.engine.yaml"
PROJECT_DIR = ".autotest"
PROJECT_FILE = "autotest.project.yaml"
#: Where the generated descriptor lives (project-relative POSIX form).
PROJECT_RELATIVE = f"{PROJECT_DIR}/{PROJECT_FILE}"


def write_project_file(root: Path, text: str) -> Path:
    """Write the generated descriptor where the sidecar expects it.

    Tests (and therefore the app) never hand-place a descriptor at the project
    root: that location is the ignored legacy one.
    """
    target = root / PROJECT_DIR / PROJECT_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target

#: A ``schemaVersion: 2`` project bound to a local engine package.
PROJECT_V2 = """schemaVersion: 2
engine: { id: "__ENGINE_ID__" }
roots:
  - { id: "cases", kind: "testCase", path: "tests" }
  - { id: "data", kind: "testData", path: "test_data" }
"""

#: A v2 engine package that may author testCase/testData roots and create cases.
ENGINE_V2 = """schemaVersion: 2
id: "__ENGINE_ID__"
name: "Test engine"
version: "1.0.0"
kind: "project"
protocol: "2.1"
language: { id: "python", extensions: [".py"] }
runtime: { kind: "python" }
authoring:
  roots:
    - { rootKind: "testCase" }
    - { rootKind: "testData" }
  validate: { level: "syntax" }
  create:
    - id: "test-case"
      name: "Test case"
      template: "templates/case.py.tmpl"
      target: "{module}/test_{name}.py"
      rootKind: "testCase"
      fields:
        - { name: "module", type: "string", required: true }
        - { name: "name", type: "string", required: true }
        - { name: "title", type: "string", default: "未命名" }
"""


def new_temp_dir() -> Path:
    """A unique directory under the workspace; never deleted on exit.

    The sandbox denies recursive deletes in the temp area, so tests use
    throw-away directories under ``.tmp/sidecar-tests`` instead.
    """
    path = TEST_TMP / f"case-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_script(root: Path, relative: str, source: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return path


def make_v2_project(
    root: Path,
    *,
    engine_id: str = "test-engine",
    engine_text: str | None = None,
    project_text: str | None = None,
) -> Path:
    """Create a ``schemaVersion: 2`` project plus its local engine package.

    The engine declares authoring roots (``tests``/``test_data``) and one
    ``authoring.create`` template, so the write paths of the sidecar are
    exercised against the same file the app reads.
    """
    root.mkdir(parents=True, exist_ok=True)
    (root / ENGINE_FILE).write_text(
        (engine_text or ENGINE_V2).replace("__ENGINE_ID__", engine_id),
        encoding="utf-8",
    )
    write_project_file(
        root, (project_text or PROJECT_V2).replace("__ENGINE_ID__", engine_id)
    )
    for name in ("tests", "test_data", "templates"):
        (root / name).mkdir(parents=True, exist_ok=True)
    write_script(
        root,
        "templates/case.py.tmpl",
        'def test_{name}():\n    """{title}"""\n    assert True\n',
    )
    return root


def trust_engine(context: Context) -> None:
    """Confirm trust for the open project's engine the way ``engine.trust`` does."""
    workspace = context.workspace_v2
    assert workspace is not None and workspace.manifest is not None
    build_registry().invoke(
        "engine.trust", context, {"engineId": workspace.manifest.id}
    )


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
