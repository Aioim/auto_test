"""Workspace v2: open without spawning an analyzer, serve slim projections.

``workspace.open`` only publishes capabilities; no analyzer is started here
(design doc 7.2). The first ``workspace.get``/``workspace.unit`` for an
available kind triggers analysis in the future client layer; this service is
the projection side that a fake/real analyzer feeds through ``apply``.

Unavailable kinds are not errors: the caller gets ``available: false`` and an
empty unit list, so a Go/Java project without data simply shows "未提供".
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..engines.manifest import EngineManifest
from .index import ALL_KINDS, UnitRecord, WorkspaceIndex

__all__ = ["WorkspaceError", "WorkspaceServiceV2"]

EventSink = Callable[[str, dict[str, Any]], None]


class WorkspaceError(RuntimeError):
    def __init__(self, message: str, *, code: str = "E_NOT_FOUND") -> None:
        super().__init__(message)
        self.message = message
        self.code = code

    def as_data(self) -> dict[str, Any]:
        return {"code": self.code, "stage": "workspace", "message": self.message}


class WorkspaceServiceV2:
    def __init__(
        self,
        project_root: str | Path,
        roots: Iterable[Any] = (),
        manifest: EngineManifest | None = None,
        *,
        python: str | None = None,
        event_sink: EventSink | None = None,
    ) -> None:
        self.root = Path(project_root).resolve()
        self.roots = tuple(roots)
        self.manifest = manifest
        self.python = python
        self.event_sink = event_sink
        self.index = WorkspaceIndex()
        self._opened = False
        self.trust_state: dict[str, Any] | None = None
        self._loader: Callable[[str], None] | None = None
        self._rows_loader: Callable[[list[dict[str, Any]]], dict[str, Any]] | None = None
        self._watcher: Any = None
        self._diagnostics: list[dict[str, Any]] = []
        self._namespace: str | None = None
        # No lock here: the index owns its own lock, and every mutation of the
        # manifest/trust/namespace goes through the analyzer lifecycle, which
        # serializes on its own RLock.

    def set_namespace(self, namespace: str | None) -> bool:
        """Compare the analyzer namespace (schema + entry hash).

        A change invalidates every cached unit and forces the next read to
        re-analyze. Returns ``True`` when the namespace actually changed.
        """
        if namespace == self._namespace:
            return False
        self._namespace = namespace
        self.index.clear()
        return True

    def invalidate_namespace(self) -> None:
        self._namespace = None

    @property
    def namespace(self) -> str | None:
        return self._namespace

    def set_diagnostics(self, items: list[dict[str, Any]]) -> None:
        self._diagnostics = list(items)

    def diagnostics(self) -> dict[str, Any]:
        return {
            "version": self.index.version("cases"),
            "items": list(self._diagnostics),
        }

    def set_watcher(self, watcher: Any) -> None:
        self._watcher = watcher

    def set_trust(self, state: dict[str, Any] | None) -> None:
        self.trust_state = state

    def set_loader(self, loader: Callable[[str], None] | None) -> None:
        self._loader = loader

    def set_rows_loader(
        self,
        loader: Callable[[list[dict[str, Any]]], dict[str, Any]] | None,
    ) -> None:
        self._rows_loader = loader

    def set_manifest(self, manifest: EngineManifest | None) -> None:
        """Replace the manifest after ``engine.reload``."""
        self.manifest = manifest
        self.invalidate_namespace()

    # -- capabilities -----------------------------------------------------
    @property
    def available(self) -> dict[str, bool]:
        if self.manifest is None:
            return {"cases": False, "data": False, "run": False, "edit": False}
        available = self.manifest.available
        return {
            "cases": available["cases"],
            "data": available["data"],
            "run": available["run"],
            "edit": available["edit"],
        }

    def describe_roots(self) -> list[dict[str, str]]:
        result = []
        for root in self.roots:
            result.append(
                {
                    "id": str(getattr(root, "id", "")),
                    "kind": str(getattr(root, "kind", "")),
                    "path": str(getattr(root, "path", "")),
                }
            )
        return result

    # -- lifecycle --------------------------------------------------------
    def open(self) -> dict[str, Any]:
        """The ``workspace.open`` payload (v2 native, no UI projection).

        Capabilities and versions describe the open workspace; ``engine`` is the
        bound manifest fact and ``engineRoot`` is ``""`` when no engine is bound.
        """
        self._opened = True
        versions = {kind: self.index.version(kind) for kind in ALL_KINDS}
        manifest = self.manifest
        trusted = bool(self.trust_state and self.trust_state.get("ok"))
        python = (
            self.python or _python_executable(self.root, manifest.root)
            if manifest is not None
            else None
        )
        return {
            "schemaVersion": 2,
            "workspaceId": f"v2:{self.root}",
            "projectRoot": str(self.root),
            "engineRoot": str(manifest.root) if manifest is not None else "",
            # The interpreter the engine's `{python}` resolves to; the UI builds
            # "copy run command" from it instead of guessing a venv layout.
            "python": python,
            "engine": (
                {
                    "id": manifest.id,
                    "version": manifest.version,
                    "root": str(manifest.root),
                    "profile": manifest.profile(trusted=trusted),
                }
                if manifest is not None
                else None
            ),
            "roots": self.describe_roots(),
            "available": self.available,
            "version": versions,
            "workspaceVersion": _workspace_version(versions),
            "watching": self.watching,
            "trust": self.trust_state,
        }

    def delta(
        self,
        since: Mapping[str, str | None] | None = None,
        *,
        reason: str = "sync",
        kinds: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        """The v2 ``workspace.delta`` / ``workspace.changed`` payload.

        ``changed`` lists only the selected kinds whose version differs from
        ``since``; ``since=None`` means "everything changed" (a full refresh or a
        watch push). The key is always present, even when nothing changed.
        """
        versions = {kind: self.index.version(kind) for kind in ALL_KINDS}
        selected = list(kinds) if kinds is not None else list(ALL_KINDS)
        changed = {
            kind: True
            for kind in selected
            if kind in ALL_KINDS
            and (since is None or since.get(kind) != versions[kind])
        }
        return {
            "workspaceId": f"v2:{self.root}",
            "workspaceVersion": _workspace_version(versions),
            "ts": _now(),
            "reason": reason,
            "versions": versions,
            "changed": changed,
        }

    def close(self) -> None:
        self._opened = False
        if self._watcher is not None:
            self._watcher.stop()
        self.index.clear()
        self._namespace = None

    def status(self) -> dict[str, Any]:
        return {
            "mode": "v2",
            "opened": self._opened,
            "available": self.available,
            "counts": self.index.counts(),
            "version": {kind: self.index.version(kind) for kind in ALL_KINDS},
            "engine": self.manifest.id if self.manifest is not None else None,
            "trust": self.trust_state,
            "executionMode": (
                self.manifest.execution.mode if self.manifest is not None else None
            ),
            "namespace": self._namespace,
            "manifest": (
                {
                    "id": self.manifest.id,
                    "version": self.manifest.version,
                    "analysisSchema": (
                        self.manifest.analysis.schema
                        if self.manifest.analysis is not None
                        else None
                    ),
                }
                if self.manifest is not None
                else None
            ),
        }

    @property
    def watching(self) -> bool:
        watch = self._watcher
        return bool(watch is not None and watch.status().get("watching"))

    # -- projections ------------------------------------------------------
    def get(self, kind: str, since: str | None = None) -> dict[str, Any]:
        self._check_kind(kind)
        trusted = bool(self.trust_state and self.trust_state.get("ok"))
        if not self.available.get(kind, False):
            return {
                "kind": kind,
                "version": self.index.version(kind),
                "available": False,
                "trusted": trusted,
                "unchanged": since == self.index.version(kind),
                "units": [],
            }
        self._ensure_loaded(kind)
        payload = self.index.projection(kind, since)
        payload["available"] = True
        payload["trusted"] = trusted
        if kind == "data":
            # The UI needs the data root to turn a unit uri into the
            # data-root-relative ``file`` the pages key on.
            payload["dataRoot"] = self._data_root()
        return payload

    def _data_root(self) -> str:
        for root in self.roots:
            if str(getattr(root, "kind", "")) == "testData":
                path = str(getattr(root, "path", "")).replace("\\", "/").strip("/")
                return "" if path in ("", ".") else path
        return ""

    def _ensure_loaded(self, kind: str) -> None:
        if self._loader is None:
            return
        if not (self.trust_state and self.trust_state.get("ok")):
            return
        # Always let the loader check for a changed manifest / namespace; the
        # lifecycle keeps this cheap when nothing changed.
        self._loader(kind)
        if self._watcher is not None:
            self._watcher.start()

    def ensure_loaded(self, kind: str) -> None:
        """Public entry used by ``workspace.refresh`` after clearing a kind."""
        self._ensure_loaded(kind)

    def unit(self, uri: str) -> dict[str, Any]:
        record = self.index.unit(uri)
        if record is None:
            raise WorkspaceError(f"工作区没有 unit：{uri}")
        return record.describe(slim=False)

    def rows(self, groups: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
        """Rows live in the analyzer; without one every group is empty."""
        requested = [dict(group) for group in groups]
        if (
            self._rows_loader is not None
            and self.available.get("data")
            and self.trust_state
            and self.trust_state.get("ok")
        ):
            self.ensure_loaded("data")
            return self._rows_loader(requested)
        return {
            "groups": {
                str(group.get("id")): {"columns": [], "rows": [], "total": 0}
                for group in requested
            }
        }

    # -- writes -----------------------------------------------------------
    def apply(self, units: Iterable[dict[str, Any]], *, mode: str = "all") -> dict[str, Any]:
        """Install validated analysis units (called by the analysis layer)."""
        by_kind: dict[str, list[UnitRecord]] = {kind: [] for kind in ALL_KINDS}
        for unit in units:
            raw_kind = unit.get("kind")
            kind = (
                {"case": "cases", "data": "data"}.get(raw_kind)
                if isinstance(raw_kind, str)
                else None
            )
            if kind not in ALL_KINDS:
                continue
            if not self.available.get(kind, False):
                continue
            uri = unit.get("uri")
            if not isinstance(uri, str):
                continue
            by_kind[kind].append(
                UnitRecord(
                    kind=kind,
                    uri=uri,
                    version=str(unit.get("version") or ""),
                    inputs=tuple(unit.get("inputs") or ()),
                    payload=dict(unit.get("payload") or {}),
                )
            )
        changed: dict[str, list[str]] = {}
        for kind, records in by_kind.items():
            if not records:
                continue
            if mode == "all":
                self.index.replace_all(kind, records)
            else:
                self.index.apply(kind, records)
            changed[kind] = sorted(record.uri for record in records)
        if changed:
            self._emit_delta(changed)
        return {
            "changed": changed,
            "counts": self.index.counts(),
            "version": {kind: self.index.version(kind) for kind in ALL_KINDS},
        }

    def invalidate(self, kind: str, *, uris: Iterable[str] = ()) -> dict[str, Any]:
        """Drop a kind (``all``) or specific URIs (``files``)."""
        self._check_kind(kind)
        if uris:
            self.index.remove(kind, uris)
        else:
            self.index.clear(kind)
        self._emit_delta({kind: True})
        return {"kind": kind, "version": self.index.version(kind)}

    def refresh(self, kinds: Iterable[str] | None = None) -> dict[str, Any]:
        selected = list(kinds) if kinds else list(ALL_KINDS)
        for kind in selected:
            if kind in ALL_KINDS:
                self.index.clear(kind)
        return {
            "version": {kind: self.index.version(kind) for kind in ALL_KINDS},
            "counts": self.index.counts(),
        }

    # -- helpers ----------------------------------------------------------
    def _check_kind(self, kind: str) -> None:
        if kind not in ALL_KINDS:
            raise WorkspaceError(f"未知的投影类型：{kind}", code="E_UNSUPPORTED")

    def _emit(self, event: str, payload: dict[str, Any]) -> None:
        if self.event_sink is None:
            return
        # Events are advisory: a failing sink must not break the caller.
        with contextlib.suppress(Exception):
            self.event_sink(event, payload)

    def _emit_delta(self, kinds: Mapping[str, Any]) -> None:
        """Push the v2 delta for the kinds that just changed (watch reason)."""
        self._emit("workspace.changed", self.delta(reason="watch", kinds=list(kinds)))


def _python_executable(project_root: Any, engine_root: Any) -> str | None:
    """Resolve ``{python}`` without spawning anything."""
    from ..engines.toolchain import python_executable

    try:
        return python_executable(project_root, engine_root=engine_root)
    except Exception:  # noqa: BLE001 - a missing interpreter is not a fatal open
        return None


def _workspace_version(versions: Mapping[str, str]) -> str:
    """``cases:v3-data:v7``: the composite version a client caches by."""
    return "-".join(f"{kind}:{value}" for kind, value in versions.items())


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
