"""Workspace lifecycle methods (``workspace.*``)."""

from __future__ import annotations

from typing import Any

from ..params import Params
from ..registry import ParamDoc, Registry
from ..services.semantic.model import ALL_KINDS


def register(registry: Registry) -> None:
    registry.method(
        "workspace.open",
        summary="为当前项目打开工作区：启动监听并后台构建语义基线",
    )(_open)

    registry.method(
        "workspace.status",
        summary="工作区阶段、版本、监听与计数",
    )(_status)

    registry.method(
        "workspace.refresh",
        summary="强制全量重建；失败保留旧数据",
        params=(ParamDoc("kinds", "string[]", False, "只重建指定 provider", None),),
    )(_refresh)

    registry.method(
        "workspace.close",
        summary="停止监听并清空语义缓存",
    )(_close)


def _open(context: Any, params: Params) -> dict[str, Any]:
    return context.require_workspace().open()


def _status(context: Any, params: Params) -> dict[str, Any]:
    return context.require_workspace().status()


def _refresh(context: Any, params: Params) -> dict[str, Any]:
    raw = params.as_str_list("kinds", default=None)
    kinds = [kind for kind in (raw or ALL_KINDS) if kind in ALL_KINDS] or list(ALL_KINDS)
    return context.require_workspace().refresh(kinds)


def _close(context: Any, params: Params) -> dict[str, Any]:
    context.require_workspace().close()
    return {"ok": True}


__all__ = ["register"]
