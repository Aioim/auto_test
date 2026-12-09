"""Test-run methods."""

from __future__ import annotations

import base64
import mimetypes
from pathlib import Path
from typing import Any

from ..errors import FS_FAILED, RpcError
from ..params import Params
from ..registry import ParamDoc, Registry

MAX_ATTACHMENT_BYTES = 16 * 1024 * 1024


def register(registry: Registry) -> None:
    registry.method(
        "run.start",
        summary="启动一次 pytest 运行；立即返回 jobId，日志走 run.* 事件",
        params=(
            ParamDoc("targets", "string[]", False, "engine 内的相对路径", ["tests"]),
            ParamDoc("markers", "string", False, "pytest -m 表达式"),
            ParamDoc("keyword", "string", False, "pytest -k 表达式"),
            ParamDoc("env", "string", False, "beta / alpha / prod"),
            ParamDoc("extraArgs", "string[]", False, "追加的 pytest 参数（以 - 开头）"),
            ParamDoc("timeoutSec", "integer", False, "运行超时，1..7200 秒", 1800),
            ParamDoc("label", "string", False, "运行标签"),
        ),
    )(_start)

    registry.method(
        "run.status",
        summary="查询一次运行的状态与日志尾部",
        positional=("jobId",),
        params=(ParamDoc("jobId", "string", True, "run.start 返回的 id"),),
    )(_status)

    registry.method(
        "run.cancel",
        summary="取消一次运行（终止整棵进程树）",
        positional=("jobId",),
        params=(ParamDoc("jobId", "string", True, "run.start 返回的 id"),),
    )(_cancel)

    registry.method(
        "run.list",
        summary="最近运行列表",
        params=(ParamDoc("limit", "integer", False, "最多返回条数", 20),),
    )(_list)

    registry.method(
        "run.attachment",
        summary="按需读取 Allure 附件（限制在结果目录内，最大 16MB）",
        positional=("dir", "source"),
        params=(
            ParamDoc("dir", "string", True, "结果目录（engine 相对或绝对）"),
            ParamDoc("source", "string", True, "Allure result 中的附件文件名"),
        ),
    )(_attachment)


def _start(context: Any, params: Params) -> dict[str, Any]:
    return context.jobs.start(params)


def _status(context: Any, params: Params) -> dict[str, Any]:
    job_id = params.as_str("jobId", required=True)
    assert job_id is not None
    return context.jobs.status(job_id)


def _cancel(context: Any, params: Params) -> dict[str, Any]:
    job_id = params.as_str("jobId", required=True)
    assert job_id is not None
    return context.jobs.cancel(job_id)


def _list(context: Any, params: Params) -> dict[str, Any]:
    limit = params.as_int("limit", default=20, minimum=1, maximum=100) or 20
    return context.jobs.list(limit=limit)


def _attachment(context: Any, params: Params) -> dict[str, Any]:
    layout = context.require_layout()
    raw_dir = params.as_str("dir", required=True) or ""
    source = params.as_str("source", required=True) or ""
    source_path = Path(source)
    if source_path.is_absolute() or len(source_path.parts) != 1 or ".." in source_path.parts:
        raise _attachment_error("E_OUTSIDE_ROOT", "附件名非法", source)

    results_root = (layout.engine_root / "output" / "allure-results").resolve()
    raw_base = Path(raw_dir)
    candidates = (
        [raw_base] if raw_base.is_absolute() else [layout.project_root / raw_base, layout.engine_root / raw_base]
    )
    base = None
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        try:
            resolved.relative_to(results_root)
        except ValueError:
            continue
        if resolved.is_dir():
            base = resolved
            break
    if base is None:
        raise _attachment_error("E_OUTSIDE_ROOT", "附件目录不在 Allure 结果目录内", raw_dir)

    candidate = (base / source).resolve()
    try:
        candidate.relative_to(base)
    except ValueError as exc:
        raise _attachment_error("E_OUTSIDE_ROOT", "附件路径越出结果目录", source) from exc
    if not candidate.is_file():
        raise _attachment_error("E_NOT_FOUND", "附件不存在", source)
    size = candidate.stat().st_size
    if size > MAX_ATTACHMENT_BYTES:
        raise _attachment_error("E_TOO_LARGE", "附件超过 16MB 预览上限", str(size))
    try:
        raw = candidate.read_bytes()
    except OSError as exc:
        raise _attachment_error("E_IO", "附件读取失败", str(exc)) from exc
    mime = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
    return {"mime": mime, "base64": base64.b64encode(raw).decode("ascii")}


def _attachment_error(code: str, message: str, detail: str | None) -> RpcError:
    return RpcError(
        FS_FAILED,
        "FS_FAILED",
        {"code": code, "stage": "attachment", "message": message, "detail": detail},
    )


__all__ = ["register"]
