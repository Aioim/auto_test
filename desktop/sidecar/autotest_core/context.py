"""Per-process sidecar context.

Everything a method needs hangs off this object: the current project, the v2
workspace runtime, persisted state, the v2 engine registry/trust stores, the
draft store and the v2 run service. The server attaches an event sink after
construction so services can emit ``run.*`` notifications without importing
the server.
"""

from __future__ import annotations

import contextlib
import os
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import APP_NAME, PROTOCOL_VERSION, __version__
from .engines.registry import RegistryV2
from .engines.trust import EngineTrustV2
from .execution.service import RunServiceV2
from .log import get_logger
from .project import ProjectConfigStore
from .services.drafts import DraftStore
from .services.policy import BuildPolicy
from .state import StateStore

if TYPE_CHECKING:
    from .services.project import Project

EventSink = Callable[[str, dict[str, Any]], None]


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass
class Context:
    state: StateStore
    app_data: Path
    trust_v2: EngineTrustV2
    registry_v2: RegistryV2
    drafts: DraftStore
    runs_v2: RunServiceV2
    #: 项目配置（引擎 + 根）。项目里的 `.autotest/autotest.project.yaml`
    #: 是它的生成物，见 ``autotest_core.project.config``。
    project_configs: ProjectConfigStore
    project: Project | None = None
    project_v2: Any = None
    workspace_v2: Any = None
    analyzer_v2: Any = None
    watcher_v2: Any = None
    event_sink: EventSink | None = None
    shutdown: threading.Event = field(default_factory=threading.Event)
    started_at: str = ""
    started_monotonic: float = 0.0
    build_policy: BuildPolicy = field(default_factory=BuildPolicy)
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
        build_policy: BuildPolicy | None = None,
        snapshot_timeout: float | None = None,
        app_data: Path | None = None,
    ) -> Context:
        state = state or StateStore()
        if build_policy is None:
            build_policy = BuildPolicy.from_env(all_timeout=snapshot_timeout)
        data_dir = app_data or default_app_data(state)
        context = cls.__new__(cls)
        context.state = state
        context.build_policy = build_policy
        context.app_data = data_dir
        context.drafts = DraftStore(data_dir)
        context.trust_v2 = EngineTrustV2(data_dir)
        context.registry_v2 = RegistryV2(data_dir)
        context.project_configs = ProjectConfigStore(data_dir)
        context.runs_v2 = RunServiceV2(context)
        context.project = None
        context.project_v2 = None
        context.workspace_v2 = None
        context.analyzer_v2 = None
        context.watcher_v2 = None
        context.event_sink = None
        context.shutdown = threading.Event()
        context.started_at = utc_now()
        context.started_monotonic = time.monotonic()
        context.logger = get_logger("context")
        return context

    # -- project / workspace ----------------------------------------------
    def set_project(self, project: Project | None) -> None:
        self.close_workspace_v2()
        self.project = project

    def set_workspace_v2(
        self,
        project_v2: Any,
        workspace_v2: Any,
        analyzer_v2: Any = None,
        watcher_v2: Any = None,
    ) -> None:
        """Install the v2 project runtime."""
        self.project_v2 = project_v2
        self.workspace_v2 = workspace_v2
        self.analyzer_v2 = analyzer_v2
        self.watcher_v2 = watcher_v2

    def close_workspace_v2(self) -> None:
        analyzer = self.analyzer_v2
        watcher = self.watcher_v2
        self.analyzer_v2 = None
        self.watcher_v2 = None
        if watcher is not None:
            # Shutdown is best effort: the workspace must close either way.
            with contextlib.suppress(Exception):
                watcher.stop()
        if analyzer is not None:
            with contextlib.suppress(Exception):
                analyzer.close()
        if self.workspace_v2 is not None:
            self.workspace_v2.close()
            self.workspace_v2 = None
        self.project_v2 = None

    # -- info -------------------------------------------------------------
    def uptime_ms(self) -> int:
        return int((time.monotonic() - self.started_monotonic) * 1000)

    def project_summary(self) -> dict[str, Any] | None:
        if self.project is None:
            return None
        workspace = self.workspace_v2
        manifest = workspace.manifest if workspace is not None else None
        return {
            "id": getattr(self.project, "id", None),
            "name": getattr(self.project, "name", None),
            "root": str(getattr(self.project, "root", "")),
            "engineId": manifest.id if manifest is not None else None,
            "engineRoot": str(manifest.root) if manifest is not None else None,
        }

    def engine_summary(self) -> dict[str, Any] | None:
        workspace = self.workspace_v2
        if workspace is None or workspace.manifest is None:
            return None
        manifest = workspace.manifest
        trust = workspace.trust_state or {}
        trusted = bool(trust.get("ok"))
        return {
            "id": manifest.id,
            "name": manifest.name,
            "version": manifest.version,
            "kind": manifest.kind,
            "source": "project" if manifest.kind == "project" else "registry",
            "root": str(manifest.root),
            "trusted": trusted,
            "profile": manifest.profile(trusted=trusted),
            "runnable": trusted and bool(workspace.available.get("run")),
            "editable": bool(workspace.available.get("edit")),
            "capabilities": sorted(manifest.capabilities),
        }

    def ping(self) -> dict[str, Any]:
        workspace = self.workspace_v2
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
            "appData": str(self.app_data),
            "project": self.project_summary(),
            "engine": self.engine_summary(),
            "workspace": workspace.status() if workspace is not None else None,
            "buildPolicy": self.build_policy.describe(),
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
            "appData": str(self.app_data),
            "pythonPath": os.environ.get("PYTHONPATH", ""),
            "variables": values,
        }

    def close(self) -> None:
        self.shutdown.set()
        self.close_workspace_v2()


def default_app_data(state: StateStore) -> Path:
    """Directory for registry/trust/ledger/drafts/logs.

    Reuses the state file's directory so a test or a packaged app has exactly
    one user directory; ``AUTOTEST_APP_DATA`` wins for explicit overrides.
    """
    raw = os.environ.get("AUTOTEST_APP_DATA")
    if raw:
        return Path(raw).expanduser()
    return state.path.parent
