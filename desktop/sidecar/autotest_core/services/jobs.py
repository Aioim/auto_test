"""Background pytest jobs.

Long operations never block the RPC worker: ``run.start`` returns a job id
immediately and a watcher thread streams stdout as ``run.log`` events, then
emits ``run.finished``. Only one job may be active at a time; a test run that
competes for the same output directories with another run is not useful and
would make cancellation ambiguous.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..errors import (
    RUN_BUSY,
    RUN_NOT_FOUND,
    RpcError,
    app_error,
)
from ..log import get_logger
from ..params import Params
from .engine import EngineLayout, worker_env

logger = get_logger("jobs")

_CREATE_NO_WINDOW = 0x0800_0000
LOG_TAIL = 80
MAX_JOBS = 20
VALID_ENVS = ("beta", "alpha", "prod")


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass
class Job:
    id: str
    label: str
    command: list[str]
    cwd: str
    started_at: str
    state: str = "running"
    finished_at: str | None = None
    exit_code: int | None = None
    duration_ms: int | None = None
    timed_out: bool = False
    cancel_requested: bool = False
    process: subprocess.Popen[str] | None = None
    log: deque[str] = field(default_factory=lambda: deque(maxlen=400))
    thread: threading.Thread | None = None
    timer: threading.Timer | None = None


class JobManager:
    def __init__(self, context: Any) -> None:
        self.context = context
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}
        self._active_id: str | None = None

    # -- lifecycle --------------------------------------------------------
    def start(self, params: Params) -> dict[str, Any]:
        layout = self.context.require_layout()
        command = _build_command(layout, params)
        timeout_sec = params.as_int("timeoutSec", default=1800, minimum=1, maximum=7200) or 1800
        label = params.as_str("label", default="", allow_empty=True) or "pytest"

        with self._lock:
            active = self._jobs.get(self._active_id or "")
            if active is not None and active.state == "running":
                raise RpcError(
                    RUN_BUSY,
                    "RUN_BUSY",
                    {"code": "E_RUN_BUSY", "activeJobId": active.id},
                )
            job = Job(
                id=uuid.uuid4().hex[:12],
                label=label,
                command=command,
                cwd=str(layout.engine_root),
                started_at=utc_now(),
            )
            self._jobs[job.id] = job
            self._active_id = job.id
            self._prune()

        try:
            job.process = _spawn(job.command, layout.engine_root)
        except OSError as exc:
            self._finish(job, state="failed", exit_code=None)
            raise app_error(
                "E_IO",
                "无法启动 pytest",
                stage="spawn",
                detail=f"{layout.python}: {exc}",
            ) from exc

        job.thread = threading.Thread(
            target=self._watch,
            args=(job,),
            name=f"run-{job.id}",
            daemon=True,
        )
        # Emit before starting the watcher so clients see `run.started` before
        # the first `run.log` line even for a very fast process.
        self._emit("run.started", jobId=job.id, command=job.command, cwd=job.cwd)
        job.thread.start()

        if timeout_sec:
            job.timer = threading.Timer(timeout_sec, self._on_timeout, args=(job,))
            job.timer.daemon = True
            job.timer.start()

        logger.info("run started", extra={"jobId": job.id, "command": job.command})
        return self._public(job)

    def status(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise RpcError(
                    RUN_NOT_FOUND,
                    "RUN_NOT_FOUND",
                    {"code": "E_RUN_NOT_FOUND", "id": job_id},
                )
            return self._public(job)

    def cancel(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise RpcError(
                    RUN_NOT_FOUND,
                    "RUN_NOT_FOUND",
                    {"code": "E_RUN_NOT_FOUND", "id": job_id},
                )
            if job.state != "running":
                return self._public(job)
            job.cancel_requested = True
            process = job.process
        if process is not None:
            _terminate_tree(process)
        logger.info("run cancel requested", extra={"jobId": job_id})
        return self.status(job_id)

    def list(self, limit: int = 20) -> dict[str, Any]:
        with self._lock:
            jobs = sorted(self._jobs.values(), key=lambda item: item.started_at, reverse=True)
            return {
                "jobs": [self._public(job, include_log=False) for job in jobs[: max(1, limit)]],
                "activeJobId": self._active_id,
            }

    def stop_all(self) -> None:
        with self._lock:
            running = [job for job in self._jobs.values() if job.state == "running"]
        for job in running:
            with contextlib.suppress(RpcError):
                self.cancel(job.id)
        for job in running:
            if job.thread is not None:
                job.thread.join(timeout=5)

    # -- internals --------------------------------------------------------
    def _watch(self, job: Job) -> None:
        process = job.process
        started = time.monotonic()
        if process is None:
            self._finish(job, state="failed", exit_code=None)
            return
        try:
            stdout = process.stdout
            assert stdout is not None
            try:
                for line in stdout:
                    text = line.rstrip("\r\n")
                    if not text:
                        continue
                    with self._lock:
                        job.log.append(text)
                    self._emit("run.log", jobId=job.id, stream="stdout", line=text)
            finally:
                stdout.close()
            exit_code = process.wait()
        except Exception as exc:  # noqa: BLE001 - watcher thread boundary
            logger.exception("run watcher failed", extra={"jobId": job.id})
            with self._lock:
                job.log.append(f"[sidecar] watcher failed: {exc}")
            self._finish(job, state="failed", exit_code=None)
            self._emit(
                "run.finished",
                jobId=job.id,
                state="failed",
                exitCode=None,
                durationMs=int((time.monotonic() - started) * 1000),
                error=str(exc),
            )
            return

        state = "succeeded" if exit_code == 0 else "failed"
        if job.cancel_requested:
            state = "canceled"
        if job.timed_out:
            state = "failed"
        self._finish(job, state=state, exit_code=exit_code)
        with self._lock:
            duration_ms = job.duration_ms
        self._emit(
            "run.finished",
            jobId=job.id,
            state=state,
            exitCode=exit_code,
            durationMs=duration_ms,
            timedOut=job.timed_out,
        )
        try:
            self.context.workspace.notify_run_finished()
        except Exception:  # noqa: BLE001 - workspace refresh must not break a run
            logger.exception("workspace run refresh failed", extra={"jobId": job.id})
        logger.info(
            "run finished",
            extra={
                "jobId": job.id,
                "state": state,
                "exitCode": exit_code,
                "durationMs": duration_ms,
            },
        )

    def _finish(self, job: Job, *, state: str, exit_code: int | None) -> None:
        with self._lock:
            job.state = state
            job.exit_code = exit_code
            job.finished_at = utc_now()
            if job.duration_ms is None:
                job.duration_ms = _duration_ms(job.started_at)
            if self._active_id == job.id:
                self._active_id = None
            timer = job.timer
        if timer is not None:
            timer.cancel()

    def _on_timeout(self, job: Job) -> None:
        with self._lock:
            if job.state != "running":
                return
            job.timed_out = True
            job.cancel_requested = True
            process = job.process
        logger.warning("run timeout", extra={"jobId": job.id})
        if process is not None:
            _terminate_tree(process)

    def _prune(self) -> None:
        if len(self._jobs) <= MAX_JOBS:
            return
        finished = sorted(
            (job for job in self._jobs.values() if job.state != "running"),
            key=lambda item: item.started_at,
        )
        for job in finished[: len(self._jobs) - MAX_JOBS]:
            self._jobs.pop(job.id, None)

    def _public(self, job: Job, *, include_log: bool = True) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "jobId": job.id,
            "label": job.label,
            "state": job.state,
            "command": job.command,
            "cwd": job.cwd,
            "startedAt": job.started_at,
            "finishedAt": job.finished_at,
            "exitCode": job.exit_code,
            "durationMs": job.duration_ms,
            "timedOut": job.timed_out,
            "cancelRequested": job.cancel_requested,
        }
        if include_log:
            payload["logTail"] = list(job.log)[-LOG_TAIL:]
            payload["logLines"] = len(job.log)
        return payload

    def _emit(self, event_type: str, **payload: Any) -> None:
        sink = getattr(self.context, "event_sink", None)
        if sink is not None:
            sink(event_type, payload)


def _build_command(layout: EngineLayout, params: Params) -> list[str]:
    targets = params.as_str_list("targets", default=["tests"]) or ["tests"]
    validated: list[str] = []
    for target in targets:
        validated.append(_validate_target(layout, target))

    keyword = params.as_str("keyword", default="", allow_empty=True)
    markers = params.as_str("markers", default="", allow_empty=True)
    env = params.as_str("env", default=None, choices=VALID_ENVS)
    extra = params.as_str_list("extraArgs", default=[]) or []
    for arg in extra:
        if not arg.startswith("-") or "\x00" in arg or "\n" in arg:
            raise _invalid_arg(arg)

    command = [str(layout.python), "-m", "pytest", "-q", *validated]
    if markers:
        command.extend(["-m", markers])
    if keyword:
        command.extend(["-k", keyword])
    if env:
        command.extend(["--env", env])
    # Give the workspace a fresh junit report for ``lastRun`` even when the
    # project does not configure one in addopts. The path is watched.
    junit_dir = layout.engine_root / ".tmp"
    with contextlib.suppress(OSError):
        junit_dir.mkdir(parents=True, exist_ok=True)
    command.append(f"--junitxml={junit_dir / 'sidecar-junit.xml'}")
    command.extend(extra)
    return command


def _validate_target(layout: EngineLayout, target: str) -> str:
    if not target or target.startswith("-") or "\x00" in target or "\n" in target:
        raise _invalid_target(target)
    file_part = target.split("::", 1)[0]
    candidate = Path(file_part)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise _invalid_target(target)
    resolved = (layout.engine_root / candidate).resolve()
    try:
        resolved.relative_to(layout.engine_root.resolve())
    except ValueError as exc:
        raise _invalid_target(target) from exc
    if not resolved.exists():
        raise _invalid_target(target, "路径不存在")
    return target


def _invalid_target(target: str, detail: str = "必须是 engine 内的相对路径") -> RpcError:
    return RpcError(
        -32602,
        "INVALID_PARAMS",
        {"method": "run.start", "field": "targets", "detail": f"{detail}：{target!r}"},
    )


def _invalid_arg(arg: str) -> RpcError:
    return RpcError(
        -32602,
        "INVALID_PARAMS",
        {
            "method": "run.start",
            "field": "extraArgs",
            "detail": f"额外参数必须以 - 开头且不能含换行：{arg!r}",
        },
    )


def _spawn(command: list[str], cwd: Path) -> subprocess.Popen[str]:
    env = worker_env()
    kwargs: dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = _CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(
        command,
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        env=env,
        **kwargs,
    )


def _terminate_tree(process: subprocess.Popen[str]) -> None:
    if sys.platform == "win32":
        with contextlib.suppress(OSError):
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=_CREATE_NO_WINDOW,
                check=False,
            )
    elif os.name == "posix":
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(os.getpgid(process.pid), 15)
    with contextlib.suppress(OSError):
        process.kill()


def _duration_ms(started_at: str) -> int:
    try:
        started = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
    except ValueError:
        return 0
    return max(0, int((datetime.now(UTC) - started).total_seconds() * 1000))
