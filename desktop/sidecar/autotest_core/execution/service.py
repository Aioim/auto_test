"""Async run service for v2 projects (command mode).

The RPC ``run.start`` must return immediately; this service owns the worker
thread, the cancel event and the log tail. The ledger remains the source of
truth: a finished run is only visible through :class:`RunLedger`.

The UI still speaks the v1 status vocabulary (``passed`` / ``failed`` /
``running``), so responses add a ``status`` field derived from the ledger
``state``; the ledger itself stays on the documented v2 vocabulary.
"""

from __future__ import annotations

import contextlib
import threading
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..analysis.executor import ExecutorError, validate_run_finished
from ..errors import (
    EDIT_FAILED,
    ENGINE_NOT_FOUND,
    ENGINE_RESULTS,
    RUN_BUSY,
    RUN_NOT_FOUND,
    UNSUPPORTED,
    RpcError,
)
from ..ledger.store import LedgerError, RunLedger, new_run_id
from ..results.index import build_index
from ..results.parsers.junit import ResultsError
from .command import CommandError
from .pipeline import RunRequest, execute_run, import_results
from .runner import RunnerError

__all__ = ["RunServiceV2"]

LOG_TAIL_LINES = 2000


@dataclass
class _Job:
    run_id: str
    started_at: str
    label: str
    cancel: threading.Event = field(default_factory=threading.Event)
    state: str = "running"
    run: dict[str, Any] | None = None
    error: str | None = None
    logs: deque[str] = field(default_factory=lambda: deque(maxlen=LOG_TAIL_LINES))


