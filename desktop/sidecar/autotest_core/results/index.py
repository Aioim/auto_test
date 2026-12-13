"""Run index: the single ledger → run-center document.

Both ``workspace.runs`` and ``run.history`` serve this document, so it is built
in exactly one place. The module lives in ``results`` (not ``execution``) so the
run service can import it without a cycle; its only input is a ledger-shaped
object, never the execution service.

The document is a UI shape, but a stable one: field names and the (Chinese)
empty-history note are part of the run center's contract. Moving it here from
the retired v1 projection bridge kept every field and string identical.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

__all__ = ["build_index"]


def build_index(
    ledger: Any,
    engine_id: str | None,
    *,
    limit: int = 50,
    since: str | None = None,
) -> dict[str, Any]:
    """Project the ledger into the run-center document.

    ``engine_id`` scopes the read to one engine; ``None`` falls back to the
    whole ledger (a project without an engine can still show imported runs).
    ``since`` short-circuits an unchanged index: the caller gets the version
    plus an empty run list instead of the same payload again.
    """
    runs = (
        ledger.list(engine_id, limit=limit)
        if engine_id
        else ledger.history(limit=limit)
    )
    version = f"runs-{len(runs)}-{runs[0]['id']}" if runs else "runs-0-empty"
    if since == version:
        return {
            "version": version,
            "generatedAt": _now(),
            "unchanged": True,
            "index": {
                "generatedAt": _now(),
                "source": {"kind": "ledger", "dir": "", "runs": len(runs)},
                "runs": [],
                "notes": [],
            },
            "warnings": [],
            "full": False,
        }
    return {
        "version": version,
        "generatedAt": _now(),
        "index": {
            "generatedAt": _now(),
            "source": {
                "kind": "ledger",
                "dir": str(ledger.root),
                "resultFiles": 0,
                "containerFiles": 0,
                "results": len(runs),
                "runs": len(runs),
                "gapSeconds": 600,
                "maxRuns": limit,
            },
            "repo": {"branch": None, "commit": None, "generatedAt": None},
            "runs": [
                _run_entry(run, len(runs) - position + 1)
                for position, run in enumerate(runs, start=1)
            ],
            "notes": [] if runs else ["还没有运行记录；运行一次后这里会持续累积。"],
        },
        "warnings": [],
        "full": True,
    }


def _run_entry(run: dict[str, Any], index: int) -> dict[str, Any]:
    counts = run.get("counts") or {}
    total = int(counts.get("total") or 0)
    passed = int(counts.get("passed") or 0)
    cases = [
        _run_case(case)
        for case in run.get("cases") or []
        if isinstance(case, dict)
    ]
    return {
        "id": run.get("id"),
        "index": index,
        "label": run.get("label") or "运行",
        "mode": run.get("mode"),
        "status": _run_status(run.get("state")),
        "startedAt": run.get("startedAt") or "",
        "finishedAt": run.get("finishedAt") or "",
        "durationMs": int(run.get("durationMs") or 0),
        "env": run.get("env"),
        "command": " ".join(run.get("command") or []) or None,
        "git": None,
        "passRate": (passed / total * 100) if total else 0,
        "counts": {
            "total": total,
            "passed": passed,
            "failed": int(counts.get("failed") or 0)
            + int(counts.get("error") or 0),
            "skipped": int(counts.get("skipped") or 0)
            + int(counts.get("broken") or 0),
            "unknown": int(counts.get("unknown") or 0)
            + int(counts.get("unmatched") or 0),
        },
        "suites": _run_suites(cases, str(run.get("startedAt") or "")),
        "cases": cases,
        "artifacts": {
            "text": 0,
            "image": 0,
            "other": int((run.get("artifacts") or {}).get("files") or 0),
            "bytes": int((run.get("artifacts") or {}).get("bytes") or 0),
        },
        "artifactEntries": _artifact_entries(run),
        "source": {
            "kind": "ledger",
            "dir": str((run.get("artifacts") or {}).get("dir") or ""),
            "resultFiles": int((run.get("artifacts") or {}).get("files") or 0),
        },
        "importedFrom": run.get("importedFrom"),
        "importFormat": run.get("importFormat")
        or (run.get("results") or {}).get("format"),
    }


def _artifact_entries(run: dict[str, Any]) -> list[dict[str, Any]]:
    entries = [
        {"name": str(item.get("name")), "size": int(item.get("size") or 0)}
        for item in (run.get("artifacts") or {}).get("entries") or []
        if isinstance(item, dict) and item.get("name")
    ]
    entries.extend(
        {
            "name": str(item.get("path") or item.get("name")),
            "size": int(item.get("size") or 0),
        }
        for item in run.get("attachments") or []
        if isinstance(item, dict) and (item.get("path") or item.get("name"))
    )
    seen: set[str] = set()
    unique = []
    for entry in entries:
        name = entry.get("name")
        if not isinstance(name, str) or name in seen:
            continue
        seen.add(name)
        unique.append(entry)
    return unique


def _run_steps(steps: list[Any], depth: int = 0) -> list[dict[str, Any]]:
    if depth > 10:
        return []
    result = []
    for item in steps:
        if not isinstance(item, dict):
            continue
        result.append(
            {
                "name": str(item.get("name") or "step"),
                "status": item.get("status")
                if item.get("status")
                in ("passed", "failed", "skipped", "broken", "unknown")
                else "unknown",
                "startedAt": str(item.get("startedAt") or ""),
                "durationMs": int(item.get("durationMs") or 0),
                "message": item.get("message"),
                "parameters": _run_parameters(item.get("parameters")),
                "attachments": _run_attachments(item.get("attachments")),
                "steps": _run_steps(item.get("steps") or [], depth + 1),
            }
        )
    return result


def _run_parameters(value: Any) -> list[dict[str, str]]:
    """Executor steps carry ``[{name, value}]``; the UI renders name/value chips."""
    if not isinstance(value, list):
        return []
    parameters: list[dict[str, str]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        raw = item.get("value")
        parameters.append(
            {"name": name, "value": "" if raw is None else str(raw)}
        )
    return parameters


def _run_attachments(value: Any) -> list[dict[str, Any]]:
    """Normalize engine attachments (``name/path/mime``) to the UI shape.

    The ledger stores what ``run.attachment`` can read back, so ``source`` is the
    artifact name inside the run directory.
    """
    if not isinstance(value, list):
        return []
    attachments: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        source = str(item.get("path") or item.get("source") or name)
        mime = str(item.get("type") or item.get("mime") or "")
        text = item.get("text")
        attachments.append(
            {
                "name": name,
                "type": mime or "application/octet-stream",
                "size": int(item.get("size") or 0),
                "source": source,
                "kind": _attachment_kind(mime, name, text),
                "text": text if isinstance(text, str) else None,
                "truncated": bool(item.get("truncated")),
                "omitted": bool(item.get("omitted")),
            }
        )
    return attachments


_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg")


def _attachment_kind(mime: str, name: str, text: Any) -> str:
    lowered = mime.lower()
    if lowered.startswith("image/") or name.lower().endswith(_IMAGE_SUFFIXES):
        return "image"
    if (
        lowered == "application/json"
        or lowered.endswith("+json")
        or name.lower().endswith(".json")
    ):
        return "json"
    if lowered.startswith("text/") or isinstance(text, str):
        return "text"
    return "binary"


def _run_suites(cases: list[dict[str, Any]], started_at: str) -> list[dict[str, Any]]:
    """Group cases by file.

    ``durationMs`` is the **sum of case durations**, not the wall-clock span
    (the ledger has no per-case start time); the run center labels it as a sum.
    """
    groups: dict[str, dict[str, Any]] = {}
    for case in cases:
        name = case.get("file") or "未分组"
        suite = groups.setdefault(
            name,
            {
                "name": name,
                "total": 0,
                "passed": 0,
                "failed": 0,
                "skipped": 0,
                "durationMs": 0,
                "startedAt": started_at,
            },
        )
        suite["total"] += 1
        status = case.get("status")
        if status == "passed":
            suite["passed"] += 1
        elif status in ("failed", "broken", "unknown"):
            suite["failed"] += 1
        elif status == "skipped":
            suite["skipped"] += 1
        suite["durationMs"] += int(case.get("durationMs") or 0)
    return sorted(groups.values(), key=lambda item: item["name"])


def _run_case(case: dict[str, Any]) -> dict[str, Any]:
    status = case.get("status")
    mapped = (
        status
        if status in ("passed", "failed", "broken", "skipped")
        else "unknown"
    )
    raw_key = str(case.get("key") or "")
    file = raw_key.split("::", 1)[0] if "::" in raw_key else ""
    return {
        "id": raw_key,
        "name": raw_key,
        "title": case.get("title") or raw_key,
        "fullName": raw_key,
        "file": file,
        "suite": file,
        "parentSuite": None,
        "subSuite": None,
        "status": mapped,
        "severity": None,
        "owner": None,
        "epic": None,
        "description": None,
        "durationMs": int(case.get("durationMs") or 0),
        "startedAt": "",
        "message": case.get("message"),
        "messageTruncated": False,
        "trace": case.get("trace"),
        "traceTruncated": False,
        "stdout": case.get("stdout"),
        "stdoutTruncated": False,
        "attachments": _run_attachments(case.get("attachments")),
        "steps": _run_steps(case.get("steps") or []),
        "fixtures": [],
        "params": [],
        "links": [],
        "tags": [],
        "feature": None,
        "story": None,
        "layer": None,
    }


def _run_status(state: Any) -> str:
    return {
        "running": "running",
        "succeeded": "passed",
        "failed": "failed",
        "canceled": "canceled",
        "crashed": "failed",
    }.get(str(state), "unknown")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
