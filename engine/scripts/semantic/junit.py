"""Latest junit XML report as a workspace semantic unit.

The unit exposes ``{results: {key: {state, durationMs, message}}, source}``.
The sidecar merges it into cached case rows by the ``junitKeys`` the case
provider emits, so a finished pytest run updates ``lastRun`` without running
pytest collection again.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from .model import Unit, make_unit, warning

#: Candidate locations, newest wins. Mirrors the old export script so an
#: existing workspace keeps showing its last run.
JUNIT_CANDIDATES = (
    ".tmp/sidecar-junit.xml",
    ".tmp/pytest-temp/junit.xml",
    "output/junit.xml",
    "junit.xml",
)

MESSAGE_LIMIT = 400


def latest_junit(
    engine_root: Path,
    repo_root: Path,
    explicit: str | Path | None = None,
) -> Path | None:
    """Resolve the junit report; ``explicit`` is relative to the engine root."""
    if explicit:
        path = Path(explicit)
        if not path.is_absolute():
            path = engine_root / path
        return path if path.is_file() else None

    candidates: list[Path] = [
        repo_root / ".tmp" / "pytest-temp" / "junit.xml",
        engine_root / ".tmp" / "sidecar-junit.xml",
        engine_root / "output" / "junit.xml",
        engine_root / "junit.xml",
    ]
    existing = [path for path in candidates if path.is_file()]
    if not existing:
        return None
    return max(existing, key=lambda path: path.stat().st_mtime)


def parse(path: Path) -> tuple[dict[str, dict[str, Any]], list[dict[str, str]]]:
    """Parse one junit report; a broken file yields a warning, not an exception."""
    results: dict[str, dict[str, Any]] = {}
    warnings: list[dict[str, str]] = []
    try:
        tree = ET.parse(path)
    except (OSError, ET.ParseError) as exc:
        warnings.append(warning("junit-parse", "warn", f"{path.name} 无法解析：{exc}"))
        return results, warnings

    for case in tree.iter("testcase"):
        key = f"{case.get('classname') or ''}::{case.get('name') or ''}"
        state = "passed"
        message: str | None = None
        skipped = case.find("skipped")
        failure = case.find("failure")
        error = case.find("error")
        if skipped is not None:
            state = "skipped"
            message = skipped.get("message") or (skipped.text or "").strip() or None
        elif failure is not None:
            state = "failed"
            message = (failure.get("message") or "").strip() or None
        elif error is not None:
            state = "error"
            message = (error.get("message") or "").strip() or None
        try:
            duration = float(case.get("time") or 0) * 1000
        except ValueError:
            duration = 0
        results[key] = {
            "state": state,
            "durationMs": round(duration),
            "message": message[:MESSAGE_LIMIT] if message else None,
        }
    return results, warnings


def _source_of(path: Path | None, engine_root: Path, repo_root: Path) -> str | None:
    if path is None:
        return None
    resolved = path.resolve()
    for base in (engine_root.resolve(), repo_root.resolve()):
        try:
            return resolved.relative_to(base).as_posix()
        except ValueError:
            continue
    return resolved.as_posix()


def compute(
    engine_root: Path,
    repo_root: Path,
    explicit: str | Path | None = None,
) -> tuple[Unit, list[dict[str, str]]]:
    """Build the ``$junit`` unit (empty results when no report exists)."""
    path = latest_junit(engine_root, repo_root, explicit)
    if path is None:
        payload: dict[str, Any] = {"results": {}, "source": None, "generatedAt": None}
        return make_unit("junit", "$junit", payload, inputs=()), []

    results, warnings = parse(path)
    payload = {
        "results": results,
        "source": _source_of(path, engine_root, repo_root),
        "mtimeMs": path.stat().st_mtime_ns // 1_000_000,
    }
    inputs = [payload["source"]] if payload["source"] else []
    return make_unit("junit", "$junit", payload, inputs=inputs, warnings=warnings), warnings


__all__ = ["JUNIT_CANDIDATES", "compute", "latest_junit", "parse"]