class RunServiceV2:
    def __init__(self, context: Any) -> None:
        self.context = context
        self.ledger = RunLedger(context.app_data)
        self._lock = threading.Lock()
        self._jobs: dict[str, _Job] = {}

    # -- start / cancel ---------------------------------------------------
    def start(self, params: Mapping[str, Any]) -> dict[str, Any]:
        workspace = self._workspace()
        manifest = workspace.manifest
        if manifest is None:
            raise RpcError(
                ENGINE_NOT_FOUND,
                "ENGINE_NOT_FOUND",
                {
                    "code": "E_ENGINE_NOT_FOUND",
                    "message": "项目没有绑定 v2 引擎，不能运行",
                    "hint": "在项目里声明 engine.id 并提供 autotest.engine.yaml",
                },
            )
        if not manifest.available["run"]:
            raise RpcError(
                UNSUPPORTED,
                "UNSUPPORTED",
                {"code": "E_UNSUPPORTED", "message": "该引擎没有 execution 能力"},
            )
        with self._lock:
            active = next(
                (job for job in self._jobs.values() if job.state == "running"),
                None,
            )
            if active is not None:
                raise RpcError(
                    RUN_BUSY,
                    "RUN_BUSY",
                    {"code": "E_RUN_BUSY", "activeJobId": active.run_id},
                )
            run_id = new_run_id()
            job = _Job(
                run_id=run_id,
                started_at=_now(),
                label=str(params.get("label") or "运行"),
            )
            self._jobs[run_id] = job
        cases = self._cases(workspace)
        thread = threading.Thread(
            target=self._execute,
            args=(job, manifest, cases, dict(params)),
            name=f"run-v2-{run_id}",
            daemon=True,
        )
        thread.start()
        return {
            "runId": run_id,
            "state": "running",
            "status": "running",
            "startedAt": job.started_at,
            "label": job.label,
        }

    def _execute(
        self,
        job: _Job,
        manifest: Any,
        cases: Sequence[Mapping[str, Any]],
        params: Mapping[str, Any],
    ) -> None:
        workspace = self.context.workspace_v2
        timeout_sec = int(params.get("timeoutSec") or 1800)
        from ..engines.toolchain import project_python

        python = project_python(
            self.context.project_configs,
            workspace.root,
            engine_root=manifest.root,
        )
        request = RunRequest(
            project_root=workspace.root,
            manifest=manifest,
            cases=cases,
            targets=[str(item) for item in params.get("targets") or []],
            filters=params.get("filters") or {},
            env=params.get("env"),
            label=job.label,
            source="live",
            timeout_ms=max(1, timeout_sec) * 1000,
            cancel=job.cancel,
            on_line=lambda line: self._log(job, line),
            python=python,
        )
        try:
            watcher = getattr(self.context, "watcher_v2", None)
            if watcher is not None:
                watcher.set_running(True)
            if manifest.execution.mode == "adapter":
                run = self._run_adapter(job, manifest, cases, params)
            else:
                run = execute_run(request, self.ledger, run_id=job.run_id)
        except (
            CommandError,
            RunnerError,
            ResultsError,
            LedgerError,
            ExecutorError,
            OSError,
        ) as exc:
            job.state = "failed"
            job.error = str(exc)
            self._emit(
                "run.finished",
                {
                    "runId": job.run_id,
                    "state": "failed",
                    "message": str(exc),
                },
            )
            return
        except Exception as exc:  # noqa: BLE001 - a worker must never die silently
            job.state = "failed"
            job.error = str(exc)
            self._emit(
                "run.finished",
                {
                    "runId": job.run_id,
                    "state": "failed",
                    "message": "运行失败",
                },
            )
            return
        finally:
            watcher = getattr(self.context, "watcher_v2", None)
            if watcher is not None:
                watcher.set_running(False)
        job.run = run
        job.state = "finished"
        self._emit(
            "run.finished",
            {
                "runId": job.run_id,
                "state": run.get("state"),
                "status": _ui_status(run),
                "exitCode": run.get("exitCode"),
                "durationMs": run.get("durationMs"),
                "counts": run.get("counts"),
                "unmatched": len(run.get("unmatched") or []),
            },
        )

    def _run_adapter(
        self,
        job: _Job,
        manifest: Any,
        cases: Sequence[Mapping[str, Any]],
        params: Mapping[str, Any],
    ) -> dict[str, Any]:
        lifecycle = getattr(self.context, "analyzer_v2", None)
        if lifecycle is None:
            raise RunnerError("Executor 未初始化")
        outcome = lifecycle.run_adapter(
            run_id=job.run_id,
            targets=[str(item) for item in params.get("targets") or []],
            filters=dict(params.get("filters") or {}),
            env=params.get("env"),
            timeout_sec=int(params.get("timeoutSec") or 1800),
            on_log=lambda line: self._log(job, line),
        )
        outcome = validate_run_finished(outcome)
        state = {
            "passed": "succeeded",
            "failed": "failed",
            "canceled": "canceled",
            "error": "failed",
        }.get(str(outcome.get("state") or "failed"), "failed")
        finished_at = _now()
        result_cases = [
            case
            for case in outcome.get("cases") or []
            if isinstance(case, dict) and isinstance(case.get("key"), str)
        ]
        counts = {
            "total": int(outcome.get("counts", {}).get("total") or len(result_cases)),
            "passed": int(outcome.get("counts", {}).get("passed") or 0),
            "failed": int(outcome.get("counts", {}).get("failed") or 0),
            "skipped": int(outcome.get("counts", {}).get("skipped") or 0),
            "broken": int(outcome.get("counts", {}).get("broken") or 0),
            "error": int(outcome.get("counts", {}).get("error") or 0),
            "unknown": int(outcome.get("counts", {}).get("unknown") or 0),
            "unmatched": int(outcome.get("counts", {}).get("unmatched") or 0),
        }
        run = {
            "id": job.run_id,
            "source": "live",
            "engine": {"id": manifest.id, "version": manifest.version},
            "label": job.label,
            "env": params.get("env"),
            "command": list(outcome.get("command") or []),
            "cwd": manifest.execution.cwd,
            "startedAt": str(outcome.get("startedAt") or job.started_at),
            "finishedAt": finished_at,
            "durationMs": int(outcome.get("durationMs") or 0),
            "state": state,
            "mode": "adapter",
            "exitCode": outcome.get("exitCode"),
            "counts": counts,
            "catalogCount": len(cases),
            "cases": result_cases,
            "unmatched": [
                item for item in outcome.get("unmatched") or [] if isinstance(item, dict)
            ],
        }
        if job.logs:
            # The log is an audit nicety; a full disk must not fail the run.
            with contextlib.suppress(OSError):
                run["log"] = self.ledger.write_log(
                    manifest.id, job.run_id, "\n".join(job.logs)
                )
        attachments = self._copy_attachments(
            manifest, job.run_id, outcome.get("attachments") or []
        )
        if attachments:
            run["attachments"] = attachments
        # Case/step attachments are part of the report: copy them into the run
        # directory too, otherwise the UI can only show their names.
        self._copy_case_attachments(manifest, job.run_id, run["cases"])
        return self.ledger.append(run)

    def _copy_case_attachments(
        self,
        manifest: Any,
        run_id: str,
        cases: list[dict[str, Any]],
    ) -> None:
        for case in cases:
            if not isinstance(case, dict):
                continue
            raw = case.get("attachments")
            if isinstance(raw, list):
                case["attachments"] = self._copy_attachments(manifest, run_id, raw)
            steps = case.get("steps")
            if isinstance(steps, list):
                self._copy_step_attachments(manifest, run_id, steps)

    def _copy_step_attachments(
        self,
        manifest: Any,
        run_id: str,
        steps: list[Any],
        depth: int = 0,
    ) -> None:
        if depth > 10:
            return
        for step in steps:
            if not isinstance(step, dict):
                continue
            raw = step.get("attachments")
            if isinstance(raw, list):
                step["attachments"] = self._copy_attachments(manifest, run_id, raw)
            nested = step.get("steps")
            if isinstance(nested, list):
                self._copy_step_attachments(manifest, run_id, nested, depth + 1)

    def _copy_attachments(
        self,
        manifest: Any,
        run_id: str,
        items: list[Any],
    ) -> list[dict[str, Any]]:
        import mimetypes
        from pathlib import Path

        workspace = self.context.workspace_v2
        root = Path(workspace.root).resolve()
        copied: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, Mapping):
                continue
            name = str(item.get("name") or "").strip()
            relative = str(item.get("path") or "").replace("\\", "/").lstrip("/")
            if not name or not relative:
                continue
            target = (root / relative).resolve()
            try:
                target.relative_to(root)
            except ValueError:
                continue
            if not target.is_file():
                continue
            try:
                data = target.read_bytes()
            except OSError:
                continue
            mime = (
                str(item.get("mime") or "")
                or mimetypes.guess_type(name)[0]
                or "application/octet-stream"
            )
            stored = self.ledger.write_artifact(
                manifest.id, run_id, f"attachments/{name}", data
            )
            copied.append(
                {
                    "name": name,
                    "path": stored,
                    "size": len(data),
                    "mime": mime,
                }
            )
        return copied

    def _log(self, job: _Job, line: str) -> None:
        # Log lines stay in the bounded in-memory tail read through ``run.log``
        # or an explicit ``run.status(includeTail=true)``; they are not forwarded
        # as one Tauri event per line (the UI never subscribed and a chatty run
        # flooded the event channel).
        job.logs.append(line)

    def cancel(self, run_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(run_id)
        if job is None or job.state != "running":
            return self.status(run_id)
        workspace = self.context.workspace_v2
        manifest = getattr(workspace, "manifest", None)
        if (
            manifest is not None
            and manifest.execution.mode == "adapter"
            and getattr(self.context, "analyzer_v2", None) is not None
        ):
            self.context.analyzer_v2.cancel_adapter(run_id)
        else:
            job.cancel.set()
        return {"runId": run_id, "state": "canceling", "status": "running"}

    # -- reads ------------------------------------------------------------
    def status(self, run_id: str, *, include_tail: bool = False) -> dict[str, Any]:
        """Run state; the diagnostic log tail is opt-in.

        Normal status polling only needs state/counts. ``include_tail=True``
        restores the older shape with ``logTail`` (and ``logLines`` for a
        running or ledger-backed run) and reads the persisted log only then.
        """
        with self._lock:
            job = self._jobs.get(run_id)
        if job is not None and job.state == "running":
            payload: dict[str, Any] = {
                "runId": run_id,
                "state": "running",
                "status": "running",
                "startedAt": job.started_at,
            }
            if include_tail:
                payload["logTail"] = list(job.logs)[-80:]
                payload["logLines"] = len(job.logs)
            return payload
        if job is not None and job.run is not None:
            payload = _ui(job.run)
            if include_tail:
                payload["logTail"] = list(job.logs)[-80:]
            return payload
        if job is not None and job.state == "failed":
            payload = {
                "runId": run_id,
                "state": "failed",
                "status": "failed",
                "startedAt": job.started_at,
                "message": job.error,
            }
            if include_tail:
                payload["logTail"] = list(job.logs)[-80:]
            return payload
        record = self.ledger.find(run_id)
        if record is None:
            raise RpcError(
                RUN_NOT_FOUND,
                "RUN_NOT_FOUND",
                {"code": "E_RUN_NOT_FOUND", "id": run_id},
            )
        payload = _ui(record)
        if not include_tail:
            return payload
        engine_id = str((record.get("engine") or {}).get("id") or "")
        text = (
            self.ledger.read_log(engine_id, run_id) if engine_id else None
        ) or ""
        lines = text.splitlines()
        payload["logTail"] = lines[-80:]
        payload["logLines"] = len(lines)
        return payload

    def recent(self, limit: int = 20) -> dict[str, Any]:
        engine_id = self._engine_id()
        runs = (
            self.ledger.list(engine_id, limit=limit)
            if engine_id
            else self.ledger.history(limit=limit)
        )
        with self._lock:
            active = next(
                (job.run_id for job in self._jobs.values() if job.state == "running"),
                None,
            )
        return {"runs": [_ui(run) for run in runs], "activeRunId": active}

    def latest(self) -> dict[str, Any] | None:
        engine_id = self._engine_id()
        run: dict[str, Any] | None = None
        if engine_id:
            run = self.ledger.latest(engine_id)
        else:
            recent = self.ledger.history(limit=1)
            run = recent[0] if recent else None
        return _ui(run) if run else None

    def history(self, limit: int = 50) -> dict[str, Any]:
        """The same rich document as ``workspace.runs`` (one producer)."""
        return self.index(limit=limit)

    def index(self, limit: int = 50, since: str | None = None) -> dict[str, Any]:
        """Ledger → run-center document (``results.index.build_index``)."""
        return build_index(self.ledger, self._engine_id(), limit=limit, since=since)

    # -- import -----------------------------------------------------------
    def import_run(self, params: Mapping[str, Any]) -> dict[str, Any]:
        workspace = self._workspace()
        manifest = workspace.manifest
        if manifest is None or manifest.execution.results is None:
            raise RpcError(
                UNSUPPORTED,
                "UNSUPPORTED",
                {"code": "E_UNSUPPORTED", "message": "该引擎没有声明结果目录"},
            )
        directory = _resolve_import_dir(params.get("dir"), workspace.root)
        requested_format = params.get("format")
        if requested_format and requested_format != manifest.execution.results.format:
            raise RpcError(
                UNSUPPORTED,
                "UNSUPPORTED",
                {
                    "code": "E_UNSUPPORTED",
                    "message": f"结果格式为 {manifest.execution.results.format}，不能按 {requested_format} 导入",
                },
            )
        try:
            run = import_results(
                manifest,
                workspace.root,
                cases=self._cases(workspace),
                ledger=self.ledger,
                source="import",
                label=str(params.get("label") or ""),
                directory=directory,
            )
        except (ResultsError, LedgerError) as exc:
            raise RpcError(
                ENGINE_RESULTS,
                "ENGINE_RESULTS",
                {"code": "E_RESULTS", "stage": "import", "message": str(exc)},
            ) from exc
        return _ui(run)

    # -- helpers ----------------------------------------------------------
    def _workspace(self) -> Any:
        workspace = self.context.workspace_v2
        if workspace is None:
            raise RpcError(
                ENGINE_NOT_FOUND,
                "ENGINE_NOT_FOUND",
                {"code": "E_ENGINE_NOT_FOUND", "message": "当前项目不是 v2 项目"},
            )
        return workspace

    def _engine_id(self) -> str | None:
        workspace = self.context.workspace_v2
        manifest = getattr(workspace, "manifest", None)
        return manifest.id if manifest is not None else None

    def _cases(self, workspace: Any) -> list[dict[str, Any]]:
        cases: list[dict[str, Any]] = []
        for record in workspace.index.units("cases"):
            payload = record.payload.get("cases")
            if isinstance(payload, list):
                cases.extend(item for item in payload if isinstance(item, dict))
        return cases

    def _emit(self, event: str, payload: dict[str, Any]) -> None:
        sink: Callable[[str, dict[str, Any]], None] | None = self.context.event_sink
        if sink is None:
            return
        # Events are advisory: a failing sink must not break a run.
        with contextlib.suppress(Exception):
            sink(event, payload)


_UI_STATUS = {
    "running": "running",
    "succeeded": "passed",
    "failed": "failed",
    "canceled": "canceled",
    "crashed": "failed",
}


def _ui_status(run: Mapping[str, Any]) -> str:
    return _UI_STATUS.get(str(run.get("state")), "failed")


def _ui(run: Mapping[str, Any]) -> dict[str, Any]:
    return {**run, "status": _ui_status(run)}


def _resolve_import_dir(raw: Any, project_root: Path) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise RpcError(
            EDIT_FAILED,
            "EDIT_FAILED",
            {"code": "E_INVALID_PATH", "message": "dir 不能为空"},
        )
    directory = Path(raw).expanduser()
    if not directory.is_absolute():
        directory = project_root / directory
    try:
        resolved = directory.resolve()
        resolved.relative_to(project_root.resolve())
    except (OSError, ValueError) as exc:
        raise RpcError(
            EDIT_FAILED,
            "EDIT_FAILED",
            {"code": "E_OUTSIDE_ROOT", "message": "结果目录必须位于项目根内"},
        ) from exc
    return resolved


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
