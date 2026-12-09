"""Per-file semantic unit store and projections.

The store owns three things:

* the last known unit per provider resource (``kind`` + ``uri``);
* the dependency map used to turn watcher paths into dirty units;
* the materialized projections the frontend reads (cases / data / git / runs).

It does no I/O except the small ``lastRun`` carry cache. The workspace service
owns threads, locking and provider invocation.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import os
import tempfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from threading import RLock
from typing import Any

from ...log import get_logger
from .model import (
    ALL_KINDS,
    FILE_KINDS,
    PROVIDER_BY_KIND,
    RUNTIME_COMMAND,
    SemanticError,
    Unit,
)

logger = get_logger("semantic.store")

DATA_ROOT_PREFIX = "test_data/test_cases/"
VALID_SOURCES = ("beta", "alpha", "prod")
MAX_FILE_PATHS_PER_BATCH = 20

#: Full rebuilds are split into independent worker requests. Keeping ``cases``
#: and ``git`` in separate plans matters: a slow Git scan must not delay the
#: case list, and a failed provider must not fail the whole batch. ``data`` /
#: ``dataMeta`` stay together because the data projection needs the meta source
#: before the first data response is trustworthy.
ALL_PLAN_GROUPS: tuple[tuple[str, ...], ...] = (
    ("data", "dataMeta"),
    ("cases",),
    ("junit",),
    ("git",),
    ("runs",),
)


def _without_timestamps(node: Any) -> Any:
    """Drop wall-clock fields recursively; keep content ``version`` fields."""
    if isinstance(node, dict):
        return {
            key: _without_timestamps(value)
            for key, value in node.items()
            if key not in ("generatedAt", "generated_at", "mtimeMs")
        }
    if isinstance(node, list):
        return [_without_timestamps(item) for item in node]
    return node


def content_version(payload: dict[str, Any]) -> str:
    basis = {
        key: value
        for key, value in payload.items()
        if key not in ("version", "unchanged", "generatedAt", "generated_at", "mtimeMs")
    }
    blob = json.dumps(
        _without_timestamps(basis),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def _now_iso() -> str:
    from datetime import datetime

    return datetime.now().astimezone().isoformat(timespec="seconds")


@dataclass
class KindDirty:
    all: bool = False
    uris: set[str] = field(default_factory=set)
    paths: set[str] = field(default_factory=set)

    def empty(self) -> bool:
        return not self.all and not self.uris and not self.paths


@dataclass
class Dirty:
    kinds: dict[str, KindDirty] = field(default_factory=dict)
    truncated: bool = False

    def touch(self, kind: str) -> KindDirty:
        return self.kinds.setdefault(kind, KindDirty())

    def empty(self) -> bool:
        return not self.truncated and all(item.empty() for item in self.kinds.values())

    def merge(self, other: Dirty) -> None:
        self.truncated = self.truncated or other.truncated
        for kind, incoming in other.kinds.items():
            current = self.touch(kind)
            current.all = current.all or incoming.all
            current.uris.update(incoming.uris)
            current.paths.update(incoming.paths)

    def kinds_list(self) -> list[str]:
        return sorted(kind for kind, item in self.kinds.items() if not item.empty() or self.truncated)


@dataclass(frozen=True)
class Plan:
    mode: str  # all | files
    kinds: tuple[str, ...]
    files: dict[str, list[str]] = field(default_factory=dict)

    @property
    def paths(self) -> list[str]:
        return sorted({path for paths in self.files.values() for path in paths})


class SemanticStore:
    def __init__(
        self,
        *,
        last_run_path: Path | None = None,
        legacy_last_run_paths: Sequence[Path] = (),
    ) -> None:
        self._lock = RLock()
        self._units: dict[str, dict[str, Unit]] = {kind: {} for kind in ALL_KINDS}
        self._meta: dict[str, Any] = {}
        self._global_warnings: list[dict[str, str]] = []
        self._file_order: list[str] = []
        self._projections: dict[str, dict[str, Any]] = {}
        self._versions: dict[str, str] = dict.fromkeys(("cases", "data", "git", "runs"), "")
        self._generated_at = _now_iso()
        self._last_run_path = last_run_path
        self._last_run: dict[str, dict[str, Any]] = {}
        self._last_run_serialized = ""
        self._load_last_run(legacy_last_run_paths)

    # -- state ------------------------------------------------------------
    def reset(self) -> None:
        with self._lock:
            self._units = {kind: {} for kind in ALL_KINDS}
            self._meta = {}
            self._global_warnings = []
            self._file_order = []
            self._projections = {}
            self._versions = dict.fromkeys(("cases", "data", "git", "runs"), "")

    def apply(self, units: Iterable[Unit], *, replace_kinds: Iterable[str] = ()) -> None:
        with self._lock:
            for kind in replace_kinds:
                if kind in self._units:
                    self._units[kind] = {}
            for unit in units:
                if unit.kind not in self._units:
                    continue
                self._units[unit.kind][unit.uri] = unit
            self._projections = {}

    def remove(self, removed: Iterable[tuple[str, str]]) -> None:
        with self._lock:
            for kind, uri in removed:
                self._units.get(kind, {}).pop(uri, None)
            self._projections = {}

    def merge_meta(self, meta: dict[str, Any]) -> None:
        with self._lock:
            for key, value in meta.items():
                if value is not None:
                    self._meta[key] = value

    def merge_warnings(self, warnings: Iterable[dict[str, str]], *, replace: bool = False) -> None:
        with self._lock:
            if replace:
                self._global_warnings = []
            seen = {
                (item.get("code", ""), item.get("level", ""), item.get("message", "")) for item in self._global_warnings
            }
            for item in warnings:
                key = (
                    item.get("code", ""),
                    item.get("level", ""),
                    item.get("message", ""),
                )
                if key not in seen:
                    seen.add(key)
                    self._global_warnings.append(dict(item))

    def unit_count(self) -> dict[str, int]:
        with self._lock:
            return {kind: len(units) for kind, units in self._units.items()}

    # -- invalidation -----------------------------------------------------
    def invalidate(self, changes: Iterable[tuple[str, str]], *, truncated: bool = False) -> Dirty:
        """Map ``(root, path)`` changes to dirty providers/units."""
        dirty = Dirty(truncated=truncated)
        if truncated:
            for kind in ALL_KINDS:
                dirty.touch(kind).all = True
            return dirty

        with self._lock:
            for root, raw_path in changes:
                path = raw_path.replace("\\", "/")
                engine_relative = path if root == "engine" else None
                project_relative = path if root == "project" else None
                self._invalidate_one(dirty, root, path, engine_relative, project_relative)
        return dirty

    def _invalidate_one(
        self,
        dirty: Dirty,
        root: str,
        path: str,
        engine_relative: str | None,
        project_relative: str | None,
    ) -> None:
        name = path.rsplit("/", 1)[-1]

        # Shared inputs invalidate every case unit: collection depends on
        # conftest/config, and junit changes only require a re-merge.
        if name == "conftest.py":
            dirty.touch("cases").all = True
        if root == "engine" and path in (
            "pyproject.toml",
            "pytest.ini",
            "setup.cfg",
            "tox.ini",
        ):
            dirty.touch("cases").all = True
        if name == "group-meta.yaml":
            dirty.touch("dataMeta").all = True
        if name.endswith("junit.xml"):
            dirty.touch("junit").all = True

        if engine_relative is not None:
            if engine_relative.startswith("tests/") and engine_relative.endswith(".py"):
                if name.startswith("test_"):
                    dirty.touch("cases").paths.add(engine_relative)
                else:
                    dirty.touch("cases").all = True
            if (
                engine_relative.startswith(DATA_ROOT_PREFIX)
                and engine_relative.endswith(".yaml")
                and name != "group-meta.yaml"
            ):
                dirty.touch("data").paths.add(engine_relative)
            if engine_relative.startswith("output/allure-results/"):
                dirty.touch("runs").all = True
            if engine_relative.startswith(("tests/", "test_data/")):
                dirty.touch("git").all = True

        if project_relative is not None:
            if project_relative.startswith(".git/") or project_relative == ".git":
                dirty.touch("git").all = True
            if project_relative.startswith("engine/tests/") or project_relative.startswith("engine/test_data/"):
                dirty.touch("git").all = True

        # Existing units whose declared inputs match this path are dirty too;
        # this covers provider-specific dependency lists (conftest chain, etc.).
        for kind, units in self._units.items():
            if PROVIDER_BY_KIND[kind].granularity == "workspace":
                continue
            for uri, unit in units.items():
                if engine_relative is not None and engine_relative in unit.inputs:
                    target = dirty.touch(kind)
                    target.paths.add(engine_relative)
                    target.uris.add(uri)

    # -- plans ------------------------------------------------------------
    def plan(self, dirty: Dirty) -> list[Plan]:
        """Split dirty state into worker requests (files batch + workspace)."""
        if dirty.empty():
            return []
        plans: list[Plan] = []
        file_request: dict[str, list[str]] = {}
        all_kinds: set[str] = set()
        for kind, item in dirty.kinds.items():
            spec = PROVIDER_BY_KIND.get(kind)
            if spec is None:
                continue
            if dirty.truncated or item.all or spec.granularity == "workspace":
                all_kinds.add(kind)
                continue
            if item.paths:
                file_request[kind] = sorted(item.paths)
            elif item.uris:
                file_request[kind] = sorted(item.uris)
        total_paths = sum(len(paths) for paths in file_request.values())
        if total_paths > MAX_FILE_PATHS_PER_BATCH:
            all_kinds.update(file_request)
            file_request = {}

        if file_request:
            plans.append(Plan(mode="files", kinds=tuple(sorted(file_request)), files=file_request))
        # Keep lazy projections independent. A single all-kind plan made
        # ``semantic.cases`` wait for Git and JUnit, and one provider error
        # aborted the whole response.
        covered: set[str] = set()
        for group in ALL_PLAN_GROUPS:
            selected = tuple(kind for kind in group if kind in all_kinds)
            if not selected:
                continue
            plans.append(Plan(mode="all", kinds=selected))
            covered.update(selected)
        for kind in sorted(all_kinds - covered):
            plans.append(Plan(mode="all", kinds=(kind,)))
        return plans

    def after_plan(self, plan: Plan, returned: Sequence[Unit], stale: Iterable[str]) -> None:
        """Apply one worker result, removing units whose files disappeared."""
        stale_set = set(stale)
        if plan.mode == "all":
            self.apply(returned, replace_kinds=plan.kinds)
            return

        removed: list[tuple[str, str]] = []
        returned_by_kind: dict[str, set[str]] = {kind: set() for kind in plan.kinds}
        for unit in returned:
            returned_by_kind.setdefault(unit.kind, set()).add(unit.uri)
        for kind, paths in plan.files.items():
            if kind not in FILE_KINDS:
                continue
            for path in paths:
                if path in stale_set:
                    continue
                if path not in returned_by_kind.get(kind, set()):
                    removed.append((kind, path))
        self.remove(removed)
        self.apply(returned)

    # -- projections ------------------------------------------------------
    def projections(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            if not self._projections:
                self._projections = self._build_projections()
            return self._projections

    def projection(self, kind: str) -> dict[str, Any]:
        projections = self.projections()
        if kind not in projections:
            raise SemanticError("E_NO_PROVIDER", f"尚未构建 {kind} 投影", stage="projection")
        return projections[kind]

    def versions(self) -> dict[str, str]:
        with self._lock:
            self.projections()
            return dict(self._versions)

    def workspace_version(self) -> str:
        versions = self.versions()
        return content_version(versions)

    def full(self, kind: str) -> dict[str, Any]:
        self.projections()
        payload = copy.deepcopy(self.projection(kind))
        payload["unchanged"] = False
        payload["full"] = True
        return payload

    def delta(self, since: dict[str, str] | None) -> dict[str, Any]:
        """Pull-style delta: unchanged kinds are omitted, changed kinds are full."""
        since = since or {}
        self.projections()
        versions = dict(self._versions)
        kinds: dict[str, Any] = {}
        for kind, version in versions.items():
            if since.get(kind) == version:
                continue
            payload = copy.deepcopy(self.projection(kind))
            payload["unchanged"] = False
            payload["full"] = True
            kinds[kind] = payload
        return {
            "workspaceVersion": content_version(versions),
            "ts": _now_iso(),
            "reason": "sync",
            "versions": versions,
            "kinds": kinds,
            "warnings": self.collect_warnings(),
        }

    def _build_projections(self) -> dict[str, dict[str, Any]]:
        self._generated_at = _now_iso()
        builders = {
            "cases": self._build_cases,
            "data": self._build_data,
            "git": self._build_git,
            "runs": self._build_runs,
        }
        result = {kind: builder() for kind, builder in builders.items()}
        for kind, payload in result.items():
            version = content_version(payload)
            self._versions[kind] = version
            payload["version"] = version
        return result

    def _build_cases(self) -> dict[str, Any]:
        units = self._units["cases"]
        self._file_order = [uri for uri in self._file_order if uri in units]
        known = set(self._file_order)
        for uri in sorted(units):
            if uri not in known:
                self._file_order.append(uri)
                known.add(uri)

        junit_unit = self._units["junit"].get("$junit")
        results: dict[str, dict[str, Any]] = (
            junit_unit.payload.get("results") if junit_unit is not None else None
        ) or {}
        files: dict[str, dict[str, Any]] = {}
        all_rows: list[dict[str, Any]] = []
        warnings: list[dict[str, str]] = []
        for uri in self._file_order:
            unit = units.get(uri)
            if unit is None:
                continue
            payload = unit.payload
            rows = []
            keys_map = payload.get("junitKeys") or {}
            for raw in payload.get("rows") or []:
                row = dict(raw)
                found = None
                for key in keys_map.get(row.get("id"), []):
                    if key in results:
                        found = results[key]
                        break
                if found is None:
                    found = self._last_run.get(str(row.get("id")))
                row["lastRun"] = found
                rows.append(row)
                if found:
                    self._last_run[str(row.get("id"))] = found
            all_rows.extend(rows)
            warnings.extend(unit.warnings)
            files[uri] = {
                "uri": uri,
                "version": unit.version,
                "sourceHash": payload.get("sourceHash"),
                "rows": rows,
                "ranges": payload.get("ranges") or {},
            }

        meta = {
            "generatedAt": self._generated_at,
            "env": self._meta.get("env") or "beta",
            "fileCount": len(files),
            "caseCount": len(all_rows),
            "pytest": self._meta.get("pytest") or "",
            "command": RUNTIME_COMMAND,
            "hasRun": any(row.get("lastRun") for row in all_rows),
        }
        self._save_last_run()
        return {
            "version": "",
            "generatedAt": self._generated_at,
            "meta": meta,
            "fileOrder": list(self._file_order),
            "files": files,
            "warnings": self._dedupe(warnings + self._global_warnings),
        }

    def _build_data(self) -> dict[str, Any]:
        meta_unit = self._units["dataMeta"].get("$data-meta")
        meta_map: dict[str, dict[str, Any]] = (meta_unit.payload.get("meta") if meta_unit is not None else None) or {}

        binding_index: dict[str, list[dict[str, Any]]] = {}
        for unit in self._units["cases"].values():
            for seed in unit.payload.get("bindings") or []:
                group_id = f"{seed.get('file')}#{seed.get('group')}"
                binding_index.setdefault(group_id, []).append(seed)

        groups: list[dict[str, Any]] = []
        files: dict[str, str] = {}
        warnings: list[dict[str, str]] = []
        group_ids: set[str] = set()
        for uri in sorted(self._units["data"]):
            unit = self._units["data"][uri]
            relative = uri[len(DATA_ROOT_PREFIX) :] if uri.startswith(DATA_ROOT_PREFIX) else uri
            files[relative] = str(unit.payload.get("sourceHash") or unit.version)
            warnings.extend(unit.warnings)
            for raw in unit.payload.get("groups") or []:
                group = dict(raw)
                group_id = f"{group.get('file')}#{group.get('group')}"
                group_ids.add(group_id)
                meta = meta_map.get(group_id, {})
                sources = [source for source in (meta.get("sources") or []) if source in VALID_SOURCES]
                if not sources:
                    warnings.append(
                        {
                            "code": "missing-identity",
                            "level": "warn",
                            "message": f"{group_id} 未在 group-meta.yaml 声明来源，只出现在「全部来源」",
                        }
                    )
                fields = list(group.get("fields") or [])
                seeds = binding_index.get(group_id, [])
                bindings = []
                for seed in seeds:
                    signature = list(seed.get("signature") or [])
                    bindings.append(
                        {
                            "testFile": seed.get("testFile"),
                            "className": seed.get("className") or "",
                            "testName": seed.get("testName"),
                            "markerLine": seed.get("markerLine"),
                            "params": [name for name in signature if name in fields],
                            "fixtures": [name for name in signature if name not in fields],
                        }
                    )
                group["desc"] = str(meta.get("desc") or group.get("desc") or "")
                group["sources"] = sources
                group["fields"] = fields
                group["bindings"] = bindings
                groups.append(group)

        for group_id in sorted(set(binding_index) - group_ids):
            warnings.append(
                {
                    "code": "unknown-group",
                    "level": "error",
                    "message": f"{group_id} 被测试引用，但 YAML 里找不到这个 group",
                }
            )
        groups.sort(key=lambda item: (item.get("file") or "", int(item.get("position") or 0)))

        if meta_unit is not None:
            warnings.extend(meta_unit.warnings)
        return {
            "version": "",
            "generatedAt": self._generated_at,
            "groups": groups,
            "files": dict(sorted(files.items())),
            "warnings": self._dedupe(warnings + self._global_warnings),
        }

    def _build_git(self) -> dict[str, Any]:
        unit = self._units["git"].get("$git")
        payload = unit.payload if unit is not None else {"repo": None, "files": {}}
        warnings = list(unit.warnings) if unit is not None else []
        return {
            "version": unit.version if unit is not None else "",
            "generatedAt": self._generated_at,
            "repo": payload.get("repo")
            or {
                "available": False,
                "error": "Git 尚未读取",
                "name": "",
                "url": None,
                "branch": "unknown",
                "detached": False,
                "head": None,
                "upstream": None,
                "ahead": 0,
                "behind": 0,
                "remoteRef": None,
                "remoteBranch": None,
                "headMerged": False,
                "dirty": False,
                "generatedAt": self._generated_at,
                "gitVersion": None,
            },
            "files": payload.get("files") or {},
            "warnings": self._dedupe(warnings + self._global_warnings),
        }

    def _build_runs(self) -> dict[str, Any]:
        unit = self._units["runs"].get("$runs")
        index = unit.payload if unit is not None else None
        if index is None:
            index = {
                "generatedAt": self._generated_at,
                "source": {
                    "kind": "allure",
                    "dir": "output/allure-results",
                    "resultFiles": 0,
                    "containerFiles": 0,
                    "results": 0,
                    "runs": 0,
                    "gapSeconds": 600,
                    "maxRuns": 20,
                },
                "repo": None,
                "runs": [],
                "notes": ["尚未读取 Allure 结果。"],
            }
        return {
            "version": unit.version if unit is not None else "",
            "generatedAt": self._generated_at,
            "index": index,
            "warnings": list(unit.warnings) if unit is not None else [],
        }

    # -- last run carry ---------------------------------------------------
    def _load_last_run(self, legacy_paths: Sequence[Path]) -> None:
        candidates: list[Path] = []
        if self._last_run_path is not None:
            candidates.append(self._last_run_path)
        candidates.extend(legacy_paths)
        for path in candidates:
            try:
                raw = path.read_text(encoding="utf-8")
            except OSError:
                continue
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                continue
            rows = payload.get("rows") if isinstance(payload, dict) else None
            if not isinstance(rows, list):
                continue
            for row in rows:
                if isinstance(row, dict) and isinstance(row.get("id"), str) and row.get("lastRun"):
                    self._last_run[row["id"]] = row["lastRun"]
            logger.info(
                "last run cache loaded",
                extra={"path": str(path), "rows": len(self._last_run)},
            )
            return

    def _save_last_run(self) -> None:
        if self._last_run_path is None or not self._last_run:
            return
        rows = [{"id": key, "lastRun": value} for key, value in self._last_run.items() if value]
        serialized = json.dumps(rows, ensure_ascii=False, sort_keys=True)
        if serialized == self._last_run_serialized:
            return
        temp_path: str | None = None
        try:
            self._last_run_path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_path = tempfile.mkstemp(
                prefix=".workspace-last-run-",
                suffix=".tmp",
                dir=str(self._last_run_path.parent),
            )
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(json.dumps({"rows": rows}, ensure_ascii=False))
            os.replace(temp_path, self._last_run_path)
            temp_path = None
            self._last_run_serialized = serialized
        except OSError:
            # Cache persistence is best effort; never fail a projection for it.
            pass
        finally:
            if temp_path is not None:
                with contextlib.suppress(OSError):
                    os.unlink(temp_path)

    # -- helpers ----------------------------------------------------------
    def collect_warnings(self) -> list[dict[str, str]]:
        warnings: list[dict[str, str]] = []
        for units in self._units.values():
            for unit in units.values():
                warnings.extend(unit.warnings)
        return self._dedupe(warnings + self._global_warnings)

    @staticmethod
    def _dedupe(items: Iterable[dict[str, str]]) -> list[dict[str, str]]:
        seen: set[tuple[str, str, str]] = set()
        result: list[dict[str, str]] = []
        for item in items:
            key = (item.get("code", ""), item.get("level", ""), item.get("message", ""))
            if key in seen:
                continue
            seen.add(key)
            result.append(dict(item))
        return result


def diff_projections(
    old: dict[str, dict[str, Any]],
    new: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Compute the push delta between two projection snapshots."""
    versions = {kind: new[kind].get("version", "") for kind in new}
    kinds: dict[str, Any] = {}
    # Iterate the projections instead of a hardcoded kind list: adding a
    # provider projection no longer requires editing this function.
    for kind, after_payload in new.items():
        before = old.get(kind)
        after = after_payload
        if after is None:
            continue
        if before is not None and before.get("version") == after.get("version"):
            continue
        if kind == "cases" and before is not None:
            kinds["cases"] = _cases_delta(before, after)
        else:
            kinds[kind] = copy.deepcopy(after)
    return {
        "workspaceVersion": content_version(versions),
        "versions": versions,
        "kinds": kinds,
    }


def _cases_delta(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    old_files = before.get("files") or {}
    new_files = after.get("files") or {}
    files: dict[str, Any] = {}
    for uri, unit in new_files.items():
        old_unit = old_files.get(uri)
        # Compare the whole file projection, not just the semantic unit version:
        # ``lastRun`` can change while the file unit itself is unchanged (a new
        # junit report), and the page still needs that row update.
        if old_unit is None or old_unit != unit:
            files[uri] = copy.deepcopy(unit)
    for uri in set(old_files) - set(new_files):
        files[uri] = None
    return {
        "version": after.get("version", ""),
        "generatedAt": after.get("generatedAt"),
        "meta": copy.deepcopy(after.get("meta") or {}),
        "fileOrder": list(after.get("fileOrder") or []),
        "files": files,
        "warnings": copy.deepcopy(after.get("warnings") or []),
    }


__all__ = [
    "DATA_ROOT_PREFIX",
    "Dirty",
    "KindDirty",
    "Plan",
    "SemanticStore",
    "content_version",
    "diff_projections",
]
