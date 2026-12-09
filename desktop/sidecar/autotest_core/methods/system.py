"""System methods: ping / doctor / diagnose / shutdown."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from .. import APP_NAME, PROTOCOL_VERSION, __version__
from ..log import get_logger
from ..params import Params
from ..registry import Registry
from ..services.engine import SEMANTIC_WORKER, run_version
from ..state import utc_now

logger = get_logger("methods.system")


def register(registry: Registry) -> None:
    registry.method(
        "ping",
        summary="健康检查；返回版本、进程与当前项目",
    )(_ping)

    registry.method(
        "doctor",
        summary="环境自检：engine、Python、pytest、Git、状态文件",
    )(_doctor)

    registry.method(
        "diagnose",
        summary="返回诊断快照（已脱敏），用于排查桌面端问题",
    )(_diagnose)

    registry.method(
        "shutdown",
        summary="优雅退出；先写响应，再停止读取 stdin 并清理子进程",
    )(_shutdown)


def _ping(context: Any, params: Params) -> dict[str, Any]:
    return context.ping()


def _doctor(context: Any, params: Params) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def check(
        name: str,
        status: str,
        message: str,
        detail: str | None = None,
    ) -> None:
        checks.append(
            {
                "name": name,
                "status": status,
                "message": message,
                **({"detail": detail} if detail else {}),
            }
        )

    check("python", "ok" if sys.version_info >= (3, 11) else "error", "Python >= 3.11", sys.version.split()[0])
    state_status, state_detail = _state_writable(context.state.path)
    check("state", state_status, "状态目录可写", state_detail)

    if context.project is None:
        check("project", "warn", "尚未打开项目")
    else:
        check("project", "ok", "项目已打开", str(context.project.root))
        layout = context.layout
        if layout is None:
            check(
                "engine",
                "error",
                "项目没有可用的 engine",
                "需要 engine/pyproject.toml + tests/，或设置 AUTOTEST_ENGINE_ROOT",
            )
        else:
            check("engine", "ok", "engine 目录可用", str(layout.engine_root))
            check(
                "semanticWorker",
                "ok" if layout.has_script(SEMANTIC_WORKER) else "error",
                "语义 worker 存在" if layout.has_script(SEMANTIC_WORKER) else "缺少语义 worker",
                str(layout.script(SEMANTIC_WORKER)),
            )
            ok, version = run_version([str(layout.python), "--version"])
            check("enginePython", "ok" if ok else "error", "engine Python 可执行", version)
            pytest_ok, pytest_version = run_version([str(layout.python), "-m", "pytest", "--version"])
            check(
                "pytest",
                "ok" if pytest_ok else "warn",
                "pytest 可执行" if pytest_ok else "pytest 不可执行",
                pytest_version,
            )

    git_ok, git_version = run_version(["git", "--version"])
    check("git", "ok" if git_ok else "warn", "git 可执行" if git_ok else "未找到 git", git_version)

    workspace = context.workspace.status()
    check(
        "workspace",
        "ok" if workspace.get("phase") == "ready" else "warn",
        f"工作区阶段：{workspace.get('phase')}",
        ",".join(workspace.get("builtKinds") or []) or None,
    )

    return {
        "ok": not any(item["status"] == "error" for item in checks),
        "app": APP_NAME,
        "appVersion": __version__,
        "protocolVersion": PROTOCOL_VERSION,
        "checks": checks,
        "generatedAt": utc_now(),
    }


def _diagnose(context: Any, params: Params) -> dict[str, Any]:
    return {
        "ping": context.ping(),
        "environment": context.environment(),
        "state": context.state.describe(),
        "project": context.project.to_dict() if context.project is not None else None,
        "layout": context.layout.info() if context.layout is not None else None,
        "workspace": context.workspace.status(),
        "jobs": context.jobs.list(limit=5),
        "generatedAt": utc_now(),
    }


def _shutdown(context: Any, params: Params) -> dict[str, Any]:
    context.shutdown.set()
    logger.info("shutdown requested")
    return {"ok": True, "pid": os.getpid()}


def _state_writable(path: Path) -> tuple[str, str | None]:
    """Check the parent directory without creating files during ``doctor``."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return "error", str(exc)
    if not os.access(path.parent, os.W_OK):
        return "error", f"目录不可写：{path.parent}"
    return "ok", str(path)


__all__ = ["register"]
