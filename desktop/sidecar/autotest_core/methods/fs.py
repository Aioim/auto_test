"""Read-only file service methods (``fs.*``)."""

from __future__ import annotations

from typing import Any

from ..errors import fs_failure
from ..params import Params
from ..registry import ParamDoc, Registry
from ..services.files import FileError


def register(registry: Registry) -> None:
    registry.method(
        "fs.stat",
        summary="文件/目录状态与内容版本（不读全文）",
        positional=("root", "path"),
        params=(
            ParamDoc("root", "string", False, "engine / project", "engine"),
            ParamDoc("path", "string", True, "根目录相对 POSIX 路径"),
        ),
    )(_stat)

    registry.method(
        "fs.readText",
        summary="读取文本文件（UTF-8、去 BOM、返回内容版本）",
        positional=("root", "path"),
        params=(
            ParamDoc("root", "string", False, "engine / project", "engine"),
            ParamDoc("path", "string", True, "根目录相对 POSIX 路径"),
        ),
    )(_read_text)

    registry.method(
        "fs.list",
        summary="列出目录条目，可按 glob 过滤",
        positional=("root", "path"),
        params=(
            ParamDoc("root", "string", False, "engine / project", "engine"),
            ParamDoc("path", "string", False, "相对路径", "."),
            ParamDoc("recursive", "boolean", False, "是否递归", False),
            ParamDoc("globs", "string[]", False, "相对路径 glob"),
            ParamDoc("limit", "integer", False, "最多条目数", 5000),
        ),
    )(_list)


def _stat(context: Any, params: Params) -> dict[str, Any]:
    service = context.require_workspace().files()
    root = params.as_str("root", default="engine") or "engine"
    path = params.as_str("path", required=True) or ""
    return _call(lambda: service.stat(root, path))


def _read_text(context: Any, params: Params) -> dict[str, Any]:
    service = context.require_workspace().files()
    root = params.as_str("root", default="engine") or "engine"
    path = params.as_str("path", required=True) or ""
    return _call(lambda: service.read_text(root, path))


def _list(context: Any, params: Params) -> dict[str, Any]:
    service = context.require_workspace().files()
    root = params.as_str("root", default="engine") or "engine"
    path = params.as_str("path", default=".", allow_empty=True) or "."
    recursive = params.as_bool("recursive", default=False) or False
    globs = params.as_str_list("globs", default=[]) or []
    limit = params.as_int("limit", default=5000, minimum=1, maximum=5000) or 5000
    return _call(
        lambda: service.list(
            root,
            path,
            recursive=recursive,
            globs=globs,
            limit=limit,
        )
    )


def _call(operation: Any) -> dict[str, Any]:
    try:
        return operation()
    except FileError as error:
        raise fs_failure(error) from error


__all__ = ["register"]
