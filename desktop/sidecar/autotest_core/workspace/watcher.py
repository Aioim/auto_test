"""Workspace watcher: poll → invalidate plan → incremental analyze.

The watcher owns no semantics: it diffs files and hands the batch to
:func:`autotest_core.workspace.plan.plan_changes`. The plan decides whether a
change is a full rebuild, a file-level rebuild, or irrelevant. While a run is
active, changes inside the results directory are ignored so the run's own
output cannot trigger a loop.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..engines.manifest import EngineManifest
from ..services.watch import (
    DEFAULT_DEBOUNCE_MS,
    DEFAULT_INTERVAL_MS,
    PollingWatcher,
    WatchSpec,
)
from .plan import Change, plan_changes, watch_extensions

__all__ = ["WorkspaceWatcher"]


class WorkspaceWatcher:
    def __init__(
        self,
        workspace: Any,
        lifecycle: Any,
        project_root: str | Path,
        manifest: EngineManifest | None,
        roots: Any,
        *,
        interval_ms: int = DEFAULT_INTERVAL_MS,
        debounce_ms: int = DEFAULT_DEBOUNCE_MS,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self.workspace = workspace
        self.lifecycle = lifecycle
        self.root = Path(project_root).resolve()
        self.manifest = manifest
        self.roots = tuple(roots)
        self.on_event = on_event
        self._running = False
        specs = (
            _root_specs(
                manifest,
                self.root,
                self.roots,
                _ignored_directories(manifest.watch.ignore),
            )
            if manifest is not None
            else []
        )
        self._watcher = PollingWatcher(
            specs,
            interval_ms=interval_ms,
            debounce_ms=debounce_ms,
            on_batch=self._on_batch,
        )

    # -- lifecycle --------------------------------------------------------
    def start(self) -> None:
        if self.manifest is None:
            return
        if not self._watcher.specs:
            return
        # ``workspace.get`` calls this on every read. ``prime`` resets the
        # baseline *and* drops a queued batch, so it may only run when polling
        # actually starts -- otherwise an edit waiting for its debounce window
        # is silently discarded and never analyzed.
        if self._watcher.watching:
            return
        self._watcher.prime()
        self._watcher.start()

    def stop(self) -> None:
        self._watcher.stop()

    def update_manifest(self, manifest: EngineManifest | None) -> None:
        """Rebuild watch specs after ``engine.reload`` and resume if watching."""
        was_watching = self._watcher.watching
        self._watcher.stop()
        self.manifest = manifest
        specs = (
            _root_specs(
                manifest,
                self.root,
                self.roots,
                _ignored_directories(manifest.watch.ignore),
            )
            if manifest is not None
            else []
        )
        self._watcher = PollingWatcher(
            specs,
            interval_ms=int(self._watcher.interval * 1000),
            debounce_ms=int(self._watcher.debounce * 1000),
            on_batch=self._on_batch,
        )
        if was_watching:
            self.start()

    def set_running(self, running: bool) -> None:
        self._running = bool(running)

    def status(self) -> dict[str, Any]:
        return {**self._watcher.status(), "running": self._running}

    # -- batch ------------------------------------------------------------
    def _on_batch(self, changes: list[Any], truncated: bool) -> None:
        manifest = self.manifest
        if manifest is None:
            return
        state = self.workspace.trust_state or {}
        if not state.get("ok"):
            return
        deleted = [change.path for change in changes if change.kind == "deleted"]
        for kind in ("cases", "data"):
            if deleted and self.workspace.available.get(kind):
                self.workspace.invalidate(kind, uris=deleted)
        tasks = plan_changes(
            (Change(change.path, change.kind) for change in changes),
            manifest,
            self.roots,
            project_root=self.root,
            results_dir=(
                manifest.execution.results.dir
                if manifest.execution.results is not None
                else None
            ),
            running=self._running,
            invalidate_all=truncated,
        )
        if not tasks:
            return
        self._emit_build("running")
        try:
            if any(task.mode == "all" for task in tasks):
                self.lifecycle.reload_all()
            else:
                files = sorted({path for task in tasks for path in task.files})
                self.lifecycle.analyze_files(files)
        except Exception as error:  # noqa: BLE001 - a failed rebuild must not kill the watcher
            self._emit_build("error", str(error))
            return
        self._emit_build("ok")

    def _emit_build(self, state: str, message: str | None = None) -> None:
        now = _now()
        self._emit(
            "workspace.build",
            {
                "domain": "all",
                "kinds": ["cases", "data"],
                "state": state,
                "attempt": 1,
                "reason": "",
                "queuedAt": None,
                "startedAt": now if state == "running" else None,
                "finishedAt": None if state == "running" else now,
                "elapsedMs": 0,
                "error": (
                    {
                        "code": "E_ENGINE_CRASH",
                        "stage": "analyze",
                        "message": message or "分析失败",
                    }
                    if message
                    else None
                ),
            },
        )

    def _emit(self, event: str, payload: dict[str, Any]) -> None:
        if self.on_event is None:
            return
        # Events are advisory: a failing sink must not break the watcher.
        with contextlib.suppress(Exception):
            self.on_event(event, payload)


def _ignored_directories(patterns: tuple[str, ...]) -> set[str]:
    names: set[str] = set()
    for pattern in patterns:
        cleaned = pattern.strip("/")
        parts = cleaned.split("/")
        for part in parts:
            if part and not any(char in part for char in "*?["):
                names.add(part)
    return names


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _root_specs(
    manifest: EngineManifest,
    root: Path,
    roots: Any,
    ignored_dirs: set[str],
) -> list[WatchSpec]:
    extensions = watch_extensions(manifest)
    exclude = frozenset(
        {
            "__pycache__",
            ".pytest_cache",
            ".mypy_cache",
            ".ruff_cache",
            ".venv",
            ".git",
            "node_modules",
            ".browser_cache",
            ".tmp",
            # 项目配置的生成物与编辑备份：不是测试数据，也不该触发重建。
            ".autotest",
        }
        | ignored_dirs
    )
    specs = []
    for item in roots:
        path = str(getattr(item, "path", "."))
        specs.append(
            WatchSpec(
                name=str(getattr(item, "id", "root")),
                root=root,
                extensions=extensions,
                subdirs=() if path in ("", ".") else (path,),
                exclude_dirs=exclude,
            )
        )
    inputs = manifest.analysis.global_inputs if manifest.analysis is not None else ()
    exact = [item for item in inputs if not any(char in item for char in "*?[")]
    names = [
        item.rsplit("/", 1)[-1]
        for item in inputs
        if any(char in item for char in "*?[") and item.rsplit("/", 1)[-1]
    ]
    if exact or names:
        specs.append(
            WatchSpec(
                name="global",
                root=root,
                exact_files=tuple(exact),
                include_names=tuple(dict.fromkeys(names)),
                exclude_dirs=exclude,
            )
        )
    return specs
