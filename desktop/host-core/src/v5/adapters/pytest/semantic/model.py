"""Semantic unit model shared by the providers."""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: Bump one provider version when its payload shape or derivation changes.
#: The version participates in every unit's content hash, so the host sees
#: a changed unit instead of silently reusing an old payload.
PROVIDER_VERSIONS: dict[str, int] = {
    "cases": 2,
    "data": 1,
    "dataMeta": 1,
}

#: Warning shape matches the frontend ``SnapshotWarning`` / data issue rows.
Warning = dict[str, str]


@dataclass(frozen=True)
class Unit:
    """One provider result for one resource (file or workspace singleton)."""

    kind: str
    uri: str
    version: str
    inputs: tuple[str, ...]
    payload: dict[str, Any]
    warnings: tuple[Warning, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "uri": self.uri,
            "version": self.version,
            "inputs": list(self.inputs),
            "payload": self.payload,
            "warnings": list(self.warnings),
        }

    @classmethod
    def from_dict(
        cls,
        uri: str,
        raw: Any,
        *,
        kind: str,
        default_inputs: tuple[str, ...] = (),
    ) -> "Unit | None":
        """Rebuild a cached unit; a damaged entry is a miss, never a failure."""
        if not isinstance(raw, dict):
            return None
        payload = raw.get("payload")
        version = raw.get("version")
        if not isinstance(payload, dict) or not isinstance(version, str) or not version:
            return None
        inputs_raw = raw.get("inputs")
        inputs = (
            tuple(item for item in inputs_raw if isinstance(item, str))
            if isinstance(inputs_raw, list)
            else default_inputs
        )
        warnings_raw = raw.get("warnings")
        warnings = tuple(
            item
            for item in (warnings_raw if isinstance(warnings_raw, list) else [])
            if isinstance(item, dict)
        )
        return cls(
            kind=kind,
            uri=uri,
            version=version,
            inputs=inputs,
            payload=payload,
            warnings=warnings,
        )


def warning(code: str, level: str, message: str) -> Warning:
    """Build a warning row; ``level`` is ``error`` or ``warn``."""
    return {"code": code, "level": level, "message": message}


def _without_timestamps(node: Any) -> Any:
    """Drop wall-clock fields so a version only changes when content changes."""
    if isinstance(node, dict):
        return {
            key: _without_timestamps(value)
            for key, value in node.items()
            if key not in ("generatedAt", "generated_at", "mtimeMs")
        }
    if isinstance(node, list):
        return [_without_timestamps(item) for item in node]
    return node


def json_safe(value: Any) -> Any:
    """Convert a provider value to a deterministic JSON-compatible value.

    YAML is not JSON: ``safe_load`` happily produces ``date``/``datetime``,
    ``bytes`` and ``set``. Those values used to reach ``json.dumps`` inside
    ``content_version`` and the worker response, turning one YAML file into a
    whole-workspace failure. Normalizing at the unit boundary keeps provider
    code natural while guaranteeing the response is serializable.
    """
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        # ``allow_nan=False`` on the sidecar would reject NaN/Infinity anyway.
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return base64.b64encode(bytes(value)).decode("ascii")
    if isinstance(value, Mapping):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (set, frozenset)):
        # Sort by repr so a set's hash order cannot change the version.
        return [json_safe(item) for item in sorted(value, key=repr)]
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if isinstance(value, Path):
        return value.as_posix()
    return str(value)


def content_version(payload: Mapping[str, Any], provider_version: int) -> str:
    """16-char content hash; identical payloads always get the same version."""
    blob = json.dumps(
        _without_timestamps(json_safe(dict(payload))),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    basis = f"{provider_version}:{blob}".encode()
    return hashlib.sha256(basis).hexdigest()[:16]


def make_unit(
    kind: str,
    uri: str,
    payload: dict[str, Any],
    *,
    inputs: Iterable[str] = (),
    warnings: Iterable[Warning] = (),
    provider_version: int | None = None,
) -> Unit:
    """Build a unit and compute its version from the payload."""
    version = PROVIDER_VERSIONS[kind] if provider_version is None else provider_version
    safe_payload = json_safe(payload)
    if not isinstance(safe_payload, dict):  # pragma: no cover - defensive
        safe_payload = {"value": safe_payload}
    return Unit(
        kind=kind,
        uri=uri,
        version=content_version(safe_payload, version),
        inputs=tuple(inputs),
        payload=safe_payload,
        warnings=tuple(warnings),
    )


__all__ = [
    "PROVIDER_VERSIONS",
    "Unit",
    "Warning",
    "content_version",
    "json_safe",
    "make_unit",
    "warning",
]
