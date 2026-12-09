"""Bridge from the sidecar to the engine semantic worker."""

from __future__ import annotations

import subprocess
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..engine import EngineLayout, _terminate_tree, run_semantic_worker
from .model import ALL_KINDS, PROVIDER_BY_KIND, SemanticError, Unit


@dataclass
class WorkerResult:
    units: list[Unit]
    meta: dict[str, Any]
    warnings: list[dict[str, str]]
    stale: list[str]
    generated_at: str
    duration_ms: int
    raw: dict[str, Any] = field(default_factory=dict)


def _warning(value: Any) -> dict[str, str] | None:
    if not isinstance(value, dict):
        return None
    code = value.get("code")
    level = value.get("level")
    message = value.get("message")
    if not isinstance(code, str) or not isinstance(message, str):
        return None
    return {
        "code": code,
        "level": level if level in ("error", "warn") else "warn",
        "message": message,
    }


def _unit_from_raw(raw: Any) -> Unit:
    if not isinstance(raw, dict):
        raise SemanticError("E_SCHEMA", "语义单元不是对象", stage="validate")
    kind = raw.get("kind")
    uri = raw.get("uri")
    version = raw.get("version")
    payload = raw.get("payload")
    if kind not in PROVIDER_BY_KIND:
        raise SemanticError("E_SCHEMA", f"未知 provider：{kind!r}", stage="validate")
    if not isinstance(uri, str) or not uri:
        raise SemanticError("E_SCHEMA", "语义单元缺少 uri", stage="validate")
    if not uri.startswith("$"):
        normalized = uri.replace("\\", "/")
        if normalized.startswith("/") or ".." in normalized.split("/"):
            raise SemanticError("E_SCHEMA", f"语义单元 uri 非法：{uri}", stage="validate")
        uri = normalized
    if not isinstance(version, str) or not version or len(version) > 64:
        raise SemanticError("E_SCHEMA", f"语义单元 version 非法：{uri}", stage="validate")
    if not isinstance(payload, dict):
        raise SemanticError("E_SCHEMA", f"语义单元 payload 非法：{uri}", stage="validate")
    inputs_raw = raw.get("inputs")
    inputs = tuple(str(item) for item in inputs_raw if isinstance(item, str)) if isinstance(inputs_raw, list) else ()
    warnings_raw = raw.get("warnings")
    warnings = tuple(
        item
        for item in (_warning(value) for value in (warnings_raw if isinstance(warnings_raw, list) else []))
        if item is not None
    )
    return Unit(
        kind=kind,
        uri=uri,
        version=version,
        inputs=inputs,
        payload=payload,
        warnings=warnings,
    )


class EngineProviderHost:
    def __init__(self, layout: EngineLayout, *, timeout: float) -> None:
        self.layout = layout
        self.timeout = timeout
        self._closed = threading.Event()
        self._process_lock = threading.Lock()
        self._process: subprocess.Popen[bytes] | None = None

    def close(self) -> None:
        """Cancel the current worker; a running provider exits within ~200ms."""
        self._closed.set()
        with self._process_lock:
            process = self._process
        if process is not None and process.poll() is None:
            _terminate_tree(process)

    def _track_process(self, process: subprocess.Popen[bytes] | None) -> None:
        with self._process_lock:
            self._process = process

    def describe(self) -> list[dict[str, Any]]:
        return [
            {
                "kind": spec.kind,
                "granularity": spec.granularity,
                "include": list(spec.include),
                "globalInputs": list(spec.global_inputs),
                "provides": list(spec.provides),
                "version": spec.version,
            }
            for spec in PROVIDER_BY_KIND.values()
        ]

    def compute(
        self,
        *,
        mode: str,
        kinds: Sequence[str],
        files: Mapping[str, Sequence[str]] | None = None,
        expected_hashes: Mapping[str, str] | None = None,
    ) -> WorkerResult:
        if self._closed.is_set():
            raise SemanticError("E_CANCELLED", "工作区已关闭", stage="spawn")
        selected = sorted({kind for kind in kinds if kind in ALL_KINDS})
        if not selected:
            return WorkerResult([], {}, [], [], "", 0)
        request = {
            "schemaVersion": 1,
            "engineRoot": str(self.layout.engine_root),
            "repoRoot": str(self.layout.project_root),
            "mode": mode,
            "kinds": selected,
            "files": {kind: list(paths) for kind, paths in (files or {}).items() if kind in selected},
            "expectedHashes": dict(expected_hashes or {}),
            "options": {
                "paths": ["tests"],
                "dataRoot": "test_data/test_cases",
                "metaFile": "test_data/group-meta.yaml",
                "resultsDir": "output/allure-results",
                "historyLimit": 10,
                "maxRuns": 20,
                "gapSeconds": 600,
            },
        }
        payload = run_semantic_worker(
            self.layout,
            request,
            timeout=self.timeout,
            cancel=self._closed,
            on_process=self._track_process,
        )
        raw_units = payload.get("units")
        if not isinstance(raw_units, list):
            raise SemanticError("E_SCHEMA", "语义 worker 缺少 units[]", stage="validate")
        units = [_unit_from_raw(item) for item in raw_units]
        raw_warnings = payload.get("warnings")
        warnings = [
            item
            for item in (_warning(value) for value in (raw_warnings if isinstance(raw_warnings, list) else []))
            if item is not None
        ]
        stale_raw = payload.get("stale")
        stale = [item for item in stale_raw if isinstance(item, str)] if isinstance(stale_raw, list) else []
        raw_meta = payload.get("meta")
        meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
        return WorkerResult(
            units=units,
            meta=dict(meta),
            warnings=warnings,
            stale=stale,
            generated_at=str(payload.get("generatedAt") or ""),
            duration_ms=int(payload.get("durationMs") or 0),
            raw=payload,
        )


__all__ = ["EngineProviderHost", "WorkerResult"]
