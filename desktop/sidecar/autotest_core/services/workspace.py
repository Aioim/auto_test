"""Workspace orchestration: file service + watcher + semantic providers.

One workspace per open project. It owns the polling watcher, a single recompute
thread, the unit store and the push delta stream. Reads (``semantic.cases`` etc.)
wait for the baseline build; writes (``workspace.refresh``) force a full
rebuild. A failed recompute keeps the previous projections and reports the
error, so the page never loses data because one provider failed.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from collections import deque
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..errors import WORKSPACE_FAILED, RpcError, ScriptFailure
from ..log import get_logger
from .engine import EngineLayout
from .files import FileError, FileService
from .semantic.model import (
    ALL_KINDS,
    BOOTSTRAP_KINDS,
    PROVIDERS,
    SemanticError,
)
from .semantic.providers import EngineProviderHost
from .semantic.store import Dirty, KindDirty, Plan, SemanticStore, diff_projections
from .watch import FileChange, PollingWatcher, WatchSpec

if TYPE_CHECKING:
    from ..context import Context

logger = get_logger("workspace")

DEFAULT_INTERVAL_MS = 800
DEFAULT_DEBOUNCE_MS = 350
MAX_STALE_RETRIES = 2
#: A failed plan is retried a couple of times, then surfaced as an error. This
#: matters for transient E_IO/timeout failures where dropping ``dirty`` would
#: leave the UI stale until the next unrelated file save.
MAX_PLAN_RETRIES = 2

#: Watch spec name → sidecar storage root. Watch specs are finer grained than
#: storage roots so diagnostics can name the source (tests / junit / ...).
SPEC_ROOTS: dict[str, str] = {
    "tests": "engine",
    "data": "engine",
    "config": "engine",
    "junit": "engine",
    "junit-project": "project",
    "allure": "engine",
    "git": "project",
}


def _env_int(name: str, default: int, minimum: int) -> int:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        return default


def _rpc_error(error: Mapping[str, Any] | None) -> RpcError:
    data = dict(error or {})
    return RpcError(
        WORKSPACE_FAILED,
        "WORKSPACE_FAILED",
        {
            "code": str(data.get("code") or "E_IO"),
            "stage": str(data.get("stage") or "semantic"),
            "message": str(data.get("message") or "语义扫描失败"),
            "detail": data.get("detail"),
        },
    )


class WorkspaceService:
    def __init__(self, context: Context) -> None:
        self.context = context
        self._lock = threading.RLock()
        self._cv = threading.Condition(self._lock)
        self._layout: EngineLayout | None = None
        self._workspace_id: str | None = None
        self._files: FileService | None = None
        self._host: EngineProviderHost | None = None
        self._store: SemanticStore | None = None
        self._watcher: PollingWatcher | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._dirty: Dirty | None = None
        self._plans: deque[Plan] = deque()
        self._active_plan: Plan | None = None
        self._phase = "idle"
        # A file-level plan builds only the changed units; it must not satisfy a
        # later full ``semantic.cases``/``semantic.data`` read. Keep the two
        # states separate so partial watcher work cannot become a baseline.
        self._built_kinds: set[str] = set()
        self._complete_kinds: set[str] = set()
        self._kind_errors: dict[str, dict[str, Any]] = {}
        self._last_error: dict[str, Any] | None = None
        self._generation = 0
        self._busy = False
        self._runs_requested = False
        self._last_event_at: float | None = None
        self._opened_at: str | None = None
        self._retries: dict[str, int] = {}
        self._plan_failures: dict[Any, int] = {}

    # -- lifecycle --------------------------------------------------------
    def open(self) -> dict[str, Any]:
        layout = self.context.require_layout()
        project = self.context.project
        if project is None:
            raise RpcError(
                WORKSPACE_FAILED,
                "WORKSPACE_FAILED",
                {
                    "code": "E_NO_PROVIDER",
                    "stage": "resolve",
                    "message": "尚未打开项目",
                    "detail": "先调用 project.open",
                },
            )
        self.close(emit=False)
        with self._cv:
            generation = self._generation + 1
            self._generation = generation
            self._layout = layout
            self._workspace_id = hashlib.sha1(f"{layout.project_root}|{layout.engine_root}".encode()).hexdigest()[:12]
            self._files = FileService({"engine": layout.engine_root, "project": layout.project_root})
            self._host = EngineProviderHost(layout, timeout=self.context.snapshot_timeout)
            tmp_dir = layout.engine_root / ".tmp"
            self._store = SemanticStore(
                last_run_path=_safe_last_run_path(layout),
                legacy_last_run_paths=(
                    layout.project_root / ".tmp" / "snapshot-last-run.json",
                    tmp_dir / "snapshot-last-run.json",
                ),
            )
            interval = _env_int("AUTOTEST_WATCH_INTERVAL_MS", DEFAULT_INTERVAL_MS, 200)
            debounce = _env_int("AUTOTEST_WATCH_DEBOUNCE_MS", DEFAULT_DEBOUNCE_MS, 0)
            self._watcher = PollingWatcher(
                self._watch_specs(layout),
                interval_ms=interval,
                debounce_ms=debounce,
                # Capture the generation so a late batch from the previous
                # workspace can never invalidate the newly opened store.
                on_batch=lambda changes, truncated: self._on_batch(generation, changes, truncated),
            )
            self._phase = "building"
            self._built_kinds = set()
            self._complete_kinds = set()
            self._kind_errors = {}
            self._last_error = None
            self._dirty = None
            self._plans.clear()
            self._active_plan = None
            self._runs_requested = False
            self._retries = {}
            self._plan_failures = {}
            self._opened_at = _now_iso()
            stop = threading.Event()
            self._stop = stop
            self._thread = threading.Thread(
                target=self._worker_loop,
                args=(generation, stop),
                name="autotest-semantic",
                daemon=True,
            )
            bootstrap = Dirty()
            for kind in BOOTSTRAP_KINDS:
                bootstrap.touch(kind).all = True
            self._dirty = bootstrap
            self._thread.start()
            self._watcher.prime()
            self._watcher.start()
            self._cv.notify_all()
        logger.info(
            "workspace opened",
            extra={
                "workspaceId": self._workspace_id,
                "engineRoot": str(layout.engine_root),
                "intervalMs": interval,
                "debounceMs": debounce,
            },
        )
        return self.manifest()

    def close(self, *, emit: bool = True) -> None:
        with self._cv:
            workspace_id = self._workspace_id
            self._generation += 1
            self._stop.set()
            self._dirty = None
            self._plans.clear()
            self._active_plan = None
            watcher = self._watcher
            thread = self._thread
            host = self._host
            self._watcher = None
            self._thread = None
            self._host = None
            self._cv.notify_all()
        if watcher is not None:
            watcher.stop()
        # Cancel an in-flight semantic worker before joining: otherwise close
        # (project switch / app exit) leaves pytest running for up to the full
        # snapshot timeout after ``close`` has already returned.
        if host is not None:
            host.close()
        if thread is not None and thread.is_alive():
            thread.join(timeout=5)
        with self._lock:
            self._phase = "idle"
            self._built_kinds = set()
            self._complete_kinds = set()
            self._kind_errors = {}
            self._plans.clear()
            self._active_plan = None
            self._store = None
            self._files = None
            self._host = None
            self._layout = None
        if emit and workspace_id:
            self._emit("workspace.closed", {"workspaceId": workspace_id})

    # -- public reads -----------------------------------------------------
    def manifest(self) -> dict[str, Any]:
        with self._lock:
            layout = self._layout
            if layout is None or self._workspace_id is None:
                raise RpcError(
                    WORKSPACE_FAILED,
                    "WORKSPACE_FAILED",
                    {
                        "code": "E_NO_PROVIDER",
                        "stage": "resolve",
                        "message": "工作区尚未打开",
                        "detail": None,
                    },
                )
            return {
                "workspaceId": self._workspace_id,
                "projectRoot": str(layout.project_root),
                "engineRoot": str(layout.engine_root),
                "workspaceVersion": self._store.workspace_version() if self._store else "",
                "providers": [
                    {
                        "kind": spec.kind,
                        "granularity": spec.granularity,
                        "include": list(spec.include),
                        "globalInputs": list(spec.global_inputs),
                        "provides": list(spec.provides),
                        "version": spec.version,
                    }
                    for spec in PROVIDERS
                ],
                "watching": bool(self._watcher and self._watcher.watching),
                "built": sorted(self._built_kinds),
                "complete": sorted(self._complete_kinds),
                "phase": self._phase,
                "generatedAt": self._opened_at,
            }

    def status(self) -> dict[str, Any]:
        with self._lock:
            manifest = self.manifest() if self._layout is not None else None
            store = self._store
            watcher = self._watcher
            counts = self._counts(store)
            return {
                "workspace": manifest,
                "phase": self._phase,
                "versions": store.versions() if store is not None else {},
                "builtKinds": sorted(self._built_kinds),
                "completeKinds": sorted(self._complete_kinds),
                "watching": bool(watcher and watcher.watching),
                "watch": watcher.status() if watcher is not None else None,
                "counts": counts,
                "lastError": self._last_error,
                "lastEventAt": self._last_event_at,
            }

    def get(self, kind: str, since: str | None = None) -> dict[str, Any]:
        self._ensure(kind)
        assert self._store is not None
        versions = self._store.versions()
        if since and versions.get(kind) == since:
            return {"version": since, "unchanged": True}
        return self._store.full(kind)

    def delta(self, since: Mapping[str, str] | None) -> dict[str, Any]:
        self._ensure(None)
        assert self._store is not None
        payload = self._store.delta(dict(since or {}))
        with self._lock:
            payload["workspaceId"] = self._workspace_id
            payload["ts"] = _now_iso()
            payload["warnings"] = self._store.collect_warnings()
        return payload

    def refresh(self, kinds: Iterable[str] | None = None) -> dict[str, Any]:
        with self._lock:
            if self._layout is None or self._store is None:
                raise RpcError(
                    WORKSPACE_FAILED,
                    "WORKSPACE_FAILED",
                    {
                        "code": "E_NO_PROVIDER",
                        "stage": "resolve",
                        "message": "工作区尚未打开",
                        "detail": None,
                    },
                )
            requested = [kind for kind in (kinds or ALL_KINDS) if kind in ALL_KINDS]
            if not requested:
                requested = list(ALL_KINDS)
            full = Dirty()
            for kind in requested:
                full.touch(kind).all = True
            self._enqueue_locked(full)
            deadline = time.monotonic() + self.context.snapshot_timeout + 5
            while True:
                if not self._busy and self._dirty is None and not self._plans:
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RpcError(
                        WORKSPACE_FAILED,
                        "WORKSPACE_FAILED",
                        {
                            "code": "E_TIMEOUT",
                            "stage": "refresh",
                            "message": "重新扫描超时",
                            "detail": None,
                        },
                    )
                self._cv.wait(min(remaining, 0.5))
            # A failed refresh must not report success just because the
            # workspace was already ``ready`` before it started. Only the
            # requested kinds matter; a failed Git plan must not fail a data
            # refresh.
            error_kinds = set(requested)
            if "data" in error_kinds:
                error_kinds.add("dataMeta")
            failure = next(
                (self._kind_errors[kind] for kind in error_kinds if kind in self._kind_errors),
                None,
            )
            if failure is not None:
                raise _rpc_error(failure)
            if "runs" in requested:
                self._runs_requested = True
            versions = self._store.versions()
            result: dict[str, Any] = {
                "workspaceId": self._workspace_id,
                "workspaceVersion": self._store.workspace_version(),
                "ts": _now_iso(),
                "reason": "refresh",
                "versions": versions,
                "kinds": {
                    kind: self._store.full(kind) for kind in requested if kind in ("cases", "data", "git", "runs")
                },
                "warnings": self._store.collect_warnings(),
            }
            return result

    def notify_run_finished(self) -> None:
        with self._lock:
            if self._layout is None:
                return
            dirty = Dirty()
            dirty.touch("junit").all = True
            if self._runs_requested:
                dirty.touch("runs").all = True
            self._enqueue_locked(dirty)

    # -- watcher / worker -------------------------------------------------
    def files(self) -> FileService:
        with self._lock:
            if self._files is None:
                raise RpcError(
                    WORKSPACE_FAILED,
                    "WORKSPACE_FAILED",
                    {
                        "code": "E_NO_PROVIDER",
                        "stage": "resolve",
                        "message": "工作区尚未打开",
                        "detail": None,
                    },
                )
            return self._files

    def start_watching(self) -> dict[str, Any]:
        with self._lock:
            watcher = self._watcher
            if watcher is None:
                raise RpcError(
                    WORKSPACE_FAILED,
                    "WORKSPACE_FAILED",
                    {
                        "code": "E_NO_PROVIDER",
                        "stage": "resolve",
                        "message": "工作区尚未打开",
                        "detail": None,
                    },
                )
            watcher.start()
            return watcher.status()

    def stop_watching(self) -> dict[str, Any]:
        with self._lock:
            watcher = self._watcher
            if watcher is None:
                return {"watching": False}
            watcher.stop()
            return watcher.status()

    def watch_status(self) -> dict[str, Any]:
        with self._lock:
            watcher = self._watcher
            if watcher is None:
                return {"watching": False}
            return watcher.status()

    def _watch_specs(self, layout: EngineLayout) -> list[WatchSpec]:
        engine = layout.engine_root
        project = layout.project_root
        return [
            WatchSpec(name="tests", root=engine, extensions=(".py",)),
            WatchSpec(name="data", root=engine, extensions=(".yaml",)),
            WatchSpec(
                name="config",
                root=engine,
                exact_files=("pyproject.toml", "pytest.ini", "setup.cfg", "tox.ini"),
            ),
            WatchSpec(
                name="junit",
                root=engine,
                exact_files=(
                    ".tmp/sidecar-junit.xml",
                    ".tmp/pytest-temp/junit.xml",
                    "output/junit.xml",
                    "junit.xml",
                ),
            ),
            WatchSpec(
                name="junit-project",
                root=project,
                exact_files=(".tmp/pytest-temp/junit.xml",),
            ),
            WatchSpec(
                name="allure",
                root=engine,
                include_names=(
                    "*-result.json",
                    "*-container.json",
                    "environment.properties",
                ),
                include_prefixes=("output/allure-results/",),
            ),
            WatchSpec(
                name="git",
                root=project,
                exact_files=(
                    ".git/HEAD",
                    ".git/index",
                    ".git/packed-refs",
                    ".git/logs/HEAD",
                    ".git",
                ),
                include_prefixes=(".git/refs/",),
            ),
        ]

    def _on_batch(self, generation: int, changes: list[FileChange], truncated: bool) -> None:
        payload: dict[str, Any] | None = None
        with self._lock:
            store = self._store
            if generation != self._generation or store is None or self._layout is None:
                return
            mapped = [(SPEC_ROOTS.get(change.root, change.root), change.path) for change in changes]
            self._last_event_at = time.time()
            payload = {
                "workspaceId": self._workspace_id,
                "seq": (self._watcher.status().get("seq") if self._watcher else 0),
                "files": [change.as_dict() for change in changes[:500]],
                "truncated": truncated,
            }
            dirty = store.invalidate(mapped, truncated=truncated)
        # Emit after releasing the workspace lock: fs.changed can be large and
        # must not block status/refresh calls behind a stdout write. Emit before
        # enqueueing so the diagnostic event precedes the recompute it causes.
        if payload is not None:
            self._emit("fs.changed", payload)
        if not dirty.empty():
            with self._lock:
                if generation == self._generation and self._store is not None:
                    self._enqueue_locked(dirty)

    def _enqueue_locked(self, dirty: Dirty) -> None:
        if self._stop.is_set():
            return
        if self._dirty is None:
            self._dirty = Dirty()
        self._dirty.merge(dirty)
        self._cv.notify_all()

    def _worker_loop(self, generation: int, stop: threading.Event) -> None:
        while not stop.is_set():
            plan: Plan | None = None
            with self._cv:
                while not self._plans and self._dirty is None and not stop.is_set():
                    self._cv.wait(0.5)
                if stop.is_set():
                    return
                if not self._plans and self._dirty is not None:
                    dirty = self._dirty
                    self._dirty = None
                    if self._store is not None:
                        self._plans.extend(self._store.plan(dirty))
                if self._plans:
                    plan = self._plans.popleft()
                    self._active_plan = plan
                    self._busy = True
            if plan is None:
                with self._cv:
                    self._busy = False
                    self._cv.notify_all()
                continue
            try:
                self._process_plan(plan, generation)
            except ScriptFailure as exc:
                self._fail(exc.code, exc.stage, exc.message, exc.detail, generation, kinds=plan.kinds)
                self._requeue_failed(_dirty_of_plan(plan), generation)
            except SemanticError as exc:
                self._fail(exc.code, exc.stage, str(exc), exc.detail, generation, kinds=plan.kinds)
                self._requeue_failed(_dirty_of_plan(plan), generation)
            except Exception as exc:  # noqa: BLE001 - worker thread boundary
                logger.exception("semantic recompute failed")
                self._fail(
                    "E_IO",
                    "semantic",
                    str(exc) or type(exc).__name__,
                    None,
                    generation,
                    kinds=plan.kinds,
                )
                self._requeue_failed(_dirty_of_plan(plan), generation)
            finally:
                with self._cv:
                    self._active_plan = None
                    self._busy = False
                    self._cv.notify_all()

    def _process_plan(self, plan: Plan, generation: int) -> None:
        with self._lock:
            if generation != self._generation:
                return
            store = self._store
            host = self._host
            files = self._files
            workspace_id = self._workspace_id
            if store is None or host is None or files is None:
                return
            was_building = self._phase == "building" and not self._complete_kinds
            old = store.projections()

        expected: dict[str, str] = {}
        for path in plan.paths:
            try:
                version = files.read_hash("engine", path)
            except FileError:
                version = None
            if version:
                expected[path] = version
        result = host.compute(
            mode=plan.mode,
            kinds=plan.kinds,
            files=plan.files,
            expected_hashes=expected,
        )
        if result.stale and plan.mode == "all" and any(kind in ("cases", "data") for kind in plan.kinds):
            # A stale input invalidates the whole-file replace: keep the old
            # units and retry the affected paths instead of dropping files.
            self._schedule_stale(result.stale, generation)
            return
        with self._lock:
            if generation != self._generation or self._store is None:
                return
            self._store.after_plan(plan, result.units, result.stale)
            self._store.merge_meta(result.meta)
            self._store.merge_warnings(
                result.warnings,
                replace=plan.mode == "all" and bool({"data", "dataMeta"} & set(plan.kinds)),
            )
            self._built_kinds.update(plan.kinds)
            if plan.mode == "all":
                # Only a mode=all plan covers every file. A watcher file batch
                # must never satisfy a later full projection read.
                self._complete_kinds.update(plan.kinds)
            for kind in plan.kinds:
                self._kind_errors.pop(kind, None)
            self._last_error = self._latest_error_locked()
            if set(BOOTSTRAP_KINDS).issubset(self._complete_kinds):
                self._phase = "ready"
            self._plan_failures.pop(_dirty_key(_dirty_of_plan(plan)), None)
            self._retries.clear()
            self._cv.notify_all()

        if result.stale:
            self._schedule_stale(result.stale, generation)

        delta: dict[str, Any] | None = None
        with self._lock:
            if generation != self._generation or self._store is None:
                return
            new = self._store.projections()
            candidate = diff_projections(old, new)
            candidate["workspaceId"] = workspace_id
            candidate["ts"] = _now_iso()
            candidate["reason"] = "watch"
            candidate["warnings"] = self._store.collect_warnings()
            if candidate.get("kinds") and not was_building:
                delta = candidate
            self._cv.notify_all()
        # Serializing a large cases delta and writing stdout must not hold the
        # workspace lock: status/watch callbacks would stall behind it.
        if delta is not None:
            self._emit("workspace.changed", delta)

    def _schedule_stale(self, paths: Iterable[str], generation: int) -> None:
        # ``_enqueue_locked`` calls ``Condition.notify_all``, which raises when
        # the condition lock is not held. Callers are outside the lock, so this
        # method must acquire it itself.
        with self._lock:
            if generation != self._generation or self._stop.is_set():
                return
            for path in paths:
                count = self._retries.get(path, 0)
                if count >= MAX_STALE_RETRIES:
                    continue
                self._retries[path] = count + 1
                kind = "data" if path.startswith("test_data/test_cases/") else "cases"
                self._enqueue_locked(Dirty(kinds={kind: KindDirty(paths={path})}))

    def _requeue_failed(self, dirty: Dirty, generation: int) -> None:
        """Keep a failed batch so a transient error does not lose file changes."""
        with self._lock:
            if generation != self._generation or self._stop.is_set():
                return
            key = _dirty_key(dirty)
            count = self._plan_failures.get(key, 0)
            if count >= MAX_PLAN_RETRIES:
                # Stop retrying this batch, but do not poison a future change
                # with the same dirty shape.
                self._plan_failures.pop(key, None)
                return
            self._plan_failures[key] = count + 1
            self._enqueue_locked(dirty)
            logger.info(
                "semantic batch requeued",
                extra={"attempt": count + 1, "kinds": sorted(dirty.kinds)},
            )

    def _latest_error_locked(self) -> dict[str, Any] | None:
        for error in self._kind_errors.values():
            return dict(error)
        return None

    def _pending_full_kinds_locked(self) -> set[str]:
        """Kinds with a queued, or currently running, full rebuild."""
        pending: set[str] = set()
        if self._dirty is not None:
            if self._dirty.truncated:
                pending.update(ALL_KINDS)
            for kind, item in self._dirty.kinds.items():
                if item.all:
                    pending.add(kind)
        for plan in self._plans:
            if plan.mode == "all":
                pending.update(plan.kinds)
        if self._active_plan is not None and self._active_plan.mode == "all":
            pending.update(self._active_plan.kinds)
        return pending

    def _fail(
        self,
        code: str,
        stage: str,
        message: str,
        detail: str | None,
        generation: int,
        *,
        kinds: Iterable[str] = (),
    ) -> None:
        payload: dict[str, Any] | None = None
        failed_kinds = sorted(set(kinds))
        with self._lock:
            if generation != self._generation:
                return
            error = {
                "code": code,
                "stage": stage,
                "message": message,
                "detail": detail,
            }
            for kind in failed_kinds:
                self._kind_errors[kind] = dict(error)
            self._last_error = self._latest_error_locked() or dict(error)
            if not set(BOOTSTRAP_KINDS).issubset(self._complete_kinds):
                self._phase = "error"
            payload = {
                "workspaceId": self._workspace_id,
                "kinds": failed_kinds,
                **error,
                "ts": _now_iso(),
            }
            self._cv.notify_all()
        if payload is not None:
            self._emit("workspace.error", payload)
        logger.warning(
            "semantic recompute failed",
            extra={"code": code, "stage": stage, "detail": detail, "kinds": failed_kinds},
        )

    @staticmethod
    def _ensure_kinds(kind: str | None) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Return ``(wait_for, request)`` for a projection request.

        ``cases`` additionally asks for ``junit`` so the first case list gets
        ``lastRun`` as soon as the cheap report parse finishes. It does not wait
        for it: the cases projection is useful before the join is available.
        ``data`` needs ``dataMeta`` before the source filter is trustworthy, so
        both are requested and awaited.
        """
        if kind is None:
            return BOOTSTRAP_KINDS, BOOTSTRAP_KINDS
        if kind == "data":
            return ("data", "dataMeta"), ("data", "dataMeta")
        if kind == "cases":
            return ("cases",), ("cases", "junit")
        return (kind,), (kind,)

    def _ensure(self, kind: str | None) -> None:
        deadline = time.monotonic() + self.context.snapshot_timeout + 5
        with self._cv:
            if self._layout is None or self._store is None:
                raise RpcError(
                    WORKSPACE_FAILED,
                    "WORKSPACE_FAILED",
                    {
                        "code": "E_NO_PROVIDER",
                        "stage": "resolve",
                        "message": "工作区尚未打开",
                        "detail": None,
                    },
                )
            wait_for, request = self._ensure_kinds(kind)
            pending = self._pending_full_kinds_locked()
            # ``_built_kinds`` is not enough: a watcher file batch can build a
            # single unit before the first full read. ``_complete_kinds`` is the
            # only state that satisfies a full projection request.
            missing = [
                item
                for item in request
                if item not in self._complete_kinds and item not in pending
            ]
            if missing:
                if "runs" in missing:
                    self._runs_requested = True
                dirty = Dirty()
                for item in missing:
                    dirty.touch(item).all = True
                self._enqueue_locked(dirty)
                pending.update(missing)
            while True:
                if all(item in self._complete_kinds for item in wait_for):
                    return
                pending = self._pending_full_kinds_locked()
                failed = (
                    None
                    if self._busy
                    else next(
                        (
                            self._kind_errors[item]
                            for item in wait_for
                            if item not in self._complete_kinds
                            and item not in pending
                            and item in self._kind_errors
                        ),
                        None,
                    )
                )
                if failed is not None:
                    raise _rpc_error(failed)
                if not self._busy and self._phase == "error" and self._last_error:
                    raise _rpc_error(self._last_error)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RpcError(
                        WORKSPACE_FAILED,
                        "WORKSPACE_FAILED",
                        {
                            "code": "E_TIMEOUT",
                            "stage": "build",
                            "message": "语义基线构建超时",
                            "detail": None,
                        },
                    )
                self._cv.wait(min(remaining, 0.5))

    def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        sink = getattr(self.context, "event_sink", None)
        if sink is None:
            return
        try:
            sink(event_type, payload)
        except Exception:  # noqa: BLE001 - event delivery must never break data
            logger.exception("event emit failed", extra={"type": event_type})

    def _counts(self, store: SemanticStore | None) -> dict[str, int]:
        if store is None:
            return {"cases": 0, "dataFiles": 0, "groups": 0, "gitFiles": 0, "runs": 0}
        try:
            projections = store.projections()
        except Exception:  # noqa: BLE001 - status is diagnostic only
            return {"cases": 0, "dataFiles": 0, "groups": 0, "gitFiles": 0, "runs": 0}
        cases = projections.get("cases") or {}
        data = projections.get("data") or {}
        git = projections.get("git") or {}
        runs = projections.get("runs") or {}
        index = runs.get("index") or {}
        return {
            "cases": int((cases.get("meta") or {}).get("caseCount") or 0),
            "dataFiles": len(data.get("files") or {}),
            "groups": len(data.get("groups") or []),
            "gitFiles": len(git.get("files") or {}),
            "runs": len(index.get("runs") or []),
        }


