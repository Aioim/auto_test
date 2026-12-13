"""Unsaved-editor drafts (doc §4.7 / O7).

The editor posts the buffer every ~2s; if the app dies, the draft is what the
user gets back. Drafts live in app data (never in the project), one file per
(project, path), and are deleted on save/discard.
"""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .atomic import atomic_write_text

__all__ = ["DRAFT_DIR", "DraftStore"]

DRAFT_DIR = "drafts"
MAX_TEXT_BYTES = 2 * 1024 * 1024
MAX_DRAFTS = 50


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


class DraftStore:
    def __init__(self, app_data: Path, *, max_drafts: int = MAX_DRAFTS) -> None:
        self.root = app_data / DRAFT_DIR
        self.max_drafts = max(1, max_drafts)
        self._lock = threading.Lock()

    def _dir(self, project_id: str) -> Path:
        safe = "".join(ch for ch in project_id if ch.isalnum() or ch in "._-") or "project"
        return self.root / safe

    def _path(self, project_id: str, path: str) -> Path:
        return self._dir(project_id) / f"{hashlib.sha1(path.encode()).hexdigest()[:16]}.json"

    def save(self, project_id: str, path: str, text: str, version: str | None = None) -> dict[str, Any]:
        raw = text.encode("utf-8")
        if len(raw) > MAX_TEXT_BYTES:
            raise ValueError(f"草稿超过 {MAX_TEXT_BYTES} 字节")
        record = {
            "projectId": project_id,
            "path": path.replace("\\", "/"),
            "text": text,
            "version": version,
            "size": len(raw),
            "updatedAt": _now(),
        }
        target = self._path(project_id, str(record["path"]))
        with self._lock:
            atomic_write_text(target, json.dumps(record, ensure_ascii=False))
            self._prune(project_id)
        return {key: value for key, value in record.items() if key != "text"}

    def get(self, project_id: str, path: str) -> dict[str, Any] | None:
        with self._lock:
            return _read(self._path(project_id, path.replace("\\", "/")))

    def list(self, project_id: str) -> list[dict[str, Any]]:
        directory = self._dir(project_id)
        if not directory.is_dir():
            return []
        items: list[dict[str, Any]] = []
        for path in directory.glob("*.json"):
            record = _read(path)
            if record is not None:
                items.append({key: value for key, value in record.items() if key != "text"})
        items.sort(key=lambda item: str(item.get("updatedAt") or ""), reverse=True)
        return items

    def clear(self, project_id: str, path: str) -> bool:
        target = self._path(project_id, path.replace("\\", "/"))
        with self._lock:
            existed = target.is_file()
            if existed:
                target.unlink(missing_ok=True)
        return existed

    def _prune(self, project_id: str) -> None:
        directory = self._dir(project_id)
        files = sorted(directory.glob("*.json"), key=lambda path: path.stat().st_mtime, reverse=True)
        for stale in files[self.max_drafts :]:
            stale.unlink(missing_ok=True)


def _read(path: Path) -> dict[str, Any] | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return raw if isinstance(raw, dict) else None
