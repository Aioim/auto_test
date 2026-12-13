"""Project configuration store (``<appData>/projects.json``).

A *project configuration* is "which engine + which roots". It is what the
desktop's 「项目配置」page edits. The descriptor inside the project
(``.autotest/autotest.project.yaml``) is a **generated artifact** of it.

Why the split:

* the configuration is machine-local (which engine is installed here, and where
  this checkout keeps its tests/data), so it lives next to the registry;
* the descriptor is project-local and self-describing, so other tools and
  scripts can read where the roots are without asking the app;
* roots are explicit user input -- never inferred from the engine's own
  directory layout, which says nothing about the project's layout.

The store is a single JSON object keyed by the normalized absolute project root,
so opening the same project from two paths (``E:/x`` vs ``e:\\x\\``) hits one
entry. Writes are atomic; a corrupt file is reported (``warning``) and ignored
instead of failing the open.
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from ..log import get_logger
from ..services.atomic import atomic_write_text
from ..state import utc_now
from .file import (
    ProjectFileV2,
    ProjectFileV2Error,
    ProjectRootV2,
    normalize_engine_id,
    normalize_roots,
)

__all__ = ["STORE_FILE", "ProjectConfig", "ProjectConfigStore"]

logger = get_logger("project-config")

STORE_FILE = "projects.json"
SCHEMA_VERSION = 1

#: ``set(python=...)`` sentinel: omitted means "keep the saved choice".
_UNSET = object()


def _key(root: str | Path) -> str:
    return os.path.normcase(str(Path(root).resolve()))


def _drop_stale_python(config: ProjectConfig) -> tuple[ProjectConfig, str | None]:
    """Forget a saved interpreter that cannot possibly be a path.

    An older build stringified a sentinel into ``<object object at 0x...>`` and
    persisted it. That value makes every preflight fail even though a usable
    interpreter exists, so it is dropped during load (automatic resolution
    takes over) and reported as a warning instead of silently disappearing.

    A *real-looking but currently missing* absolute path is kept: it may be a
    temporarily unmounted drive, and the explicit「修复运行环境」action is the
    place that decides to move on to another interpreter.
    """
    if not config.python:
        return config, None
    text = config.python.strip()
    looks_like_repr = text.startswith("<") and text.endswith(">") and " at 0x" in text
    if Path(text).is_absolute() and not looks_like_repr:
        return config, None
    return replace(config, python=None), config.python


@dataclass(frozen=True)
class ProjectConfig:
    root: Path
    engine_id: str | None
    roots: tuple[ProjectRootV2, ...]
    updated_at: str
    #: Absolute interpreter path, or ``None`` for automatic resolution.
    python: str | None = None

    def describe(self) -> dict[str, Any]:
        return {
            "root": str(self.root),
            "engineId": self.engine_id,
            "python": self.python,
            "roots": [root.describe() for root in self.roots],
            "updatedAt": self.updated_at,
        }


class ProjectConfigStore:
    def __init__(self, app_data: Path) -> None:
        self.app_data = Path(app_data)
        self._lock = threading.Lock()
        #: Non-fatal read problem, surfaced through ``project.info``.
        self.warning: str | None = None
        self._entries: dict[str, ProjectConfig] = {}
        self._load()

    @property
    def path(self) -> Path:
        return self.app_data / STORE_FILE

    # -- persistence ------------------------------------------------------
    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            self.warning = f"读取项目配置失败：{exc}"
            logger.warning("project config load failed", extra={"path": str(self.path)})
            return
        if not isinstance(raw, dict):
            self.warning = "项目配置不是对象，已忽略"
            return
        projects = raw.get("projects")
        if not isinstance(projects, dict):
            self.warning = "项目配置缺少 projects，已忽略"
            return
        for key, item in projects.items():
            config = _parse_entry(item)
            if config is None:
                self.warning = f"项目配置中有一条记录无效，已忽略：{key}"
                continue
            config, stale_python = _drop_stale_python(config)
            if stale_python is not None:
                message = (
                    f"项目 {config.root} 保存的解释器已失效，已恢复自动选择："
                    f"{stale_python}"
                )
                self.warning = (
                    message if self.warning is None else f"{self.warning}；{message}"
                )
                logger.warning(
                    "stale project interpreter dropped",
                    extra={"root": str(config.root), "python": stale_python},
                )
            self._entries[key] = config

    def _save(self) -> None:
        with self._lock:
            payload = {
                "schemaVersion": SCHEMA_VERSION,
                "projects": {
                    key: {
                        "root": str(config.root),
                        "engineId": config.engine_id,
                        "python": config.python,
                        "roots": [root.describe() for root in config.roots],
                        "updatedAt": config.updated_at,
                    }
                    for key, config in self._entries.items()
                },
            }
        text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        # A failed save is reported, not raised: the in-memory config still
        # allows the descriptor to be regenerated for this session.
        try:
            atomic_write_text(self.path, text)
        except OSError as exc:
            self.warning = f"写入项目配置失败：{exc}"
            logger.warning("project config save failed", extra={"path": str(self.path)})

    # -- operations -------------------------------------------------------
    def get(self, root: str | Path) -> ProjectConfig | None:
        with self._lock:
            return self._entries.get(_key(root))

    def set(
        self,
        root: str | Path,
        *,
        engine_id: str | None,
        roots: tuple[ProjectRootV2, ...] | list[ProjectRootV2],
        python: Any = _UNSET,
        now: str | None = None,
    ) -> ProjectConfig:
        resolved = Path(root).resolve()
        previous = self._entries.get(_key(resolved))
        if python is _UNSET:
            python_value = previous.python if previous is not None else None
        elif python is None:
            python_value = None
        elif isinstance(python, str):
            python_value = python.strip() or None
        else:
            # A sentinel from another module, a Path, or any other object used to
            # be stringified into "<object object at 0x...>" and then failed
            # every later preflight. Refuse the value instead of persisting it.
            raise TypeError("python 必须是绝对路径字符串或 None")
        config = ProjectConfig(
            root=resolved,
            engine_id=engine_id or None,
            roots=tuple(roots),
            python=python_value,
            updated_at=now or utc_now(),
        )
        with self._lock:
            self._entries[_key(resolved)] = config
        self._save()
        return config

    def adopt(self, root: str | Path, project_file: ProjectFileV2) -> ProjectConfig:
        """Take an existing descriptor as the configuration (first open).

        Used when a project already has ``.autotest/autotest.project.yaml`` but
        this machine has no configuration for it (a fresh clone of a project
        that ships one, or a store that was reset). Afterwards the store is the
        source and the file is kept in sync with it.
        """
        return self.set(
            root,
            engine_id=project_file.engine_id,
            roots=project_file.roots,
        )

    def remove(self, root: str | Path) -> bool:
        with self._lock:
            removed = self._entries.pop(_key(root), None)
        if removed is None:
            return False
        self._save()
        return True

    def list(self) -> list[ProjectConfig]:
        with self._lock:
            return sorted(self._entries.values(), key=lambda item: str(item.root))

    def describe(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "count": len(self._entries),
            **({"warning": self.warning} if self.warning else {}),
        }


def _parse_entry(raw: Any) -> ProjectConfig | None:
    if not isinstance(raw, dict):
        return None
    root = raw.get("root")
    if not isinstance(root, str) or not root.strip():
        return None
    try:
        engine_id = normalize_engine_id(raw.get("engineId"))
        roots = normalize_roots(raw.get("roots"), field="roots")
    except ProjectFileV2Error:
        return None
    updated_at = raw.get("updatedAt")
    python = raw.get("python")
    return ProjectConfig(
        root=Path(root),
        engine_id=engine_id,
        roots=roots,
        python=python if isinstance(python, str) and python.strip() else None,
        updated_at=updated_at if isinstance(updated_at, str) else "",
    )
