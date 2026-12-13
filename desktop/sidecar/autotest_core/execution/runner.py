"""Run a composed command and stream its output.

The runner never uses a shell: it starts the argv produced by
:mod:`autotest_core.execution.command`, merges stderr into stdout for one
ordered log, and terminates the whole process tree on cancel or timeout.

Output is streamed to the caller line by line and also kept in a bounded tail
(what the ledger records). A run is not a result: parsing and joining happen
after the process exits (design doc 7.2).
"""

from __future__ import annotations

import contextlib
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .command import CommandPlan
from .platform import popen_group_kwargs, terminate_tree

__all__ = ["RunOutcome", "RunnerError", "run_command"]

LOG_TAIL_CHARS = 64 * 1024
LOG_TAIL_LINES = 2000


class RunnerError(RuntimeError):
    """The command could not be started."""

    def __init__(self, message: str, *, code: str = "E_TOOLCHAIN") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass(frozen=True)
class RunOutcome:
    exit_code: int | None
    duration_ms: int
    canceled: bool
    timed_out: bool
    line_count: int
    tail: str
    started_at: str
    finished_at: str

    @property
    def ok(self) -> bool:
        return not self.canceled and not self.timed_out and self.exit_code == 0


def run_command(
    plan: CommandPlan,
    *,
    on_line: Callable[[str], None] | None = None,
    timeout_ms: int | None = None,
    cancel: threading.Event | None = None,
    cwd: str | Path | None = None,
) -> RunOutcome:
    """Execute ``plan`` to completion (or cancel/timeout)."""
    started_at = _utc_now()
    started = time.monotonic()
    command: list[str] | str = (
        plan.command_line if plan.command_line else list(plan.argv)
    )
    try:
        process = subprocess.Popen(
            command,
            cwd=str(cwd or plan.cwd),
            env=dict(plan.env) if plan.env is not None else None,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=-1,
            **popen_group_kwargs(),
        )
    except OSError as error:
        raise RunnerError(f"无法启动命令：{error}") from error

    lines: deque[str] = deque(maxlen=LOG_TAIL_LINES)
    counter = _LineCounter()
    assert process.stdout is not None
    pump = threading.Thread(
        target=_pump,
        args=(process.stdout, lines, counter, on_line),
        name="run-output",
        daemon=True,
    )
    pump.start()

    canceled = False
    timed_out = False
    while process.poll() is None:
        if cancel is not None and cancel.is_set():
            canceled = True
            terminate_tree(process)
            break
        if (
            timeout_ms is not None
            and timeout_ms > 0
            and (time.monotonic() - started) * 1000 >= timeout_ms
        ):
            timed_out = True
            terminate_tree(process)
            break
        time.sleep(0.02)
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        terminate_tree(process)
    pump.join(timeout=5)
    duration_ms = int((time.monotonic() - started) * 1000)
    return RunOutcome(
        exit_code=process.returncode,
        duration_ms=duration_ms,
        canceled=canceled,
        timed_out=timed_out,
        line_count=counter.value,
        tail=_tail(lines),
        started_at=started_at,
        finished_at=_utc_now(),
    )


class _LineCounter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._value = 0

    @property
    def value(self) -> int:
        with self._lock:
            return self._value

    def increment(self) -> None:
        with self._lock:
            self._value += 1


def _pump(
    stream: object,
    lines: deque[str],
    counter: _LineCounter,
    on_line: Callable[[str], None] | None,
) -> None:
    try:
        for raw in iter(stream.readline, b""):  # type: ignore[attr-defined]
            if not isinstance(raw, (bytes, bytearray)):
                break
            text = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            lines.append(text)
            counter.increment()
            if on_line is not None:
                # A UI callback must not kill the run.
                with contextlib.suppress(Exception):
                    on_line(text)
    except (OSError, ValueError):
        return


def _tail(lines: deque[str]) -> str:
    text = "\n".join(lines)
    if len(text) <= LOG_TAIL_CHARS:
        return text
    return text[-LOG_TAIL_CHARS:]


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
