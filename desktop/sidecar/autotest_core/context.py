"""Per-process sidecar context.

Everything a method needs hangs off this object: the current project/layout,
persisted state, the snapshot cache and the job manager. The server attaches
an event sink after construction so services can emit ``run.*`` notifications
without importing the server.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import APP_NAME, PROTOCOL_VERSION, __version__
from .errors import ENGINE_NOT_FOUND, RpcError
from .log import get_logger
from .services.engine import EngineLayout
from .services.jobs import JobManager
from .services.workspace import WorkspaceService
from .state import StateStore

EventSink = Callable[[str, dict[str, Any]], None]


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass
class Context:
    state: StateStore
    jobs: JobManager
    workspace: WorkspaceService
    layout: EngineLayout | None = None
    project: Any = None
    explicit_engine: Path | None = None
    event_sink: EventSink | None = None
    shutdown: threading.Event = field(default_factory=threading.Event)
    started_at: str = ""
    started_monotonic: float = 0.0
    snapshot_timeout: float = 30.0
    logger: Any = None

    def __post_init__(self) -> None:
        if not self.started_at:
            self.started_at = utc_now()
        if not self.started_monotonic:
            self.started_monotonic = time.monotonic()
        if self.logger is None:
            self.logger = get_logger("context")

    @classmethod
    def create(
        cls,
        *,
        state: StateStore | None = None,
        snapshot_timeout: float | None = None,
        catalog_timeout: float | None = None,
    ) -> Context:
        state = state or StateStore()
        target_timeout = snapshot_timeout if snapshot_timeout is not None else 30.0
        context = cls.__new__(cls)
        context.state = state
        context.snapshot_timeout = target_timeout
        context.workspace = WorkspaceService(context)
        context.jobs = JobManager(context)
        context.layout = None
        context.project = None
        context.explicit_engine = None
        context.event_sink = None
        context.shutdown = threading.Event()
        context.started_at = utc_now()
        context.started_monotonic = time.monotonic()
        context.logger = get_logger("context")
        return context

    # -- project / engine -------------------------------------------------
    def set_project(self, project: Any, layout: EngineLayout | None) -> None:
        self.workspace.close(emit=False)
        self.project = project
        self.layout = layout

    def require_layout(self) -> EngineLayout:
        if self.layout is None:
            raise RpcError(
                ENGINE_NOT_FOUND,
                "ENGINE_NOT_FOUND",
                {
                    "code": "E_NO_PROVIDER",
                    "projectRoot": str(self.project.root) if self.project is not None else None,
                    "message": "当前项目没有可用的 engine 目录",
                    "hint": "确认项目根下存在 engine/（含 pyproject.toml 与 tests/），或设置 AUTOTEST_ENGINE_ROOT",
                },
            )
        return self.layout

    def require_workspace(self) -> WorkspaceService:
        if self.layout is None:
            self.require_layout()
        return self.workspace

    @property
    def engine_root(self) -> Path | None:
        return self.layout.engine_root if self.layout is not None else None

    @property
    def python(self) -> str:
        return self.layout.python if self.layout is not None else sys.executable

    # -- info -------------------------------------------------------------
    def uptime_ms(self) -> int:
        return int((time.monotonic() - self.started_monotonic) * 1000)

    def project_summary(self) -> dict[str, Any] | None:
        if self.project is None:
            return None
        return {
            "id": getattr(self.project, "id", None),
            "name": getattr(self.project, "name", None),
            "root": str(getattr(self.project, "root", "")),
            "engineRoot": str(self.engine_root) if self.engine_root else None,
        }

    def ping(self) -> dict[str, Any]:
        return {
            "app": APP_NAME,
            "appVersion": __version__,
            "protocolVersion": PROTOCOL_VERSION,
            "pid": os.getpid(),
            "python": sys.version.split()[0],
            "pythonExecutable": sys.executable,
            "platform": sys.platform,
            "startedAt": self.started_at,
            "uptimeMs": self.uptime_ms(),
            "project": self.project_summary(),
            "engineRoot": str(self.engine_root) if self.engine_root is not None else None,
            "semanticWorker": bool(self.layout and self.layout.has_script("scripts/semantic_worker.py")),
            "workspace": self.workspace.status().get("workspace") if self.layout else None,
        }

    def environment(self) -> dict[str, Any]:
        """Redacted environment snapshot for ``diagnose``."""
        sensitive = ("password", "passwd", "secret", "token", "key", "credential")
        values: dict[str, str] = {}
        for key, value in os.environ.items():
            if not key.upper().startswith(("AUTOTEST_", "PYTHON", "GIT_")):
                continue
            values[key] = "***" if any(word in key.lower() for word in sensitive) else value
        return {
            "cwd": os.getcwd(),
            "stateFile": str(self.state.path),
            "pythonPath": os.environ.get("PYTHONPATH", ""),
            "variables": values,
        }

    def close(self) -> None:
        self.shutdown.set()
        try:
            self.jobs.stop_all()
        finally:
            self.workspace.close(emit=False)
