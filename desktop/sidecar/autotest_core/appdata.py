"""Application data format and reset (design doc 7.4).

``appData`` holds the registry, trust records, ledger, drafts and logs. v2
never migrates v1 data: when ``format.json`` is missing or declares another
schema, the whole directory is moved aside (``<name>.bak-<timestamp>``) and a
fresh one is created. Archiving never blocks startup, and it never deletes the
old directory — a user can inspect or restore it manually.
"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .services.atomic import atomic_write_text

__all__ = [
    "APP_DATA_SCHEMA",
    "FORMAT_FILE",
    "app_data_status",
    "archive_app_data",
    "ensure_app_data",
]

FORMAT_FILE = "format.json"
APP_DATA_SCHEMA = 2


def app_data_status(path: str | Path) -> dict[str, Any]:
    """Describe ``path`` without changing it (used by ``ping``/``doctor``)."""
    root = Path(path)
    format_path = root / FORMAT_FILE
    data: Any = None
    error: str | None = None
    if format_path.is_file():
        try:
            data = json.loads(format_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            error = str(exc)
    schema = data.get("schema") if isinstance(data, dict) else None
    return {
        "path": str(root),
        "exists": root.is_dir(),
        "format": data,
        "schema": schema,
        "current": schema == APP_DATA_SCHEMA,
        "legacy": root.is_dir() and schema != APP_DATA_SCHEMA,
        "error": error,
    }


def ensure_app_data(path: str | Path) -> Path:
    """Return a v2 app-data directory, archiving incompatible contents."""
    root = Path(path)
    if root.is_dir():
        if _schema_of(root) == APP_DATA_SCHEMA:
            return root
        if not _is_empty(root):
            archive_app_data(root)
    root.mkdir(parents=True, exist_ok=True)
    _write_format(root)
    return root


def archive_app_data(path: str | Path, *, now: datetime | None = None) -> Path:
    """Move ``path`` to ``<name>.bak-<timestamp>``; returns the backup path."""
    root = Path(path)
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%d-%H%M%S")
    backup = root.with_name(f"{root.name}.bak-{stamp}")
    counter = 1
    while backup.exists():
        counter += 1
        backup = root.with_name(f"{root.name}.bak-{stamp}-{counter}")
    try:
        root.rename(backup)
    except OSError:
        # A file lock (Windows) can make a rename fail; copying keeps startup
        # alive, and the original is left for the user to inspect.
        shutil.copytree(root, backup)
    root.mkdir(parents=True, exist_ok=True)
    _write_format(root)
    return backup


def _schema_of(root: Path) -> int | None:
    format_path = root / FORMAT_FILE
    if not format_path.is_file():
        return None
    try:
        data = json.loads(format_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    schema = data.get("schema") if isinstance(data, dict) else None
    return schema if isinstance(schema, int) and not isinstance(schema, bool) else None


def _is_empty(root: Path) -> bool:
    try:
        return next(root.iterdir(), None) is None
    except OSError:
        return False


def _write_format(root: Path) -> None:
    atomic_write_text(
        root / FORMAT_FILE,
        json.dumps({"schema": APP_DATA_SCHEMA}, ensure_ascii=False) + "\n",
    )
