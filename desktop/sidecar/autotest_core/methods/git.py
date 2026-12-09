"""Read-only Git methods."""

from __future__ import annotations

from typing import Any

from ..params import Params
from ..registry import ParamDoc, Registry
from ..services import git as git_service
from ..services.project import _resolve_dir


def register(registry: Registry) -> None:
    registry.method(
        "git.status",
        summary="当前项目（或指定目录）的 branch / HEAD / 工作区文件",
        positional=("path",),
        params=(ParamDoc("path", "string", False, "仓库或仓库内目录；缺省为当前项目"),),
    )(_status)


def _status(context: Any, params: Params) -> dict[str, Any]:
    raw_path = params.as_str("path", default=None)
    if raw_path:
        root = _resolve_dir(raw_path)
    elif context.project is not None:
        root = context.project.root
    else:
        layout = context.require_layout()
        root = layout.project_root
    return git_service.status(root)


__all__ = ["register"]
