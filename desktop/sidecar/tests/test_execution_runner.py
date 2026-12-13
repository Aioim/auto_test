"""Command runner: streaming, exit codes, cancel and timeout."""

from __future__ import annotations

import os
import sys
import threading

import pytest
from autotest_core.execution.command import CommandPlan
from autotest_core.execution.runner import RunnerError, run_command

from tests.helpers import new_temp_dir


def plan_for(*code: str, cwd=None) -> CommandPlan:
    return CommandPlan(
        argv=(sys.executable, "-c", "\n".join(code)),
        cwd=cwd or new_temp_dir(),
        results_dir=None,
    )


def test_streams_output_and_exit_code() -> None:
    lines: list[str] = []
    outcome = run_command(
        plan_for("print('one')", "print('two')"),
        on_line=lines.append,
    )
    assert outcome.exit_code == 0
    assert outcome.canceled is False
    assert outcome.timed_out is False
    assert lines == ["one", "two"]
    assert outcome.line_count == 2
    assert outcome.tail == "one\ntwo"
    assert outcome.ok is True
    assert outcome.started_at.endswith("Z")


def test_non_zero_exit_is_not_a_runner_error() -> None:
    outcome = run_command(plan_for("raise SystemExit(3)"))
    assert outcome.exit_code == 3
    assert outcome.ok is False
    assert outcome.canceled is False


def test_cancel_terminates_process() -> None:
    cancel = threading.Event()
    cancel.set()
    outcome = run_command(
        plan_for("import time", "time.sleep(30)"),
        cancel=cancel,
    )
    assert outcome.canceled is True
    assert outcome.exit_code not in (0, None)


def test_timeout_terminates_process() -> None:
    outcome = run_command(
        plan_for("import time", "time.sleep(30)"),
        timeout_ms=300,
    )
    assert outcome.timed_out is True
    assert outcome.duration_ms < 10_000


def test_missing_executable_raises() -> None:
    plan = CommandPlan(
        argv=("definitely-not-a-real-command-xyz",),
        cwd=new_temp_dir(),
        results_dir=None,
    )
    with pytest.raises(RunnerError):
        run_command(plan)


def test_on_line_failure_does_not_kill_run() -> None:
    def boom(_line: str) -> None:
        raise RuntimeError("ui callback failed")

    outcome = run_command(plan_for("print('x')"), on_line=boom)
    assert outcome.exit_code == 0
    assert outcome.line_count == 1


@pytest.mark.skipif(os.name != "nt", reason="Windows 批处理")
def test_batch_file_runs_through_cmd() -> None:
    from autotest_core.engines.manifest import parse_manifest
    from autotest_core.execution.command import build_command

    root = new_temp_dir() / "with space"
    root.mkdir()
    (root / "tool.cmd").write_text("@echo off\r\necho bat-ok\r\n", encoding="utf-8")
    manifest = parse_manifest(
        {
            "schemaVersion": 2,
            "id": "batch-engine",
            "kind": "project",
            "protocol": "2.1",
            "language": {"id": "shell"},
            "runtime": {"kind": "shell"},
            "execution": {"mode": "command", "argv": ["./tool.cmd"]},
        }
    )
    plan = build_command(manifest, root)
    assert plan.shell_wrapped is True
    outcome = run_command(plan)
    assert outcome.exit_code == 0
    assert "bat-ok" in outcome.tail
