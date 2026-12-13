"""Run ledger: the single source of truth for run history.

Layout (design doc 7.2)::

    <appData>/runs/<engineId>/<runId>.json
    <appData>/runs/<engineId>/artifacts/<runId>/...

One JSON file per run makes append atomic and keeps the ledger independent of
any engine directory: deleting an engine package never deletes history, and the
run center never reads an adapter's own result store.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..services.atomic import atomic_write_bytes, atomic_write_text

__all__ = [
    "DEFAULT_MAX_BYTES",
    "DEFAULT_MAX_RUNS",
    "MAX_ATTACHMENT_BYTES",
    "LedgerError",
    "RunLedger",
    "new_run_id",
]

DEFAULT_MAX_RUNS = 50
DEFAULT_MAX_BYTES = 2 * 1024 * 1024 * 1024
MAX_ATTACHMENT_BYTES = 16 * 1024 * 1024

#: ``list`` is a method name on :class:`RunLedger`, which shadows the builtin
#: inside the class body; these aliases keep return annotations resolvable.
_RunList = list[dict[str, Any]]
_StrList = list[str]

_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_ENGINE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")
_STATES = frozenset({"running", "succeeded", "failed", "canceled", "crashed"})
_SOURCES = frozenset({"live", "import", "manual"})
_STATUSES = frozenset(
    {"passed", "failed", "skipped", "broken", "error", "unknown"}
)
_COUNTERS = (
    "total",
    "passed",
    "failed",
    "skipped",
    "broken",
    "error",
    "unknown",
    "unmatched",
)


class LedgerError(RuntimeError):
    code = "E_SCHEMA"

    def __init__(self, message: str, *, code: str = "E_SCHEMA") -> None:
        super().__init__(message)
        self.message = message
        self.code = code

    def as_data(self) -> dict[str, Any]:
        return {"code": self.code, "stage": "ledger", "message": self.message}


def new_run_id(now: datetime | None = None) -> str:
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%d-%H%M%S")
    return f"run-{stamp}-{uuid.uuid4().hex[:4]}"


class RunLedger:
    def __init__(self, app_data: str | Path) -> None:
        self.root = Path(app_data) / "runs"
        self.root.mkdir(parents=True, exist_ok=True)

    # -- paths ------------------------------------------------------------
    def engine_dir(self, engine_id: str) -> Path:
        _check_engine_id(engine_id)
        return self.root / engine_id

    def run_path(self, engine_id: str, run_id: str) -> Path:
        _check_run_id(run_id)
        return self.engine_dir(engine_id) / f"{run_id}.json"

    def artifacts_dir(self, engine_id: str, run_id: str) -> Path:
        return self.engine_dir(engine_id) / "artifacts" / _check_run_id(run_id)

    def write_log(self, engine_id: str, run_id: str, text: str) -> str:
        """Persist the run's bounded log; returns a project-neutral relative path."""
        directory = self.artifacts_dir(engine_id, run_id)
        directory.mkdir(parents=True, exist_ok=True)
        atomic_write_text(directory / "run.log", text)
        return f"artifacts/{run_id}/run.log"

    def read_log(self, engine_id: str, run_id: str) -> str | None:
        path = self.artifacts_dir(engine_id, run_id) / "run.log"
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

    def write_artifact(self, engine_id: str, run_id: str, name: str, data: bytes) -> str:
        path = self.artifact_path(engine_id, run_id, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(path, data)
        return path.relative_to(self.artifacts_dir(engine_id, run_id)).as_posix()

    def read_artifact(self, engine_id: str, run_id: str, name: str) -> bytes:
        path = self.artifact_path(engine_id, run_id, name)
        try:
            size = path.stat().st_size
        except OSError as error:
            raise LedgerError(f"附件不存在：{name}", code="E_NOT_FOUND") from error
        if size > MAX_ATTACHMENT_BYTES:
            raise LedgerError(
                f"附件过大（>{MAX_ATTACHMENT_BYTES} 字节）",
                code="E_TOO_LARGE",
            )
        try:
            return path.read_bytes()
        except OSError as error:
            raise LedgerError(f"附件读取失败：{error}", code="E_IO") from error

    def artifact_path(self, engine_id: str, run_id: str, name: str) -> Path:
        base = self.artifacts_dir(engine_id, run_id).resolve()
        if not isinstance(name, str) or not name.strip():
            raise LedgerError("附件名不能为空", code="E_INVALID_PATH")
        relative = name.replace("\\", "/").lstrip("/")
        target = (base / relative).resolve()
        try:
            target.relative_to(base)
        except ValueError as error:
            raise LedgerError("附件路径越界", code="E_OUTSIDE_ROOT") from error
        return target

    def copy_artifacts(
        self,
        engine_id: str,
        run_id: str,
        source: str | Path,
        *,
        max_files: int = 500,
        max_bytes: int = 64 * 1024 * 1024,
    ) -> dict[str, Any] | None:
        """Copy a result directory into the ledger (``artifacts: copy``)."""
        import shutil

        directory = Path(source)
        if not directory.is_dir():
            return None
        target = self.artifacts_dir(engine_id, run_id) / "results"
        files = 0
        total = 0
        entries: list[dict[str, Any]] = []
        for path in sorted(directory.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            try:
                size = path.stat().st_size
            except OSError:
                continue
            if files >= max_files or total + size > max_bytes:
                break
            relative = path.relative_to(directory)
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(path, destination)
            except OSError:
                continue
            files += 1
            total += size
            if len(entries) < 50:
                entries.append({"name": relative.as_posix(), "size": size})
        return {
            "mode": "copy",
            "dir": "results",
            "files": files,
            "bytes": total,
            "entries": entries,
        }

    def reference_artifacts(
        self,
        source: str | Path,
        *,
        max_files: int = 5000,
    ) -> dict[str, Any] | None:
        """Record a result directory in place (``artifacts: reference``)."""
        directory = Path(source)
        if not directory.is_dir():
            return None
        files = 0
        total = 0
        entries: list[dict[str, Any]] = []
        for path in sorted(directory.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            try:
                size = path.stat().st_size
            except OSError:
                continue
            files += 1
            total += size
            if len(entries) < 50:
                entries.append(
                    {"name": path.relative_to(directory).as_posix(), "size": size}
                )
            if files >= max_files:
                break
        return {
            "mode": "reference",
            "dir": str(directory.resolve()),
            "files": files,
            "bytes": total,
            "entries": entries,
        }

    # -- writes -----------------------------------------------------------
    def append(self, run: dict[str, Any]) -> dict[str, Any]:
        """Validate and atomically persist one run (same id replaces)."""
        normalized = validate_run(run)
        path = self.run_path(normalized["engine"]["id"], normalized["id"])
        atomic_write_text(
            path,
            json.dumps(normalized, ensure_ascii=False, indent=2) + "\n",
        )
        return normalized

    def delete(self, engine_id: str, run_id: str) -> bool:
        path = self.run_path(engine_id, run_id)
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return False

    # -- reads ------------------------------------------------------------
    def get(self, engine_id: str, run_id: str) -> dict[str, Any]:
        path = self.run_path(engine_id, run_id)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as error:
            raise LedgerError(f"运行不存在：{run_id}", code="E_RUN_NOT_FOUND") from error
        except (OSError, json.JSONDecodeError) as error:
            raise LedgerError(f"运行记录无法读取：{error}") from error
        return validate_run(data)

    def list(self, engine_id: str, *, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        directory = self.engine_dir(engine_id)
        runs = _read_runs(directory)
        return runs[offset : offset + max(0, limit)]

    def latest(self, engine_id: str) -> dict[str, Any] | None:
        runs = self.list(engine_id, limit=1)
        return runs[0] if runs else None

    def find(self, run_id: str) -> dict[str, Any] | None:
        """Find one run without knowing its engine (used by ``run.status``)."""
        _check_run_id(run_id)
        if not self.root.is_dir():
            return None
        for directory in self.root.iterdir():
            if not directory.is_dir() or not _ENGINE_ID_RE.match(directory.name):
                continue
            path = directory / f"{run_id}.json"
            if not path.is_file():
                continue
            try:
                return validate_run(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError, LedgerError):
                return None
        return None

    def history(self, *, limit: int = 100, offset: int = 0) -> _RunList:
        runs: list[dict[str, Any]] = []
        if self.root.is_dir():
            for entry in sorted(self.root.iterdir()):
                if entry.is_dir() and _ENGINE_ID_RE.match(entry.name):
                    runs.extend(_read_runs(entry))
        runs.sort(key=lambda item: (item.get("startedAt", ""), item.get("id", "")), reverse=True)
        return runs[offset : offset + max(0, limit)]

    def stats(self, engine_id: str | None = None) -> dict[str, Any]:
        """Ledger disk usage for the run center / retention display."""
        if engine_id:
            directory = self.engine_dir(engine_id)
            directories = [directory] if directory.is_dir() else []
        elif self.root.is_dir():
            directories = [
                entry
                for entry in sorted(self.root.iterdir())
                if entry.is_dir() and _ENGINE_ID_RE.match(entry.name)
            ]
        else:
            directories = []
        runs = 0
        json_bytes = 0
        artifact_bytes = 0
        for directory in directories:
            for path in directory.glob("*.json"):
                try:
                    json_bytes += path.stat().st_size
                    runs += 1
                except OSError:
                    continue
            artifact_bytes += _tree_size(directory / "artifacts")
        return {
            "engineId": engine_id,
            "runs": runs,
            "jsonBytes": json_bytes,
            "artifactBytes": artifact_bytes,
            "bytes": json_bytes + artifact_bytes,
        }

    # -- retention --------------------------------------------------------
    def prune(
        self,
        engine_id: str,
        *,
        max_runs: int = DEFAULT_MAX_RUNS,
        max_bytes: int = DEFAULT_MAX_BYTES,
    ) -> _StrList:
        """Delete oldest runs past the count/byte budget; returns removed ids."""
        directory = self.engine_dir(engine_id)
        if not directory.is_dir():
            return []
        entries: list[tuple[str, str, Path, int, int]] = []
        for path in directory.glob("*.json"):
            if not path.is_file():
                continue
            started = ""
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("startedAt"), str):
                    started = data["startedAt"]
            except (OSError, json.JSONDecodeError):
                pass
            try:
                size = path.stat().st_size
            except OSError:
                continue
            artifacts = _tree_size(directory / "artifacts" / path.stem)
            entries.append((started, path.stem, path, size, artifacts))
        entries.sort(key=lambda item: (item[0], item[1]))
        removed: list[str] = []
        while len(entries) > max(1, max_runs):
            _, run_id, path, _, _ = entries.pop(0)
            _unlink(path)
            _unlink_tree(directory / "artifacts" / run_id)
            removed.append(run_id)
        total = sum(item[3] + item[4] for item in entries)
        while total > max_bytes and len(entries) > 1:
            _, run_id, path, size, artifacts = entries.pop(0)
            total -= size + artifacts
            _unlink(path)
            _unlink_tree(directory / "artifacts" / run_id)
            removed.append(run_id)
        return removed


def _read_runs(directory: Path) -> list[dict[str, Any]]:
    if not directory.is_dir():
        return []
    runs: list[dict[str, Any]] = []
    for path in directory.glob("*.json"):
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            runs.append(validate_run(data))
        except (OSError, json.JSONDecodeError, LedgerError):
            # A corrupt history file must not hide the rest of the history.
            continue
    runs.sort(key=lambda item: (item.get("startedAt", ""), item.get("id", "")), reverse=True)
    return runs


def _unlink(path: Path) -> None:
    # Retention is best effort: a locked file is retried on the next prune.
    with contextlib.suppress(OSError):
        os.remove(path)


def _unlink_tree(path: Path) -> None:
    import shutil

    # Retention is best effort: a locked file is retried on the next prune.
    with contextlib.suppress(OSError):
        shutil.rmtree(path)


def _tree_size(path: Path) -> int:
    if not path.is_dir():
        return 0
    total = 0
    for child in path.rglob("*"):
        try:
            if child.is_file() and not child.is_symlink():
                total += child.stat().st_size
        except OSError:
            continue
    return total


def _check_engine_id(engine_id: str) -> str:
    if not isinstance(engine_id, str) or not _ENGINE_ID_RE.match(engine_id):
        raise LedgerError(f"引擎 id 非法：{engine_id!r}", code="E_SCHEMA")
    return engine_id


def _check_run_id(run_id: str) -> str:
    if not isinstance(run_id, str) or not _RUN_ID_RE.match(run_id):
        raise LedgerError(f"运行 id 非法：{run_id!r}", code="E_SCHEMA")
    return run_id


def validate_run(run: Any) -> dict[str, Any]:
    """Validate the fields the run center and the join depend on."""
    if not isinstance(run, dict):
        raise LedgerError("运行记录必须是对象")
    run_id = run.get("id")
    if not isinstance(run_id, str) or not _RUN_ID_RE.match(run_id):
        raise LedgerError("运行记录缺少合法 id")
    source = run.get("source")
    if source not in _SOURCES:
        raise LedgerError(f"运行 source 非法：{source!r}")
    state = run.get("state")
    if state not in _STATES:
        raise LedgerError(f"运行 state 非法：{state!r}")
    engine = run.get("engine")
    if not isinstance(engine, dict) or not isinstance(engine.get("id"), str):
        raise LedgerError("运行记录缺少 engine.id")
    _check_engine_id(engine["id"])
    if not isinstance(run.get("command"), list) or not all(
        isinstance(item, str) for item in run["command"]
    ):
        raise LedgerError("运行记录 command 必须是字符串数组")
    if not isinstance(run.get("startedAt"), str) or not run["startedAt"]:
        raise LedgerError("运行记录缺少 startedAt")
    counts = run.get("counts")
    if not isinstance(counts, dict):
        raise LedgerError("运行记录缺少 counts")
    for name in _COUNTERS:
        value = counts.get(name, 0)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise LedgerError(f"counts.{name} 必须是非负整数")
        counts[name] = value
    cases = run.get("cases")
    if not isinstance(cases, list):
        raise LedgerError("运行记录 cases 必须是数组")
    normalized_cases: list[dict[str, Any]] = []
    for case in cases:
        if not isinstance(case, dict) or not isinstance(case.get("key"), str):
            raise LedgerError("运行 cases 条目缺少 key")
        status = case.get("status", "unknown")
        if status not in _STATUSES:
            raise LedgerError(f"运行用例状态非法：{status!r}")
        normalized_cases.append(case)
    unmatched = run.get("unmatched", [])
    if not isinstance(unmatched, list):
        raise LedgerError("运行 unmatched 必须是数组")
    return {
        **run,
        "engine": {"id": engine["id"], **({"version": engine["version"]} if engine.get("version") else {})},
        "counts": counts,
        "cases": normalized_cases,
        "unmatched": unmatched,
    }
