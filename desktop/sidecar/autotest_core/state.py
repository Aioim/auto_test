"""Small persisted state: recent projects and the last opened project.

The sidecar is a short-lived child process today, but a desktop restart should
not erase which project the user had open. State is deliberately tiny and
non-secret: paths and timestamps only. It is written atomically so a crash
mid-write cannot leave invalid JSON behind.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .log import get_logger

logger = get_logger("state")
SCHEMA_VERSION = 1
MAX_RECENT = 10


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def default_state_path() -> Path:
    """Resolve the state file location (``AUTOTEST_SIDECAR_STATE`` wins)."""
    if raw := os.environ.get("AUTOTEST_SIDECAR_STATE"):
        return Path(raw).expanduser()
    if raw := os.environ.get("AUTOTEST_STATE_DIR"):
        return Path(raw).expanduser() / "state.json"
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming")
        return base / "autotest-core" / "state.json"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/autotest-core/state.json"
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "autotest-core" / "state.json"


class StateStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_state_path()
        self._lock = threading.Lock()
        self._data: dict[str, Any] = {
            "schemaVersion": SCHEMA_VERSION,
            "current": None,
            "recent": [],
        }
        self.warning: str | None = None
        self.load()

    # -- persistence ------------------------------------------------------
    def load(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            self.warning = f"读取 sidecar 状态失败：{exc}"
            logger.warning("state load failed", extra={"path": str(self.path), "detail": str(exc)})
            return
        if not isinstance(raw, dict):
            self.warning = "sidecar 状态不是对象，已忽略"
            return
        current = raw.get("current")
        recent = raw.get("recent")
        with self._lock:
            self._data["current"] = current if isinstance(current, str) else None
            if isinstance(recent, list):
                self._data["recent"] = [
                    item for item in recent if isinstance(item, dict) and isinstance(item.get("path"), str)
                ][:MAX_RECENT]

    def save(self) -> None:
        with self._lock:
            payload = json.dumps(self._data, ensure_ascii=False, indent=2)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_name(f".{self.path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
            temp.write_text(payload, encoding="utf-8")
            os.replace(temp, self.path)
        except OSError as exc:
            # State persistence is a convenience, never a reason to fail a call.
            self.warning = f"写入 sidecar 状态失败：{exc}"
            logger.warning("state save failed", extra={"path": str(self.path), "detail": str(exc)})

    # -- operations -------------------------------------------------------
    def remember_project(self, path: Path, name: str) -> dict[str, Any]:
        normalized = str(path.resolve())
        entry = {"path": normalized, "name": name, "openedAt": utc_now()}
        key = os.path.normcase(normalized)
        with self._lock:
            recent = [item for item in self._data["recent"] if os.path.normcase(item["path"]) != key]
            recent.insert(0, entry)
            self._data["recent"] = recent[:MAX_RECENT]
            self._data["current"] = normalized
        self.save()
        return entry

    def clear_current(self) -> None:
        with self._lock:
            self._data["current"] = None
        self.save()

    def current_path(self) -> str | None:
        with self._lock:
            value = self._data.get("current")
        return value if isinstance(value, str) else None

    def recent(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._data.get("recent", [])]

    def describe(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "current": self.current_path(),
            "recent": self.recent(),
            **({"warning": self.warning} if self.warning else {}),
        }
