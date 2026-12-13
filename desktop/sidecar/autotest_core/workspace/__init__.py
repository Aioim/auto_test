"""Workspace v2: unit index, slim projections and invalidation planning."""

from __future__ import annotations

from .index import ALL_KINDS, UnitRecord, WorkspaceIndex
from .plan import Change, Task, glob_match, plan_changes, watch_extensions
from .service import WorkspaceError, WorkspaceServiceV2
from .watcher import WorkspaceWatcher

__all__ = [
    "ALL_KINDS",
    "Change",
    "Task",
    "UnitRecord",
    "WorkspaceError",
    "WorkspaceIndex",
    "WorkspaceServiceV2",
    "WorkspaceWatcher",
    "glob_match",
    "plan_changes",
    "watch_extensions",
]
