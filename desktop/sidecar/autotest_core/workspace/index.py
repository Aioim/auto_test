"""In-memory unit index and slim projections.

The index is the host's view of what an analyzer reported. Units are keyed by
``(kind, uri)``; a revision counter per kind is what ``workspace.get(since)``
compares. Replacing a whole kind is atomic: a malformed analysis is rejected
before it reaches the index (see :mod:`autotest_core.analysis.units`), so the
old projection is never partially overwritten.

``workspace.get`` must stay small: case projections drop ``resultKeys`` and
``runTarget`` (details come from ``workspace.unit``), data projections never
carry rows. A case unit is one file, so the projection dedupes what repeats per
file: the key prefix goes to the unit (``keyPrefix``), ``locator.uri`` is the
unit ``uri``, and ``title``/``tags`` are omitted when they add nothing.
"""

from __future__ import annotations

import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

__all__ = ["ALL_KINDS", "UnitRecord", "WorkspaceIndex"]

ALL_KINDS = ("cases", "data")


@dataclass(frozen=True)
class UnitRecord:
    kind: str
    uri: str
    version: str
    inputs: tuple[str, ...]
    payload: Mapping[str, Any]

    def describe(self, *, slim: bool) -> dict[str, Any]:
        if not slim:
            return {
                "uri": self.uri,
                "kind": self.kind,
                "version": self.version,
                "inputs": list(self.inputs),
                "payload": dict(self.payload),
            }
        unit: dict[str, Any] = {"uri": self.uri}
        if self.kind == "cases":
            prefix, payload = _slim_cases(self.payload)
            if prefix:
                unit["keyPrefix"] = prefix
        else:
            payload = _slim_data(self.payload)
        unit["payload"] = payload
        return unit


@dataclass
class WorkspaceIndex:
    _units: dict[str, dict[str, UnitRecord]] = field(
        default_factory=lambda: {kind: {} for kind in ALL_KINDS}
    )
    _revisions: dict[str, int] = field(
        default_factory=lambda: dict.fromkeys(ALL_KINDS, 0)
    )
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def version(self, kind: str) -> str:
        with self._lock:
            return f"v{self._revisions[kind]}"

    def changed(self, kind: str, since: str | None) -> bool:
        return since != self.version(kind)

    def units(self, kind: str) -> list[UnitRecord]:
        with self._lock:
            return [self._units[kind][uri] for uri in sorted(self._units[kind])]

    def unit(self, uri: str) -> UnitRecord | None:
        with self._lock:
            for store in self._units.values():
                record = store.get(uri)
                if record is not None:
                    return record
            return None

    def replace_all(self, kind: str, units: Iterable[UnitRecord]) -> None:
        """Swap every unit of ``kind`` (``analyze(all)``)."""
        store = {unit.uri: unit for unit in units}
        with self._lock:
            self._units[kind] = store
            self._revisions[kind] += 1

    def apply(self, kind: str, units: Iterable[UnitRecord]) -> None:
        """Replace only the given URIs (``analyze(files)``)."""
        incoming = list(units)
        with self._lock:
            for unit in incoming:
                self._units[kind][unit.uri] = unit
            if incoming:
                self._revisions[kind] += 1

    def remove(self, kind: str, uris: Iterable[str]) -> None:
        with self._lock:
            removed = False
            for uri in uris:
                if self._units[kind].pop(uri, None) is not None:
                    removed = True
            if removed:
                self._revisions[kind] += 1

    def clear(self, kind: str | None = None) -> None:
        with self._lock:
            kinds = (kind,) if kind else ALL_KINDS
            for item in kinds:
                self._units[item] = {}
                self._revisions[item] += 1

    def projection(self, kind: str, since: str | None = None) -> dict[str, Any]:
        """A ``workspace.get`` payload for one kind."""
        with self._lock:
            revision = f"v{self._revisions[kind]}"
            units = [self._units[kind][uri] for uri in sorted(self._units[kind])]
        if since == revision:
            return {
                "kind": kind,
                "version": revision,
                "available": True,
                "unchanged": True,
                "units": [],
            }
        return {
            "kind": kind,
            "version": revision,
            "available": True,
            "unchanged": False,
            "units": [unit.describe(slim=True) for unit in units],
        }

    def counts(self) -> dict[str, int]:
        with self._lock:
            return {kind: len(self._units[kind]) for kind in ALL_KINDS}


