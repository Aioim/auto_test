"""Worker orchestration: one JSON request in, a batch of semantic units out.

The sidecar calls this module through ``scripts/semantic_worker.py``. Keeping
the dispatch here means the CLI only owns argument parsing, atomic writes and
the structured error envelope.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from . import cases, data, git, junit, runs
from .model import PROVIDER_VERSIONS, SCHEMA_VERSION, Unit

ALL_KINDS: tuple[str, ...] = ("cases", "data", "dataMeta", "junit", "git", "runs")

#: Workspace-scoped providers ignore a changed-file batch and recompute whole.
WORKSPACE_KINDS = frozenset({"dataMeta", "junit", "git", "runs"})


class RequestError(RuntimeError):
    """The request itself is malformed (not a provider failure)."""

    def __init__(self, message: str, detail: str | None = None) -> None:
        super().__init__(message)
        self.detail = detail


def _now_iso() -> str:
    from datetime import datetime

    return datetime.now().astimezone().isoformat(timespec="seconds")


def _hash_file(path: Path) -> str | None:
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    return hashlib.sha1(raw).hexdigest()[:16]


def _dedupe(items: Iterable[dict[str, str]]) -> list[dict[str, str]]:
    seen: set[tuple[str, str, str]] = set()
    result: list[dict[str, str]] = []
    for item in items:
        key = (item.get("code", ""), item.get("level", ""), item.get("message", ""))
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def _request_paths(value: Any, kind: str) -> list[str]:
    if isinstance(value, dict):
        raw = value.get(kind) or []
    elif isinstance(value, list):
        raw = value
    else:
        raw = []
    return [str(item) for item in raw if isinstance(item, str) and item]


def _workspace_path(engine_root: Path, repo_root: Path) -> str:
    try:
        return engine_root.resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        return engine_root.as_posix()


def run_request(request: dict[str, Any]) -> dict[str, Any]:
    """Execute one semantic request and return the response envelope."""
    if not isinstance(request, dict):
        raise RequestError("请求必须是对象")
    schema = request.get("schemaVersion")
    if schema != SCHEMA_VERSION:
        raise RequestError("语义请求版本不兼容", f"schemaVersion={schema!r}")

    raw_engine = request.get("engineRoot")
    if not isinstance(raw_engine, str) or not raw_engine:
        raise RequestError("缺少 engineRoot")
    engine_root = Path(raw_engine).expanduser().resolve()
    if not engine_root.is_dir():
        raise RequestError("engineRoot 不是目录", str(engine_root))
    raw_repo = request.get("repoRoot")
    repo_root = Path(raw_repo).expanduser().resolve() if isinstance(raw_repo, str) and raw_repo else engine_root.parent
    mode = str(request.get("mode") or "all")
    if mode not in ("all", "files"):
        raise RequestError("mode 只接受 all / files", mode)
    kinds = [str(kind) for kind in (request.get("kinds") or ALL_KINDS)]
    unknown = [kind for kind in kinds if kind not in ALL_KINDS]
    if unknown:
        raise RequestError("未知的 provider kind", ", ".join(unknown))

    raw_options = request.get("options")
    options: dict[str, Any] = raw_options if isinstance(raw_options, dict) else {}
    files_payload: Any = request.get("files")
    raw_expected = request.get("expectedHashes")
    expected: dict[str, Any] = raw_expected if isinstance(raw_expected, dict) else {}

    started = time.monotonic()
    stale: set[str] = set()
    before: dict[str, str | None] = {}
    for relative, digest in expected.items():
        if not isinstance(relative, str) or not isinstance(digest, str):
            continue
        current = _hash_file(engine_root / relative)
        before[relative] = current
        if current != digest:
            stale.add(relative)

    units: list[Unit] = []
    warnings: list[dict[str, str]] = []
    meta: dict[str, Any] = {"workspacePath": _workspace_path(engine_root, repo_root)}

    case_files = _request_paths(files_payload, "cases")
    data_files = _request_paths(files_payload, "data")

    if "cases" in kinds:
        usable = [file for file in case_files if file not in stale]
        case_units, case_meta, case_warnings = cases.compute(
            engine_root,
            repo_root,
            mode=mode,
            files=usable,
            options=options,
        )
        units.extend(case_units)
        meta.update(case_meta)
        warnings.extend(case_warnings)

    if "data" in kinds:
        usable = [file for file in data_files if file not in stale]
        data_units, data_meta, data_warnings = data.compute(
            engine_root,
            mode=mode,
            files=usable,
            options=options,
        )
        units.extend(data_units)
        meta.update(data_meta)
        warnings.extend(data_warnings)

    if "dataMeta" in kinds:
        meta_unit, meta_warnings = data.compute_meta(engine_root, options=options)
        units.append(meta_unit)
        warnings.extend(meta_warnings)

    if "junit" in kinds:
        junit_unit, junit_warnings = junit.compute(
            engine_root,
            repo_root,
            options.get("junit"),
        )
        units.append(junit_unit)
        warnings.extend(junit_warnings)
        meta["junitSource"] = junit_unit.payload.get("source")

    if "git" in kinds:
        units.append(
            git.compute(
                engine_root,
                repo_root,
                history_limit=int(options.get("historyLimit") or git.DEFAULT_HISTORY_LIMIT),
            )
        )

    if "runs" in kinds:
        units.append(
            runs.compute(
                engine_root,
                repo_root,
                gap_seconds=int(options.get("gapSeconds") or runs.DEFAULT_GAP_SECONDS),
                max_runs=int(options.get("maxRuns") or runs.DEFAULT_MAX_RUNS),
            )
        )

    # A file that changed while providers were reading it makes its unit stale:
    # drop it so the sidecar keeps the previous unit and schedules a retry.
    for relative in expected:
        if relative in before:
            after = _hash_file(engine_root / relative)
            if after != before[relative]:
                stale.add(relative)
    if stale:
        kept: list[Unit] = []
        for unit in units:
            if set(unit.inputs) & stale:
                continue
            kept.append(unit)
        units = kept
        warnings.append(
            {
                "code": "stale-input",
                "level": "warn",
                "message": f"{len(stale)} 个文件在计算期间发生变化，已安排重算",
            }
        )

    return {
        "schemaVersion": SCHEMA_VERSION,
        "generatedAt": _now_iso(),
        "providerVersions": dict(PROVIDER_VERSIONS),
        "units": [unit.as_dict() for unit in units],
        "meta": meta,
        "warnings": _dedupe(warnings),
        "stale": sorted(stale),
        "durationMs": int((time.monotonic() - started) * 1000),
    }


__all__ = ["ALL_KINDS", "RequestError", "WORKSPACE_KINDS", "run_request"]
