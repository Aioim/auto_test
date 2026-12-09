"""Project opening and validation.

A "project" is a directory the user picked. The engine is discovered inside
it (``<root>/engine``) or the root itself may be the engine. Nothing is
written into the project; only the tiny sidecar state file remembers the path.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..errors import PROJECT_INVALID, PROJECT_NOT_FOUND, RpcError, app_error
from ..log import get_logger
from ..state import utc_now
from . import git as git_service
from .engine import SEMANTIC_WORKER, EngineLayout, detect_layout, run_version

if TYPE_CHECKING:
    from ..context import Context

logger = get_logger("project")


@dataclass
class Project:
    id: str
    name: str
    root: Path
    engine_root: Path | None
    python: str | None
    git: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
    opened_at: str = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "root": str(self.root),
            "engineRoot": str(self.engine_root) if self.engine_root is not None else None,
            "python": self.python,
            "healthy": self.engine_root is not None,
            "git": self.git,
            "warnings": self.warnings,
            "openedAt": self.opened_at,
        }


def project_id(root: Path) -> str:
    basis = os.path.normcase(str(root.resolve())).encode("utf-8")
    return hashlib.sha256(basis).hexdigest()[:12]


def _repo_hint() -> Path | None:
    """Best-effort workspace root for project roots stored as ``"."``.

    Mirrors the Tauri ``path_inspect::resolve_base`` rule: explicit env wins,
    then the nearest ancestor that contains ``engine/``. Packaged layouts put
    the engine under the resource directory, which this walk also finds.
    """
    if raw := os.environ.get("AUTOTEST_REPO_ROOT"):
        candidate = Path(raw).expanduser()
        if candidate.is_dir():
            return candidate.resolve()
    starts = [Path(__file__).resolve(), Path.cwd().resolve()]
    for start in starts:
        for parent in start.parents:
            if (parent / "engine" / "pyproject.toml").is_file() or (parent / "engine" / "tests").is_dir():
                return parent
    return None


def _resolve_dir(raw: str) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise RpcError(
            PROJECT_INVALID,
            "PROJECT_INVALID",
            {"code": "E_PROJECT_INVALID", "message": "path 不能为空"},
        )
    expanded = Path(os.path.expandvars(raw)).expanduser()
    if not expanded.is_absolute():
        base = _repo_hint() or Path.cwd()
        expanded = base / expanded
    try:
        root = expanded.resolve()
    except OSError as exc:
        raise RpcError(
            PROJECT_NOT_FOUND,
            "PROJECT_NOT_FOUND",
            {"code": "E_PROJECT_NOT_FOUND", "path": str(expanded), "detail": str(exc)},
        ) from exc
    if not root.exists():
        raise RpcError(
            PROJECT_NOT_FOUND,
            "PROJECT_NOT_FOUND",
            {"code": "E_PROJECT_NOT_FOUND", "path": str(root)},
        )
    if not root.is_dir():
        raise RpcError(
            PROJECT_INVALID,
            "PROJECT_INVALID",
            {"code": "E_PROJECT_INVALID", "path": str(root), "message": "路径不是目录"},
        )
    return root


def open_project(
    context: Context,
    raw_path: str,
    *,
    save: bool = True,
    explicit_engine: Path | None = None,
) -> Project:
    root = _resolve_dir(raw_path)
    layout, warnings = detect_layout(root, explicit_engine=explicit_engine)
    git = _git_for(root, layout)
    if layout is not None and not layout.has_script(SEMANTIC_WORKER):
        warnings.append("engine 缺少 scripts/semantic_worker.py，实时数据不可用")

    state_warning = context.state.warning
    if state_warning:
        warnings.append(state_warning)

    project = Project(
        id=project_id(root),
        name=root.name or str(root),
        root=root,
        engine_root=layout.engine_root if layout is not None else None,
        python=layout.python if layout is not None else None,
        git=git,
        warnings=_dedupe(warnings),
    )
    context.set_project(project, layout)
    if save:
        context.state.remember_project(root, project.name)
    logger.info(
        "project opened",
        extra={
            "root": str(root),
            "engineRoot": str(project.engine_root) if project.engine_root else None,
            "git": bool(git.get("available")),
        },
    )
    return project


def open_saved_project(context: Context) -> str | None:
    """Reopen the last project on startup; never fail server startup."""
    raw = context.state.current_path()
    if not raw:
        return None
    try:
        open_project(context, raw, save=False, explicit_engine=context.explicit_engine)
    except RpcError as error:
        logger.warning(
            "saved project could not be reopened",
            extra={"path": raw, "detail": error.message},
        )
        return f"上次的项目无法打开：{raw}（{error.message}）"
    return None


def validate_project(context: Context, raw_path: str | None = None) -> dict[str, Any]:
    if raw_path:
        root = _resolve_dir(raw_path)
    elif context.project is not None:
        root = context.project.root
    else:
        raise RpcError(
            PROJECT_NOT_FOUND,
            "PROJECT_NOT_FOUND",
            {"code": "E_PROJECT_NOT_FOUND", "message": "尚未打开项目"},
        )

    layout, warnings = detect_layout(root)
    python = layout.python if layout is not None else None
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, message: str, detail: str | None = None) -> None:
        checks.append(
            {
                "name": name,
                "status": "ok" if ok else "error",
                "message": message,
                **({"detail": detail} if detail else {}),
            }
        )

    check("root", root.is_dir(), "项目目录存在", str(root))
    check("engine", layout is not None, "找到 engine 目录", str(layout.engine_root) if layout else None)
    if layout is not None:
        check(
            "semanticWorker",
            layout.has_script(SEMANTIC_WORKER),
            "语义 worker 可执行",
            str(layout.script(SEMANTIC_WORKER)),
        )
        check("tests", (layout.engine_root / "tests").is_dir(), "tests/ 存在")
        check("testData", (layout.engine_root / "test_data").is_dir(), "test_data/ 存在")
        ok, version = run_version([str(layout.python), "--version"])
        check("python", ok, "Python 可执行", version)

    git = git_service.status(root)
    check(
        "git",
        bool(git.get("available")),
        "Git 仓库可读" if git.get("available") else "不是 Git 仓库（不阻断）",
        git.get("reason") if not git.get("available") else None,
    )
    return {
        "valid": all(item["status"] == "ok" for item in checks if item["name"] not in ("git",)),
        "root": str(root),
        "engineRoot": str(layout.engine_root) if layout is not None else None,
        "python": python,
        "checks": checks,
        "warnings": _dedupe(warnings),
        "git": git,
    }


def close_project(context: Context) -> None:
    context.set_project(None, None)
    context.state.clear_current()
    logger.info("project closed")


def _git_for(root: Path, layout: EngineLayout | None) -> dict[str, Any]:
    status = git_service.status(root)
    if status.get("available"):
        return status
    if layout is not None:
        engine_status = git_service.status(layout.engine_root)
        if engine_status.get("available"):
            return engine_status
    return status


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def open_or_error(context: Context, raw_path: str | None) -> Project:
    """Open ``raw_path`` or require an already open project."""
    if raw_path:
        return open_project(context, raw_path)
    if context.project is not None:
        return context.project
    raise app_error(
        "E_PROJECT_NOT_FOUND",
        "尚未打开项目",
        stage="resolve",
        detail="先调用 project.open",
        rpc_code=PROJECT_NOT_FOUND,
    )
