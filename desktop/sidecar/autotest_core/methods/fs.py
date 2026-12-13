"""File service methods (``fs.*``).

Paths are validated by the project's :class:`PathPolicy`: a caller may pass an
explicit ``rootId``, or a project-relative path that the policy resolves to the
one root that contains it (doc DC4). The engine package is readable but never
writable.
"""

from __future__ import annotations

from typing import Any

from ..errors import EDIT_FAILED, FS_FAILED, PROJECT_NOT_FOUND, RpcError
from ..params import Params
from ..path_policy import PathError, PathPolicy, ResolvedPath
from ..registry import ParamDoc, Registry
from ..services.files import FileError


def register(registry: Registry) -> None:
    registry.method(
        "fs.stat",
        summary="文件/目录状态与内容版本（不读全文）",
        positional=("path",),
        params=(
            ParamDoc("rootId", "string", False, "根 id；缺省时按项目相对路径解析"),
            ParamDoc("path", "string", True, "相对路径"),
        ),
    )(_stat)

    registry.method(
        "fs.readText",
        summary="读取文本文件（UTF-8、去 BOM、换行归一为 LF、返回内容版本）",
        positional=("path",),
        params=(
            ParamDoc("rootId", "string", False, "根 id；缺省时按项目相对路径解析"),
            ParamDoc("path", "string", True, "相对路径"),
        ),
    )(_read_text)

    registry.method(
        "fs.list",
        summary="列出目录条目，可按 glob 过滤",
        params=(
            ParamDoc("rootId", "string", False, "根 id；缺省时按项目相对路径解析"),
            ParamDoc("path", "string", False, "相对路径", "."),
            ParamDoc("recursive", "boolean", False, "是否递归", False),
            ParamDoc("globs", "string[]", False, "相对路径 glob"),
            ParamDoc("limit", "integer", False, "最多条目数", 5000),
        ),
    )(_list)

    registry.method(
        "fs.writeText",
        summary="写入 LF 文本（仅 authoring 根；CAS + 原子写 + 恢复原换行与 BOM）",
        requires="trusted",
        params=(
            ParamDoc("rootId", "string", False, "根 id；缺省时按项目相对路径解析"),
            ParamDoc("path", "string", True, "相对路径"),
            ParamDoc("text", "string", True, "新内容（UTF-8、LF，允许为空）"),
            ParamDoc("expectedVersion", "string", False, "上一次读取的 version；不一致 → E_CONFLICT"),
            ParamDoc(
                "clearReadOnly",
                "boolean",
                False,
                "目标只读时先取消只读属性再写（用户点「去掉只读并重试」）",
                False,
            ),
        ),
    )(_write_text)


def _write_text(context: Any, params: Params) -> dict[str, Any]:
    project = context.project
    if project is None:
        raise RpcError(
            PROJECT_NOT_FOUND,
            "PROJECT_NOT_FOUND",
            {"code": "E_PROJECT_NOT_FOUND", "message": "尚未打开项目"},
        )
    root_id = params.as_str("rootId", default=None) or params.as_str("root", default=None)
    path = params.as_str("path", required=True) or ""
    text = params.as_str("text", required=True, allow_empty=True, max_len=2 * 1024 * 1024) or ""
    expected = params.as_str("expectedVersion", default=None)
    clear_read_only = params.as_bool("clearReadOnly", default=False) or False
    try:
        resolved = project.policy.resolve_write(root_id, path)
    except PathError as error:
        raise RpcError(EDIT_FAILED, "EDIT_FAILED", error.as_data()) from error
    # Snapshot the previous content *before* writing so ``edit.undo`` can
    # restore it; a failed snapshot must never fail the write itself.
    project_path = project.policy.project_relative(resolved.root_id, resolved.relative)
    project.backups.snapshot(project_path, resolved.path)
    payload = _call(
        lambda: project.files.write_text(
            resolved.root_id,
            resolved.relative,
            text,
            expected_version=expected,
            clear_read_only=clear_read_only,
        )
    )
    return {**payload, **_root_info(project.policy, resolved), "projectPath": project_path}


def _stat(context: Any, params: Params) -> dict[str, Any]:
    policy, resolved = _resolve(context, params)
    payload = _call(lambda: context.project.files.stat(resolved.root_id, resolved.relative))
    return {**payload, **_root_info(policy, resolved)}


def _read_text(context: Any, params: Params) -> dict[str, Any]:
    policy, resolved = _resolve(context, params)
    payload = _call(lambda: context.project.files.read_text(resolved.root_id, resolved.relative))
    return {**payload, **_root_info(policy, resolved)}


def _list(context: Any, params: Params) -> dict[str, Any]:
    policy, resolved = _resolve(context, params)
    recursive = params.as_bool("recursive", default=False) or False
    globs = params.as_str_list("globs", default=[]) or []
    limit = params.as_int("limit", default=5000, minimum=1, maximum=5000) or 5000
    payload = _call(
        lambda: context.project.files.list(
            resolved.root_id,
            resolved.relative,
            recursive=recursive,
            globs=globs,
            limit=limit,
        )
    )
    return {**payload, **_root_info(policy, resolved)}


def _resolve(context: Any, params: Params) -> tuple[PathPolicy, ResolvedPath]:
    project = context.project
    if project is None:
        raise RpcError(
            PROJECT_NOT_FOUND,
            "PROJECT_NOT_FOUND",
            {"code": "E_PROJECT_NOT_FOUND", "message": "尚未打开项目"},
        )
    root_id = params.as_str("rootId", default=None) or params.as_str("root", default=None)
    path = params.as_str("path", required=True) or ""
    try:
        return project.policy, project.policy.resolve(root_id, path)
    except PathError as error:
        raise RpcError(
            FS_FAILED,
            "FS_FAILED",
            error.as_data(),
        ) from error


def _root_info(policy: PathPolicy, resolved: ResolvedPath) -> dict[str, Any]:
    return {
        "rootId": resolved.root_id,
        "rootKind": resolved.kind,
        # 只用于「在外部编辑器打开」：桌面端把绝对路径交给系统默认程序。
        "absolutePath": str(resolved.path),
        "projectPath": policy.project_relative(resolved.root_id, resolved.relative)
        if resolved.origin == "project"
        else resolved.relative,
        "writable": policy.writable(resolved.root_id),
    }


def _call(operation: Any) -> dict[str, Any]:
    try:
        return operation()
    except FileError as error:
        raise RpcError(
            FS_FAILED,
            "FS_FAILED",
            {
                "code": error.code,
                "stage": error.stage,
                "message": str(error) or "文件操作失败",
                "detail": error.detail,
                # 结构化证据：前端按 readOnly / parentWritable / occupied 出按钮，
                # 不去解析中文文案（文案会改，按钮不该跟着改）。
                "evidence": error.evidence,
            },
        ) from error


__all__ = ["register"]
