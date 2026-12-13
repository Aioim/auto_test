"""L0/L1 run pipeline: command → results → join → ledger.

This is the "run without an analyzer" path from the design doc: a project only
needs a manifest with ``execution`` (or no engine at all for ``manual`` runs).
Results are parsed, joined to the catalog when it exists, and written to the
ledger as one record.

Counters: ``counts.total`` is the number of parsed result entries; status
counters cover *matched* entries only, and ``counts.unmatched`` is its own
bucket, so an unmatched entry is never counted as passed. ``total`` is always
``sum(status counts) + unmatched``.
"""

from __future__ import annotations

import contextlib
import shutil
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..engines.manifest import EngineManifest
from ..ledger.store import RunLedger, new_run_id
from ..results.join import JoinResult, join_results
from ..results.parsers.junit import ResultsError, parse_junit
from .command import CommandError, build_command
from .runner import RunOutcome, run_command

__all__ = ["RunRequest", "execute_run", "import_results", "results_counts"]

_STATUS_RANK = {
    "passed": 0,
    "skipped": 1,
    "unknown": 2,
    "broken": 3,
    "failed": 4,
    "error": 5,
}
_COUNTERS = ("passed", "failed", "skipped", "broken", "error", "unknown")


@dataclass(frozen=True)
class RunRequest:
    project_root: Path
    manifest: EngineManifest
    cases: Sequence[Mapping[str, Any]] = ()
    targets: Sequence[str] = ()
    filters: Mapping[str, str | Sequence[str]] | None = None
    env: str | None = None
    label: str = ""
    source: str = "live"
    timeout_ms: int | None = None
    cancel: threading.Event | None = None
    on_line: Callable[[str], None] | None = None
    #: Project-configured interpreter; ``None`` falls back to auto resolution.
    python: str | None = None