def _now_iso() -> str:
    from datetime import datetime

    return datetime.now().astimezone().isoformat(timespec="seconds")


def _safe_last_run_path(layout: EngineLayout) -> Path | None:
    """Return the last-run cache path only when ``.tmp`` is a real directory.

    A repository can contain a ``.tmp`` junction/symlink; writing a fixed
    ``workspace-last-run.json`` through it would overwrite an arbitrary file.
    """
    tmp_dir = layout.engine_root / ".tmp"
    try:
        tmp_dir.mkdir(parents=True, exist_ok=True)
        is_junction = getattr(tmp_dir, "is_junction", None)
        if tmp_dir.is_symlink() or (is_junction is not None and is_junction()):
            return None
        if tmp_dir.resolve().parent != layout.engine_root.resolve():
            return None
    except OSError:
        return None
    return tmp_dir / "workspace-last-run.json"


def _dirty_of_plan(plan: Plan) -> Dirty:
    dirty = Dirty()
    for kind in plan.kinds:
        item = dirty.touch(kind)
        if plan.mode == "all":
            item.all = True
        else:
            item.paths.update(plan.files.get(kind, ()))
    return dirty


def _dirty_key(
    dirty: Dirty,
) -> tuple[bool, tuple[tuple[str, bool, tuple[str, ...], tuple[str, ...]], ...]]:
    return (
        dirty.truncated,
        tuple(
            (kind, item.all, tuple(sorted(item.paths)), tuple(sorted(item.uris)))
            for kind, item in sorted(dirty.kinds.items())
        ),
    )


__all__ = ["SPEC_ROOTS", "WorkspaceService"]
