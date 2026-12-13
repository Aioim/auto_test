"""Engine trust for v2 manifests.

Two scopes, per design doc 6.10:

* ``installed``: persisted strict record. Manifest hash, adapter entry hash and
  (when declared) the integrity file must match; any byte change revokes trust.
* ``project``: a project-local engine is confirmed once per application
  session, keyed by its package root. A changed entry only warns; the user is
  asked again after a restart.

The check is a pure function of the manifest plus the stored record; the
lifecycle must call it **before** spawning anything.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..services.atomic import atomic_write_text

__all__ = ["EngineTrustV2", "TrustState"]

STORE_FILE = "trust-v2.json"
SCHEMA_VERSION = 2


@dataclass(frozen=True)
class TrustState:
    ok: bool
    scope: str
    reasons: tuple[str, ...] = ()
    changed: bool = False
    manifest_hash: str | None = None
    entry_hash: str | None = None
    integrity_hash: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "state": "trusted" if self.ok else "untrusted",
            "ok": self.ok,
            "scope": self.scope,
            "reasons": list(self.reasons),
            "changed": self.changed,
            "manifestHash": self.manifest_hash,
            "entryHash": self.entry_hash,
            "integrityHash": self.integrity_hash,
        }


@dataclass
class EngineTrustV2:
    app_data: Path
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _project: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def path(self) -> Path:
        return self.app_data / STORE_FILE

    # -- public API -------------------------------------------------------
    def check(self, manifest: Any, *, scope: str = "installed") -> TrustState:
        hashes = _hashes(manifest)
        if scope == "project":
            return self._check_project(manifest, hashes)
        with self._lock:
            record = self._load().get(manifest.id)
        if record is None:
            return TrustState(
                ok=False,
                scope=scope,
                reasons=("引擎未受信任",),
                **_hash_fields(hashes),
            )
        reasons: list[str] = []
        if str(record.get("root") or "") != str(manifest.root):
            reasons.append("引擎目录与信任记录不一致")
        if record.get("manifestHash") != hashes["manifest_hash"]:
            reasons.append("清单已变化")
        if record.get("entryHash") != hashes["entry_hash"]:
            reasons.append("适配器入口已变化")
        if manifest.integrity.files and (
            not hashes["integrity_hash"]
            or record.get("integrityHash") != hashes["integrity_hash"]
        ):
            reasons.append("完整性校验失败或文件缺失")
        return TrustState(
            ok=not reasons,
            scope=scope,
            reasons=tuple(reasons),
            **_hash_fields(hashes),
        )

    def trust(self, manifest: Any, *, scope: str = "installed", by: str = "user") -> TrustState:
        hashes = _hashes(manifest)
        record = {
            "root": str(manifest.root),
            "manifestHash": hashes["manifest_hash"],
            "entryHash": hashes["entry_hash"],
            "integrityHash": hashes["integrity_hash"],
            "by": by,
            "trustedAt": _now(),
        }
        if scope == "project":
            with self._lock:
                self._project[manifest.id] = record
        else:
            with self._lock:
                data = self._load()
                data[manifest.id] = record
                self._save(data)
        return TrustState(ok=True, scope=scope, **_hash_fields(hashes))

    def revoke(self, engine_id: str, *, scope: str = "installed") -> bool:
        with self._lock:
            if scope == "project":
                return self._project.pop(engine_id, None) is not None
            data = self._load()
            if data.pop(engine_id, None) is None:
                return False
            self._save(data)
            return True

    def describe(self) -> dict[str, Any]:
        with self._lock:
            installed = self._load()
            project = dict(self._project)
        return {
            "schemaVersion": SCHEMA_VERSION,
            "installed": installed,
            "project": project,
        }

    # -- project scope ----------------------------------------------------
    def _check_project(self, manifest: Any, hashes: dict[str, str | None]) -> TrustState:
        with self._lock:
            record = self._project.get(manifest.id)
        if record is None:
            return TrustState(
                ok=False,
                scope="project",
                reasons=("项目引擎需要确认信任",),
                **_hash_fields(hashes),
            )
        if str(record.get("root") or "") != str(manifest.root):
            return TrustState(
                ok=False,
                scope="project",
                reasons=("项目引擎目录与确认记录不一致",),
                **_hash_fields(hashes),
            )
        changed = (
            record.get("manifestHash") != hashes["manifest_hash"]
            or record.get("entryHash") != hashes["entry_hash"]
        )
        return TrustState(
            ok=True,
            scope="project",
            changed=changed,
            reasons=("引擎文件在本次会话中发生变化",) if changed else (),
            **_hash_fields(hashes),
        )

    # -- persistence ------------------------------------------------------
    def _load(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        engines = data.get("engines") if isinstance(data, dict) else None
        return engines if isinstance(engines, dict) else {}

    def _save(self, engines: dict[str, Any]) -> None:
        atomic_write_text(
            self.path,
            json.dumps(
                {"schemaVersion": SCHEMA_VERSION, "engines": engines},
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
        )


def _hash_fields(hashes: dict[str, str | None]) -> dict[str, Any]:
    """Keyword arguments for :class:`TrustState`'s three hash fields."""
    return {
        "manifest_hash": hashes["manifest_hash"],
        "entry_hash": hashes["entry_hash"],
        "integrity_hash": hashes["integrity_hash"],
    }


def _hashes(manifest: Any) -> dict[str, str | None]:
    return {
        "manifest_hash": manifest.manifest_hash(),
        "entry_hash": manifest.adapter_entry_hash(),
        "integrity_hash": manifest.integrity_hash(),
    }


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
