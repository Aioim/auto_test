"""Watcher invalidation plan (design doc 5.8 / 7.2).

Turns raw file changes into ``analyze`` work. The rules are deliberately
conservative: an unrecognized file under a ``testCase`` root triggers a full
cases rebuild rather than being ignored. Missing a case is worse than an extra
scan.

The plan also owns the "do not react to my own output" rule: while a run is
active, changes inside ``results.dir`` produce no tasks.
"""

from __future__ import annotations

import fnmatch
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..engines.manifest import EngineManifest

__all__ = ["Change", "Task", "glob_match", "plan_changes", "watch_extensions"]


@dataclass(frozen=True)
class Change:
    uri: str
    change: str = "modified"  # created | modified | deleted


@dataclass(frozen=True)
class Task:
    kind: str  # cases | data
    mode: str  # all | files
    files: tuple[str, ...] = ()
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "mode": self.mode,
            "files": list(self.files),
            "reason": self.reason,
        }


def watch_extensions(manifest: EngineManifest) -> tuple[str, ...]:
    """Extensions worth polling: language profile ∪ watch declaration."""
    values = list(manifest.language.extensions) + list(manifest.watch.extensions)
    return tuple(dict.fromkeys(value.lower() for value in values))


def glob_match(path: str, pattern: str) -> bool:
    """``fnmatch`` plus the common ``**/`` = "zero or more dirs" rule."""
    if fnmatch.fnmatchcase(path, pattern):
        return True
    return pattern.startswith("**/") and fnmatch.fnmatchcase(path, pattern[3:])


def plan_changes(
    changes: Iterable[Change],
    manifest: EngineManifest | None,
    roots: Sequence[Any],
    *,
    project_root: str | Path | None = None,
    results_dir: str | Path | None = None,
    running: bool = False,
    invalidate_all: bool = False,
) -> list[Task]:
    """Return the analyze work for a debounced batch of changes."""
    if manifest is None:
        return []
    available = manifest.available
    if not available["cases"] and not available["data"]:
        return []
    kinds = [kind for kind in ("cases", "data") if available[kind]]
    if invalidate_all:
        return [Task(kind, "all", reason="namespace") for kind in kinds]

    analysis = manifest.analysis
    extensions = watch_extensions(manifest)
    data_extensions = set(manifest.language.extensions)
    if analysis is not None:
        data_extensions.update(analysis.extensions)
    results_relative = _results_relative(results_dir, manifest, project_root)

    all_kinds: set[str] = set()
    files: dict[str, set[str]] = {kind: set() for kind in kinds}

    for change in changes:
        uri = change.uri.replace("\\", "/")
        while uri.startswith("./"):
            uri = uri[2:]
        uri = uri.lstrip("/")
        if not uri or _ignored(uri, manifest.watch.ignore):
            continue
        if running and results_relative and _under(uri, results_relative):
            continue
        if analysis is not None and any(
            glob_match(uri, pattern) for pattern in analysis.global_inputs
        ):
            all_kinds.update(kinds)
            continue
        root_kind = _root_kind(uri, roots)
        if root_kind is None:
            continue
        suffix = Path(uri).suffix.lower()
        if root_kind == "testData":
            if "data" in kinds:
                files["data"].add(uri)
            continue
        if root_kind == "code":
            if "cases" in kinds:
                all_kinds.add("cases")
            continue
        # testCase root
        if "cases" not in kinds:
            continue
        matches_test = any(
            glob_match(uri, pattern) for pattern in manifest.language.test_patterns
        )
        if matches_test or suffix in data_extensions or suffix in extensions:
            files["cases"].add(uri)
        else:
            all_kinds.add("cases")

    tasks: list[Task] = []
    for kind in kinds:
        if kind in all_kinds:
            tasks.append(Task(kind, "all", reason="root"))
        elif files[kind]:
            tasks.append(Task(kind, "files", files=tuple(sorted(files[kind])), reason="file"))
    return tasks


def _results_relative(
    results_dir: str | Path | None,
    manifest: EngineManifest,
    project_root: str | Path | None,
) -> str | None:
    if results_dir is None:
        return manifest.execution.results.dir if manifest.execution.results else None
    if project_root is None:
        return str(results_dir).replace("\\", "/")
    try:
        path = Path(results_dir)
        if not path.is_absolute():
            path = Path(project_root) / path
        return path.resolve().relative_to(Path(project_root).resolve()).as_posix()
    except ValueError:
        return None


def _under(uri: str, prefix: str) -> bool:
    prefix = prefix.strip("/")
    return uri == prefix or uri.startswith(prefix + "/")


def _ignored(uri: str, patterns: Sequence[str]) -> bool:
    return any(glob_match(uri, pattern) for pattern in patterns)


def _root_kind(uri: str, roots: Sequence[Any]) -> str | None:
    best: tuple[int, str] | None = None
    for root in roots:
        path = getattr(root, "path", "")
        kind = getattr(root, "kind", None)
        if not kind:
            continue
        prefix = str(path).replace("\\", "/").strip("/")
        if not prefix or prefix == ".":
            matched = True
            length = 0
        else:
            matched = _under(uri, prefix)
            length = len(prefix)
        if matched and (best is None or length > best[0]):
            best = (length, kind)
    return best[1] if best is not None else None