def _slim_cases(payload: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """File-level dedupe: the unit carries the key prefix and the file path.

    Cases stay inside one file unit, so ``locator.uri`` is the unit ``uri`` and
    the per-case ``key`` usually repeats that path (``tests/a.py::test_x``). The
    projection sends what the case list needs; ``workspace.unit`` keeps the full
    object. 20k cases must stay under 1MB (design doc acceptance #11).
    """
    raw = payload.get("cases")
    if not isinstance(raw, list):
        return "", {"cases": []}
    cases = [case for case in raw if isinstance(case, Mapping)]
    keys = [str(case.get("key") or "") for case in cases]
    prefix = _key_prefix(keys)
    if prefix and any(key == prefix for key in keys):
        # A key that *is* the prefix would project as an empty string.
        prefix = ""
    return prefix, {"cases": [_slim_case(case, prefix) for case in cases]}


def _slim_case(case: Mapping[str, Any], prefix: str) -> dict[str, Any]:
    key = str(case.get("key") or "")
    slim: dict[str, Any] = {"key": key[len(prefix) :] if prefix else key}
    title = case.get("title")
    # Omission is a contract: the reader falls back to the key leaf, which is
    # what every reference analyzer publishes as the title.
    if isinstance(title, str) and title and title != _case_leaf(key):
        slim["title"] = title
    locator = case.get("locator")
    if isinstance(locator, Mapping):
        line = locator.get("line")
        if isinstance(line, int) and not isinstance(line, bool) and line > 0:
            slim["line"] = line
        end_line = locator.get("endLine")
        if (
            isinstance(end_line, int)
            and not isinstance(end_line, bool)
            and end_line > 0
            and isinstance(line, int)
            and not isinstance(line, bool)
            and line > 0
            and end_line > line
        ):
            slim["endLine"] = end_line
    traits = case.get("traits")
    if isinstance(traits, Mapping):
        for field in ("feature", "story", "severity", "doc"):
            value = traits.get(field)
            if isinstance(value, str) and value:
                slim[field] = value
        skip = traits.get("skip")
        if isinstance(skip, Mapping):
            slim["skip"] = dict(skip)
        fixtures = traits.get("fixtures")
        if isinstance(fixtures, list):
            values = [str(item) for item in fixtures if isinstance(item, str)]
            if values:
                slim["fixtures"] = values
        tags = traits.get("tags")
        if isinstance(tags, list) and tags:
            slim["tags"] = [str(tag) for tag in tags]
    # ``run.start`` takes engine targets, not catalog keys; ship the target so the
    # case page can run a selection without a second round-trip per case.
    target = case.get("runTarget")
    if isinstance(target, str) and target and target != key:
        slim["runTarget"] = target
    return slim


def _key_prefix(keys: list[str]) -> str:
    """Longest common prefix cut at a ``::``/``#``/``.``/``/`` boundary."""
    if len(keys) < 2 or any(not key for key in keys):
        return ""
    common = keys[0]
    for key in keys[1:]:
        limit = min(len(common), len(key))
        index = 0
        while index < limit and common[index] == key[index]:
            index += 1
        common = common[:index]
        if not common:
            return ""
    cut = 0
    for separator in ("::", "#", ".", "/"):
        found = common.rfind(separator)
        if found >= 0:
            cut = max(cut, found + len(separator))
    prefix = common[:cut]
    return prefix if len(prefix) >= 8 else ""


def _case_leaf(key: str) -> str:
    """The name a reader derives when ``title`` is absent (same rule as the UI)."""
    parts = key.split("::")
    qualname = "::".join(parts[1:]) if len(parts) > 1 else key
    return qualname.rpartition(".")[2] or qualname


def _slim_data(payload: Mapping[str, Any]) -> dict[str, Any]:
    groups = payload.get("groups")
    if not isinstance(groups, list):
        return {"groups": []}
    return {
        "groups": [
            _slim_data_group(group)
            for group in groups
            if isinstance(group, Mapping)
        ]
    }


def _slim_data_group(group: Mapping[str, Any]) -> dict[str, Any]:
    """Projection of one data group; defaults and UI-unused facts are omitted.

    ``id``/``source`` stay available through ``workspace.unit``. The page only
    needs the name, field names/secret flags, row count, environment label,
    issues, description/form and bindings. Empty/default values are implied by
    the v2 reader, mirroring ``host-core/src/workspace.rs::slim_data_group``.
    """
    slim: dict[str, Any] = {}
    if "name" in group:
        slim["name"] = group["name"]
    columns = group.get("columns")
    if isinstance(columns, list):
        compact: list[dict[str, Any]] = []
        for column in columns:
            if not isinstance(column, Mapping):
                continue
            item: dict[str, Any] = {}
            if "name" in column:
                item["name"] = column["name"]
            kind = column.get("type")
            if isinstance(kind, str) and kind and kind != "string":
                item["type"] = kind
            if column.get("secret") is True:
                item["secret"] = True
            compact.append(item)
        if compact:
            slim["columns"] = compact
    count = group.get("rowCount")
    if isinstance(count, int) and not isinstance(count, bool) and count > 0:
        slim["rowCount"] = count
    labels = group.get("labels")
    if isinstance(labels, Mapping) and labels:
        slim["labels"] = dict(labels)
    issues = group.get("issues")
    if isinstance(issues, list) and issues:
        slim["issues"] = list(issues)
    desc = group.get("desc")
    if isinstance(desc, str) and desc:
        slim["desc"] = desc
    form = group.get("form")
    if isinstance(form, str) and form and form != "mapping":
        slim["form"] = form
    bindings = group.get("bindings")
    slim["bindings"] = [
        _slim_binding(binding)
        for binding in (bindings if isinstance(bindings, list) else [])
        if isinstance(binding, Mapping)
    ]
    return slim


def _slim_binding(binding: Mapping[str, Any]) -> dict[str, Any]:
    slim: dict[str, Any] = {}
    for key in ("testFile", "testName"):
        if key in binding:
            slim[key] = binding[key]
    class_name = binding.get("className")
    if isinstance(class_name, str) and class_name:
        slim["className"] = class_name
    line = binding.get("markerLine")
    if isinstance(line, int) and not isinstance(line, bool) and line > 0:
        slim["markerLine"] = line
    for key in ("params", "fixtures"):
        values = binding.get(key)
        if isinstance(values, list) and values:
            slim[key] = list(values)
    return slim
