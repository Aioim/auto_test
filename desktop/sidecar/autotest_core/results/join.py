"""Join parsed results to catalog cases (design doc 4.6).

Order is ``key`` → ``resultKeys`` → title heuristic. Every parsed entry ends up
either attached to one case or in ``unmatched``; nothing is silently dropped
and an unmatched entry is never counted as passed.

The title heuristic strips parameter suffixes (``(...)`` / ``[...]``),
collapses whitespace and lowercases, then requires the same file. It is a
fallback only: an engine can disable it with ``results.join``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

__all__ = ["JoinResult", "join_results", "normalize_title"]

_PARAM_SUFFIX = re.compile(r"\s*(?:\([^()]*\)|\[[^\[\]]*\])\s*$")


def normalize_title(title: str) -> str:
    """Normalize a display name for the heuristic join."""
    text = title.strip()
    while True:
        stripped = _PARAM_SUFFIX.sub("", text)
        if stripped == text:
            break
        text = stripped
    return " ".join(text.split()).casefold()


@dataclass
class JoinResult:
    #: One entry per matched result, in result-file order.
    matched: list[dict[str, Any]] = field(default_factory=list)
    #: Entries no case claimed; ``counts.unmatched`` is ``len(unmatched)``.
    unmatched: list[dict[str, Any]] = field(default_factory=list)
    #: ``case.key`` → matched entries (parameterized invocations keep order).
    by_case: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    @property
    def matched_count(self) -> int:
        return len(self.matched)


def join_results(
    cases: Sequence[Mapping[str, Any]],
    results: Sequence[Mapping[str, Any]],
    *,
    order: Sequence[str] = ("key", "resultKeys", "title"),
) -> JoinResult:
    """Attach each parsed result to at most one case."""
    by_key: dict[str, Mapping[str, Any]] = {}
    alias_index: dict[str, Mapping[str, Any]] = {}
    title_index: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for case in cases:
        key = case.get("key")
        if not isinstance(key, str):
            continue
        by_key.setdefault(key, case)
        for alias in case.get("resultKeys") or ():
            if isinstance(alias, str):
                alias_index.setdefault(alias, case)
        locator = case.get("locator") or {}
        uri = locator.get("uri") if isinstance(locator, Mapping) else None
        title = case.get("title")
        if isinstance(uri, str) and isinstance(title, str):
            title_index.setdefault((uri, normalize_title(title)), []).append(case)

    outcome = JoinResult()
    allowed = set(order)
    for entry in results:
        keys = [key for key in entry.get("resultKeys") or () if isinstance(key, str)]
        matched_case: Mapping[str, Any] | None = None
        matched_by = "none"
        if "key" in allowed:
            for candidate in keys:
                found = by_key.get(candidate)
                if found is not None:
                    matched_case = found
                    matched_by = "key"
                    break
        if matched_case is None and "resultKeys" in allowed:
            for candidate in keys:
                found = alias_index.get(candidate)
                if found is not None:
                    matched_case = found
                    matched_by = "alias"
                    break
        if matched_case is None and "title" in allowed:
            file = entry.get("file")
            title = entry.get("title")
            if isinstance(file, str) and isinstance(title, str):
                candidates = title_index.get((file, normalize_title(title))) or []
                if candidates:
                    matched_case = candidates[0]
                    matched_by = "heuristic"
                    if len(candidates) > 1:
                        outcome.warnings.append(
                            f"标题启发式命中多个用例：{title} ({file})"
                        )
        if matched_case is None:
            outcome.unmatched.append(_unmatched_entry(entry))
            continue
        case_key = str(matched_case["key"])
        matched_entry = {
            "key": case_key,
            "title": str(entry.get("title") or case_key),
            "status": _status(entry.get("status")),
            "durationMs": _int(entry.get("durationMs")),
            "matchedBy": matched_by,
            "file": entry.get("file"),
            "message": entry.get("message"),
            "stdout": entry.get("stdout"),
            "trace": entry.get("details"),
            "resultKeys": list(keys),
        }
        outcome.matched.append(matched_entry)
        outcome.by_case.setdefault(case_key, []).append(matched_entry)
    return outcome


def _unmatched_entry(entry: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "resultKeys": [key for key in entry.get("resultKeys") or () if isinstance(key, str)],
        "title": str(entry.get("title") or "(unnamed)"),
        **({"file": entry["file"]} if entry.get("file") else {}),
        "status": _status(entry.get("status")),
        "durationMs": _int(entry.get("durationMs")),
    }


def _status(value: Any) -> str:
    return value if value in ("passed", "failed", "skipped", "broken", "error", "unknown") else "unknown"


def _int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value