def execute_run(
    request: RunRequest,
    ledger: RunLedger,
    *,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Run one command and persist the joined ledger entry."""
    manifest = request.manifest
    root = Path(request.project_root).resolve()
    plan = build_command(
        manifest,
        root,
        targets=request.targets,
        filters=request.filters,
        env=request.env,
        python=request.python,
    )
    results_spec = manifest.execution.results
    if results_spec is not None and results_spec.clean == "run":
        clean_results_dir(plan.results_dir, root)

    outcome = run_command(
        plan,
        on_line=request.on_line,
        timeout_ms=request.timeout_ms,
        cancel=request.cancel,
    )
    entries = _parse_results(results_spec, plan.results_dir) if results_spec else []
    join = join_results(request.cases, entries, order=results_spec.join if results_spec else ("key", "resultKeys", "title"))
    state = _run_state(outcome)
    run = _build_run(
        manifest=manifest,
        root=root,
        run_id=run_id or new_run_id(),
        source=request.source,
        label=request.label,
        env=request.env,
        command=list(plan.argv),
        cwd=_relative(plan.cwd, root),
        started_at=outcome.started_at,
        finished_at=outcome.finished_at,
        duration_ms=outcome.duration_ms,
        state=state,
        exit_code=outcome.exit_code,
        entries=entries,
        join=join,
        cases=request.cases,
        results_dir=results_spec.dir if results_spec else None,
        results_format=results_spec.format if results_spec else None,
    )
    if outcome.tail:
        # The log is an audit nicety: a full disk must not fail the run.
        with contextlib.suppress(OSError):
            run["log"] = ledger.write_log(manifest.id, run["id"], outcome.tail)
    run["mode"] = manifest.execution.mode
    if (
        results_spec is not None
        and results_spec.artifacts in ("copy", "reference")
        and plan.results_dir is not None
    ):
        if results_spec.artifacts == "copy":
            info = ledger.copy_artifacts(manifest.id, run["id"], plan.results_dir)
        else:
            info = ledger.reference_artifacts(plan.results_dir)
        if info is not None:
            run["artifacts"] = info
    stored = ledger.append(run)
    _prune(ledger, manifest, results_spec)
    return stored


def import_results(
    manifest: EngineManifest,
    project_root: str | Path,
    *,
    cases: Sequence[Mapping[str, Any]] = (),
    ledger: RunLedger,
    source: str = "import",
    label: str = "",
    run_id: str | None = None,
    directory: str | Path | None = None,
) -> dict[str, Any]:
    """Import results without running a command (L1)."""
    root = Path(project_root).resolve()
    spec = manifest.execution.results
    if spec is None:
        raise ResultsError("引擎没有声明 execution.results，无法导入结果")
    target = Path(directory).resolve() if directory is not None else manifest.results_dir(root)
    entries = _parse_results(spec, target)
    join = join_results(cases, entries, order=spec.join)
    now = _utc_now()
    run = _build_run(
        manifest=manifest,
        root=root,
        run_id=run_id or new_run_id(),
        source=source,
        label=label,
        env=None,
        command=[],
        cwd=manifest.execution.cwd,
        started_at=now,
        finished_at=now,
        duration_ms=0,
        state="succeeded",
        exit_code=None,
        entries=entries,
        join=join,
        cases=cases,
        results_dir=_relative(target, root) if target is not None else spec.dir,
        results_format=spec.format,
    )
    run["importedFrom"] = (
        _relative(target, root) if target is not None else spec.dir
    )
    run["importFormat"] = spec.format
    run["mode"] = "import"
    info = None
    if target is not None:
        if spec.artifacts == "copy":
            info = ledger.copy_artifacts(manifest.id, run["id"], target)
        else:
            info = ledger.reference_artifacts(target)
    if info is not None:
        run["artifacts"] = info
    stored = ledger.append(run)
    _prune(ledger, manifest, spec)
    return stored


def clean_results_dir(results_dir: Path | None, project_root: Path) -> None:
    """Delete a run's previous output directory (``clean: run``)."""
    if results_dir is None:
        return
    directory = results_dir.resolve()
    root = project_root.resolve()
    if directory == root or root not in directory.parents:
        raise CommandError("结果目录必须位于项目根内，拒绝清理", code="E_OUTSIDE_ROOT")
    if not directory.exists():
        return
    for child in directory.iterdir():
        try:
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
        except OSError:
            continue


def results_counts(entries: Sequence[Mapping[str, Any]], join: JoinResult) -> dict[str, int]:
    counts = {
        "total": len(entries),
        "passed": 0,
        "failed": 0,
        "skipped": 0,
        "broken": 0,
        "error": 0,
        "unknown": 0,
        "unmatched": len(join.unmatched),
    }
    for entry in join.matched:
        status = entry.get("status", "unknown")
        if status in _COUNTERS:
            counts[status] += 1
        else:
            counts["unknown"] += 1
    return counts


def _parse_results(spec: Any, directory: Path | None) -> list[dict[str, Any]]:
    if directory is None:
        return []
    if spec.format != "junit":
        raise ResultsError(
            f"结果格式 {spec.format} 尚未在 v2 中实现（当前支持 junit）"
        )
    if not directory.exists():
        return []
    return parse_junit(directory)


def _build_run(
    *,
    manifest: EngineManifest,
    root: Path,
    run_id: str,
    source: str,
    label: str,
    env: str | None,
    command: list[str],
    cwd: str,
    started_at: str,
    finished_at: str,
    duration_ms: int,
    state: str,
    exit_code: int | None,
    entries: Sequence[Mapping[str, Any]],
    join: JoinResult,
    cases: Sequence[Mapping[str, Any]],
    results_dir: str | None,
    results_format: str | None,
) -> dict[str, Any]:
    run: dict[str, Any] = {
        "id": run_id,
        "source": source,
        "engine": {"id": manifest.id, "version": manifest.version},
        "label": label,
        "env": env,
        "command": command,
        "cwd": cwd,
        "startedAt": started_at,
        "finishedAt": finished_at,
        "durationMs": max(0, int(duration_ms)),
        "state": state,
        "exitCode": exit_code,
        "counts": results_counts(entries, join),
        "catalogCount": len(cases),
        "cases": _aggregate_cases(cases, join),
        "unmatched": join.unmatched,
    }
    if results_dir is not None and results_format is not None:
        run["results"] = {"format": results_format, "dir": results_dir}
    return run


def _aggregate_cases(
    cases: Sequence[Mapping[str, Any]],
    join: JoinResult,
) -> list[dict[str, Any]]:
    """One ledger entry per catalog case, ordered like the catalog."""
    aggregated: dict[str, dict[str, Any]] = {}
    for entry in join.matched:
        key = entry["key"]
        current = aggregated.get(key)
        status = str(entry.get("status", "unknown"))
        if current is None:
            aggregated[key] = {
                "key": key,
                "title": entry.get("title") or key,
                "status": status,
                "durationMs": int(entry.get("durationMs") or 0),
                "matchedBy": entry.get("matchedBy", "none"),
                "message": entry.get("message"),
                "stdout": entry.get("stdout"),
                "trace": entry.get("trace"),
                "steps": [],
                "attachments": [],
            }
            continue
        current["durationMs"] += int(entry.get("durationMs") or 0)
        if current.get("message") is None:
            current["message"] = entry.get("message")
        if current.get("stdout") is None:
            current["stdout"] = entry.get("stdout")
        if current.get("trace") is None:
            current["trace"] = entry.get("trace")
        if _STATUS_RANK.get(status, 0) > _STATUS_RANK.get(current["status"], 0):
            current["status"] = status
    ordered: list[dict[str, Any]] = []
    for case in cases:
        key = case.get("key")
        if isinstance(key, str) and key in aggregated:
            ordered.append(aggregated.pop(key))
    # Cases only present in the result file (catalog stale) still appear.
    ordered.extend(aggregated.values())
    return ordered


def _run_state(outcome: RunOutcome) -> str:
    if outcome.canceled or outcome.timed_out:
        return "canceled"
    if outcome.exit_code == 0:
        return "succeeded"
    return "failed"


def _relative(path: Path, root: Path) -> str:
    try:
        value = path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()
    return value or "."


def _prune(ledger: RunLedger, manifest: EngineManifest, spec: Any) -> None:
    if spec is None:
        return
    ledger.prune(
        manifest.id,
        max_runs=spec.max_runs,
        max_bytes=spec.max_bytes,
    )


def _utc_now() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
