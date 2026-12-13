"""Read-only Git methods."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..errors import FS_FAILED, PROJECT_NOT_FOUND, RpcError
from ..params import Params
from ..path_policy import PathError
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

    registry.method(
        "git.diff",
        summary="工作区差分（可选单文件），用于冲突对比与提交前预览",
        params=(
            ParamDoc("path", "string", False, "项目相对路径；缺省为整个仓库"),
            ParamDoc("rootId", "string", False, "根 id；缺省按项目相对路径解析"),
        ),
    )(_diff)


def _require_project(context: Any) -> Any:
    project = context.project
    if project is None:
        raise RpcError(
            PROJECT_NOT_FOUND,
            "PROJECT_NOT_FOUND",
            {"code": "E_PROJECT_NOT_FOUND", "message": "尚未打开项目"},
        )
    return project


def _status(context: Any, params: Params) -> dict[str, Any]:
    raw_path = params.as_str("path", default=None)
    project = _require_project(context)
    if not raw_path:
        return git_service.status(project.root)
    root = _resolve_dir(raw_path)
    # Only the open project (or a directory inside it) may be inspected:
    # otherwise ``git.status`` is a "list any directory" primitive.
    try:
        root.relative_to(project.root.resolve())
    except (OSError, ValueError) as exc:
        raise RpcError(
            FS_FAILED,
            "FS_FAILED",
            {
                "code": "E_OUTSIDE_ROOT",
                "stage": "git",
                "message": "只能查看项目内的目录",
                "detail": raw_path,
            },
        ) from exc
    return git_service.status(root)


def _diff(context: Any, params: Params) -> dict[str, Any]:
    project = _require_project(context)
    root = project.root
    raw_path = params.as_str("path", default=None)
    if not raw_path:
        return git_service.diff(root, None)
    try:
        resolved = project.policy.resolve(params.as_str("rootId", default=None), raw_path)
    except PathError as error:
        raise RpcError(FS_FAILED, "FS_FAILED", error.as_data()) from error
    status = git_service.status(root)
    if not status.get("available"):
        return git_service.diff(root, None)
    try:
        repo_relative = resolved.path.relative_to(Path(str(status["root"])).resolve()).as_posix()
    except (ValueError, OSError):
        repo_relative = None
    return git_service.diff(root, repo_relative)


__all__ = ["register"]
