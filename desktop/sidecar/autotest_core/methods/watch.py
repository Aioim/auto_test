"""Watcher control methods (``watch.*``)."""

from __future__ import annotations

from typing import Any

from ..errors import WORKSPACE_FAILED, RpcError
from ..params import Params
from ..registry import Registry


def register(registry: Registry) -> None:
    registry.method(
        "watch.start",
        summary="启动文件监听（工作区打开后默认已启动）",
    )(_start)

    registry.method(
        "watch.stop",
        summary="停止文件监听；缓存与投影保持可读",
    )(_stop)

    registry.method(
        "watch.status",
        summary="监听根、轮询参数与待处理事件数",
    )(_status)


def _start(context: Any, params: Params) -> dict[str, Any]:
    watcher = context.watcher_v2
    if watcher is None:
        raise RpcError(
            WORKSPACE_FAILED,
            "WORKSPACE_FAILED",
            {
                "code": "E_NO_PROVIDER",
                "stage": "resolve",
                "message": "工作区尚未打开",
                "detail": None,
            },
        )
    watcher.start()
    return watcher.status()


def _stop(context: Any, params: Params) -> dict[str, Any]:
    watcher = context.watcher_v2
    if watcher is None:
        return {"watching": False}
    watcher.stop()
    return watcher.status()


def _status(context: Any, params: Params) -> dict[str, Any]:
    watcher = context.watcher_v2
    if watcher is None:
        return {"watching": False}
    return watcher.status()


__all__ = ["register"]
