"""Project methods."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..errors import PROJECT_INVALID, RpcError
from ..params import Params
from ..registry import ParamDoc, Registry
from ..services import project as project_service


def register(registry: Registry) -> None:
    registry.method(
        "project.open",
        summary="打开项目并发现 engine 目录",
        positional=("path",),
        params=(
            ParamDoc("path", "string", True, "项目根目录"),
            ParamDoc("save", "boolean", False, "是否写入最近项目", True),
            ParamDoc("engineRoot", "string", False, "显式指定 engine 目录"),
        ),
    )(_open)

    registry.method(
        "project.info",
        summary="当前项目与 engine 布局",
    )(_info)

    registry.method(
        "project.validate",
        summary="校验项目目录、engine、脚本与解释器",
        positional=("path",),
        params=(ParamDoc("path", "string", False, "待校验项目；缺省为当前项目"),),
    )(_validate)

    registry.method(
        "project.close",
        summary="关闭当前项目并清空 current 状态",
    )(_close)

    registry.method(
        "project.recent",
        summary="最近打开的项目列表",
    )(_recent)


def _open(context: Any, params: Params) -> dict[str, Any]:
    raw_path = params.as_str("path", required=True)
    assert raw_path is not None
    save = params.as_bool("save", default=True)
    if save is None:
        save = True
    engine_raw = params.as_str("engineRoot", default=None)
    explicit_engine: Path | None = context.explicit_engine
    if engine_raw:
        explicit_engine = Path(engine_raw).expanduser()
        if not explicit_engine.is_dir():
            raise RpcError(
                PROJECT_INVALID,
                "PROJECT_INVALID",
                {"code": "E_PROJECT_INVALID", "path": str(explicit_engine), "message": "engineRoot 不是目录"},
            )
    project = project_service.open_project(
        context,
        raw_path,
        save=bool(save),
        explicit_engine=explicit_engine,
    )
    return {"schemaVersion": 1, "project": project.to_dict()}


def _info(context: Any, params: Params) -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "project": context.project.to_dict() if context.project is not None else None,
        "layout": context.layout.info() if context.layout is not None else None,
        "state": context.state.describe(),
    }


def _validate(context: Any, params: Params) -> dict[str, Any]:
    raw_path = params.as_str("path", default=None)
    return project_service.validate_project(context, raw_path)


def _close(context: Any, params: Params) -> dict[str, Any]:
    project_service.close_project(context)
    return {"ok": True}


def _recent(context: Any, params: Params) -> dict[str, Any]:
    return {
        "recent": context.state.recent(),
        "current": context.state.current_path(),
    }


__all__ = ["register"]
