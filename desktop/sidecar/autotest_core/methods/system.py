"""System methods: ping / doctor / diagnose / shutdown."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from .. import APP_NAME, PROTOCOL_VERSION, __version__
from ..engines.preflight import check_tools
from ..log import get_logger
from ..params import Params
from ..project import PROJECT_RELATIVE
from ..registry import Registry
from ..services.engine import run_version
from ..state import utc_now

logger = get_logger("methods.system")


def register(registry: Registry) -> None:
    registry.method(
        "ping",
        summary="健康检查；返回版本、进程与当前项目/引擎",
    )(_ping)

    registry.method(
        "doctor",
        summary="环境自检：项目、引擎、信任、工具链、Git、状态文件",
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

    check(
        "python",
        "ok" if sys.version_info >= (3, 11) else "error",
        "Python >= 3.11",
        sys.version.split()[0],
    )
    state_status, state_detail = _state_writable(context.state.path)
    check("state", state_status, "状态目录可写", state_detail)
    app_data_status, app_data_detail = _state_writable(context.registry_v2.path)
    check("appData", app_data_status, "应用数据目录可写", app_data_detail)

    workspace = context.workspace_v2
    if context.project is None:
        check("project", "warn", "尚未打开项目")
    else:
        check("project", "ok", "项目已打开", str(context.project.root))
        if context.project.v2 is None:
            check(
                "projectFile",
                "warn",
                f"缺少 {PROJECT_RELATIVE}（未配置或尚未生成）",
                str(context.project.root),
            )
        else:
            check("projectFile", "ok", "项目文件可读", str(context.project.v2.path))
        manifest = workspace.manifest if workspace is not None else None
        if manifest is None:
            check(
                "engine",
                "warn",
                "项目没有绑定引擎：按 L0/L1（命令 + 结果）打开",
                "在「引擎」页注册引擎并保存项目配置",
            )
        else:
            check(
                "engine",
                "ok",
                f"引擎 {manifest.id} {manifest.version}",
                str(manifest.root),
            )
            trust = (workspace.trust_state or {}) if workspace is not None else {}
            check(
                "trust",
                "ok" if trust.get("ok") else "error",
                "引擎已信任" if trust.get("ok") else "引擎未受信任",
                "；".join(trust.get("reasons") or []) or None,
            )
            for item in check_tools(manifest, project_root=context.project.root):
                check(
                    f"preflight:{item.name}",
                    "ok" if item.ok else "error",
                    item.message,
                    item.detail,
                )

    git_ok, git_version = run_version(["git", "--version"])
    check(
        "git",
        "ok" if git_ok else "warn",
        "git 可执行" if git_ok else "未找到 git",
        git_version,
    )

    if workspace is None:
        check("workspace", "warn", "工作区未打开")
    else:
        counts = workspace.index.counts()
        check(
            "workspace",
            "ok",
            "v2 工作区已打开",
            f"cases={counts.get('cases', 0)} data={counts.get('data', 0)}",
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
    workspace = context.workspace_v2
    return {
        "ping": context.ping(),
        "environment": context.environment(),
        "state": context.state.describe(),
        "registry": {
            "schemaVersion": 2,
            "path": str(context.registry_v2.path),
            "engines": [entry.describe() for entry in context.registry_v2.list()],
        },
        "trust": context.trust_v2.describe(),
        "project": context.project.to_dict() if context.project is not None else None,
        "engine": context.engine_summary(),
        "workspace": workspace.status() if workspace is not None else None,
        "runs": context.runs_v2.recent(5),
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
