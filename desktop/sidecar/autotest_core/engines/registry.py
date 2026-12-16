"""Engine registry v2: installed packages outside the project.

The registry stores only identity and location; the manifest is re-read on
every access so an edited package is noticed. Trust is a separate store, and a
disabled entry is treated as "no engine" by the project opener.
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..services.atomic import atomic_write_text
from .manifest import MANIFEST_FILE, ManifestError, load_manifest

__all__ = ["EngineEntry", "RegistryV2", "builtin_root"]

STORE_FILE = "engines-v2.json"
SCHEMA_VERSION = 2
BUILTIN_ENV = "AUTOTEST_BUILTIN_ENGINE"


def builtin_root() -> Path | None:
    """Locate the bundled engine package.

    Only app-provided locations count: the environment variable the Tauri host
    sets, then the tracked ``engines/builtin-pytest/`` package walking up from
    this file (development checkout). ``Path.cwd()`` is deliberately absent --
    the sidecar may run inside a project, and a project-supplied ``engine/``
    must never be mistaken for the bundled engine.
    """
    raw = os.environ.get(BUILTIN_ENV)
    if raw:
        candidate = Path(raw).expanduser()
        if (candidate / MANIFEST_FILE).is_file():
            return candidate.resolve()
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "engines" / "builtin-pytest"
        if (candidate / MANIFEST_FILE).is_file():
            return candidate.resolve()
    return None


@dataclass(frozen=True)
class EngineEntry:
    id: str
    root: Path
    enabled: bool = True
    registeredAt: str = ""

    def describe(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "root": str(self.root),
            "enabled": self.enabled,
            "registeredAt": self.registeredAt,
        }


class RegistryV2:
    def __init__(self, app_data: Path) -> None:
        self.app_data = Path(app_data)
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self.app_data / STORE_FILE

    def register(self, manifest: Any, *, replace: bool = True) -> EngineEntry:
        entries = self._load()
        existing = entries.get(manifest.id)
        if existing is not None and not replace:
            raise ManifestError(
                f"引擎已注册：{manifest.id}", path=manifest.path
            )
        entry = EngineEntry(
            id=manifest.id,
            root=manifest.root.resolve(),
            enabled=existing.enabled if existing is not None else True,
            registeredAt=_now(),
        )
        entries[manifest.id] = entry
        self._save(entries)
        return entry

    def unregister(self, engine_id: str) -> bool:
        entries = self._load()
        if entries.pop(engine_id, None) is None:
            return False
        self._save(entries)
        return True

    def set_enabled(self, engine_id: str, enabled: bool) -> EngineEntry:
        entries = self._load()
        entry = entries.get(engine_id)
        if entry is None:
            raise ManifestError(f"引擎未注册：{engine_id}")
        updated = EngineEntry(
            id=entry.id,
            root=entry.root,
            enabled=enabled,
            registeredAt=entry.registeredAt,
        )
        entries[engine_id] = updated
        self._save(entries)
        return updated

    def list(self) -> list[EngineEntry]:
        return sorted(self._load().values(), key=lambda entry: entry.id)

    def find(self, engine_id: str) -> EngineEntry | None:
        return self._load().get(engine_id)

    def load(self, engine_id: str) -> Any | None:
        entry = self.find(engine_id)
        if entry is None or not entry.enabled:
            return None
        manifest = load_manifest(entry.root)
        return manifest if manifest.id == engine_id else None

    def _load(self) -> dict[str, EngineEntry]:
        with self._lock:
            if not self.path.is_file():
                return {}
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return {}
            raw = data.get("engines") if isinstance(data, dict) else None
            if not isinstance(raw, dict):
                return {}
            entries: dict[str, EngineEntry] = {}
            for engine_id, item in raw.items():
                if not isinstance(engine_id, str) or not isinstance(item, dict):
                    continue
                root = item.get("root")
                if not isinstance(root, str):
                    continue
                entries[engine_id] = EngineEntry(
                    id=engine_id,
                    root=Path(root),
                    enabled=bool(item.get("enabled", True)),
                    registeredAt=str(item.get("registeredAt") or ""),
                )
            return entries

    def _save(self, entries: dict[str, EngineEntry]) -> None:
        atomic_write_text(
            self.path,
            json.dumps(
                {
                    "schemaVersion": SCHEMA_VERSION,
                    "engines": {
                        engine_id: entry.describe()
                        for engine_id, entry in entries.items()
                    },
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
        )


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
