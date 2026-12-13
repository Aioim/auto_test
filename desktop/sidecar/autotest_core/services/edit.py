"""Edit backups and one-step undo (doc §4.7).

Every write snapshots the previous content into ``<project>/.autotest/edits``
(kept out of Git). ``edit.undo`` restores the newest snapshot of one file, which
is what "撤销一次保存" means when the editor has no document history yet.

The snapshot index lives inside the project, so it is **untrusted input**: a
poisoned ``index.json`` must not be able to point the restore at an arbitrary
file. Session names and backup names are matched against fixed patterns and
both resolved paths are re-checked for containment.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import textio
from .atomic import atomic_write_bytes, atomic_write_text

__all__ = ["EditBackups"]

EDITS_DIR = ".autotest/edits"
DEFAULT_KEEP = 20
DEFAULT_KEEP_SESSIONS = 20

_SESSION_RE = re.compile(r"^\d{8}-\d{6}-\d{6}$")
_BACKUP_RE = re.compile(r"^[0-9a-f]{16}\.\d{8}-\d{6}-\d{6}\.bak$")


def _now() -> str:
    return datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")


def _text_version(raw: bytes) -> str:
    """与 ``read_text`` 同一口径：对还原内容的 LF 视图取 hash。"""
    return textio.text_version(textio.decode(raw).text)


class EditBackups:
    def __init__(self, project_root: Path, *, keep: int = DEFAULT_KEEP) -> None:
        self.root = project_root
        self.base = project_root / EDITS_DIR
        self.keep = max(1, keep)
        self.session = _now()
        self._lock = threading.Lock()

    # -- snapshots --------------------------------------------------------
    def snapshot(self, relative: str, path: Path) -> dict[str, Any] | None:
        """Copy ``path`` aside; returns the entry, or ``None`` when nothing exists."""
        if not path.is_file():
            return None
        try:
            raw = path.read_bytes()
        except OSError:
            return None
        stamp = _now()
        digest = hashlib.sha1(relative.encode()).hexdigest()[:16]
        with self._lock:
            session_dir = self.base / self.session
            session_dir.mkdir(parents=True, exist_ok=True)
            backup = session_dir / f"{digest}.{stamp}.bak"
            try:
                atomic_write_bytes(backup, raw)
            except OSError:
                return None
            entry = {
                "path": relative,
                "backup": backup.relative_to(self.base).as_posix(),
                "ts": stamp,
                "size": len(raw),
            }
            _append_index(self.base, self.session, entry)
            _prune(self.base, self.session, self.keep)
            _prune_sessions(self.base, DEFAULT_KEEP_SESSIONS)
        return entry

    # -- undo -------------------------------------------------------------
    def undo(self, relative: str) -> dict[str, Any]:
        target = _safe_target(self.root, relative)
        if target is None:
            raise FileNotFoundError(relative)
        with self._lock:
            for session, entries in _sessions(self.base):
                for entry in reversed(entries):
                    if entry.get("path") != relative:
                        continue
                    backup = _safe_backup(self.base, entry.get("backup"))
                    if backup is None or not backup.is_file():
                        continue
                    try:
                        raw = backup.read_bytes()
                    except OSError:
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    atomic_write_bytes(target, raw)
                    _remove_entry(self.base, session, entry)
                    return {
                        "path": relative,
                        "restoredAt": entry.get("ts"),
                        "size": len(raw),
                        "version": _text_version(raw),
                    }
        raise FileNotFoundError(relative)

    # -- listing ----------------------------------------------------------
    def list(self, relative: str | None = None) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for session, entries in _sessions(self.base):
            for entry in entries:
                if relative is None or entry.get("path") == relative:
                    items.append({**entry, "session": session})
        return items[::-1]


def _safe_target(root: Path, relative: str) -> Path | None:
    value = str(relative or "").replace("\\", "/").strip()
    if (
        not value
        or value.startswith("/")
        or (len(value) >= 2 and value[1] == ":")
        or "\x00" in value
        or any(part == ".." for part in value.split("/"))
    ):
        return None
    try:
        base = root.resolve()
        target = (base / value).resolve()
        target.relative_to(base)
    except (OSError, ValueError):
        return None
    return target


def _safe_backup(base: Path, raw: Any) -> Path | None:
    value = str(raw or "").replace("\\", "/").strip()
    if not value or value.startswith("/") or ".." in value.split("/"):
        return None
    if not _BACKUP_RE.match(value.rsplit("/", 1)[-1]):
        return None
    try:
        root = base.resolve()
        candidate = (root / value).resolve()
        candidate.relative_to(root)
    except (OSError, ValueError):
        return None
    return candidate


def _append_index(base: Path, session: str, entry: dict[str, Any]) -> None:
    path = base / session / "index.json"
    entries = _read_index(path)
    entries.append(entry)
    _write_index(path, entries)


def _remove_entry(base: Path, session: str, entry: dict[str, Any]) -> None:
    backup = _safe_backup(base, entry.get("backup"))
    if backup is not None:
        with contextlib.suppress(OSError):
            backup.unlink(missing_ok=True)
    path = base / session / "index.json"
    entries = [item for item in _read_index(path) if item.get("backup") != entry.get("backup")]
    _write_index(path, entries)


def _read_index(path: Path) -> list[dict[str, Any]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []


def _write_index(path: Path, entries: list[dict[str, Any]]) -> None:
    with contextlib.suppress(OSError):
        atomic_write_text(path, json.dumps(entries, ensure_ascii=False))


def _sessions(base: Path) -> list[tuple[str, list[dict[str, Any]]]]:
    if not base.is_dir():
        return []
    found: list[tuple[str, list[dict[str, Any]]]] = []
    for directory in sorted(base.iterdir(), reverse=True):
        if not directory.is_dir() or not _SESSION_RE.match(directory.name):
            continue
        entries = _read_index(directory / "index.json")
        if entries:
            found.append((directory.name, entries))
    return found


def _prune(base: Path, session: str, keep: int) -> None:
    path = base / session / "index.json"
    entries = _read_index(path)
    if len(entries) <= keep:
        return
    dropped = entries[: len(entries) - keep]
    for entry in dropped:
        backup = _safe_backup(base, entry.get("backup"))
        if backup is not None:
            with contextlib.suppress(OSError):
                backup.unlink(missing_ok=True)
    _write_index(path, entries[len(dropped) :])


def _prune_sessions(base: Path, keep: int, *, max_age_seconds: float = 7 * 24 * 3600) -> None:
    """Drop old session directories; ``_prune`` alone never cleans them."""
    if not base.is_dir():
        return
    sessions = sorted(
        (directory for directory in base.iterdir() if directory.is_dir() and _SESSION_RE.match(directory.name)),
        reverse=True,
    )
    now = datetime.now(UTC).timestamp()
    for index, directory in enumerate(sessions):
        if index == 0:
            continue
        if index >= keep:
            _remove_tree(directory)
            continue
        try:
            age = now - directory.stat().st_mtime
        except OSError:
            continue
        if age > max_age_seconds:
            _remove_tree(directory)


def _remove_tree(directory: Path) -> None:
    """Remove files then the directory; a failure leaves the snapshot alone."""
    with contextlib.suppress(OSError):
        for child in directory.iterdir():
            with contextlib.suppress(OSError):
                if child.is_file():
                    child.unlink()
                else:
                    _remove_tree(child)
        directory.rmdir()
