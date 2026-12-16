"""Run methods (``run.*``).

``run.start`` goes through the v2 execution service and returns immediately; the
run itself is persisted by the host ledger when ``run.finished`` arrives, so
history survives the engine clearing its own result directory.
"""

from __future__ import annotations

import base64
import mimetypes
from pathlib import Path
from typing import Any

from ..errors import FS_FAILED, RUN_NOT_FOUND, RpcError
from ..ledger.store import MAX_ATTACHMENT_BYTES, LedgerError
from ..params import Params
from ..registry import ParamDoc, Registry


def register(registry: Registry) -> None:
    registry.method(
        "run.start",
        summary="启动一次运行（v2 执行服务）；立即返回 runId",
        requires="runnable",
        params=(
            ParamDoc("targets", "string[]", False, "项目相对路径或 caseKey", []),
            ParamDoc("filters", "object", False, "引擎过滤条件（markers / keyword 等）", {}),
            ParamDoc("env", "string", False, "beta / alpha / prod"),
            ParamDoc("timeoutSec", "integer", False, "运行超时，1..7200 秒", 1800),
            ParamDoc("label", "string", False, "运行标签"),
        ),
    )(_start)

    registry.method(
        "run.status",
        summary="查询一次运行的状态（日志尾部默认不下发）",
        positional=("runId",),
        params=(
            ParamDoc("runId", "string", True, "run.start 返回的 id"),
            ParamDoc(
                "includeTail",
                "boolean",
                False,
                "同时返回最近 80 行日志与 logLines（默认 false，不读取日志）",
                False,
            ),
        ),
    )(_status)

    registry.method(
        "run.cancel",
        summary="取消一次运行（终止整棵进程树）",
        positional=("runId",),
        params=(ParamDoc("runId", "string", True, "run.start 返回的 id"),),
    )(_cancel)

    registry.method(
        "run.list",
        summary="运行账本：最近运行（引擎目录被清理也不丢）",
        params=(ParamDoc("limit", "integer", False, "最多返回条数", 20),),
    )(_list)

    registry.method(
        "run.import",
        summary="只读导入结果目录（当前仅 JUnit）：只写账本，不启动任何进程",
        params=(
            ParamDoc("dir", "string", True, "结果目录（项目相对或绝对）"),
            ParamDoc("format", "string", False, "固定 junit；缺省用清单配置", None),
            ParamDoc("label", "string", False, "运行标签"),
        ),
    )(_import)

    registry.method(
        "run.history",
        summary="运行历史（账本索引）",
        params=(ParamDoc("limit", "integer", False, "最多返回条数", 50),),
    )(_history)

    registry.method(
        "run.latest",
        summary="当前引擎最近一次运行",
    )(_latest)

    registry.method(
        "run.log",
        summary="读取一次运行的持久化日志尾部",
        positional=("runId",),
        params=(ParamDoc("runId", "string", True, "运行 id"),),
    )(_log)

    registry.method(
        "run.attachment",
        summary="按需读取附件：先查账本拷贝，再回落参照目录（≤16MB）",
        params=(
            ParamDoc("runId", "string", True, "运行 id"),
            ParamDoc("path", "string", True, "附件文件名"),
        ),
    )(_attachment)


def _start(context: Any, params: Params) -> dict[str, Any]:
    return context.runs_v2.start(
        {
            "targets": params.as_str_list("targets", default=[]) or [],
            "filters": params.as_dict("filters", default={}) or {},
            "env": params.as_str("env", default=None),
            "timeoutSec": params.as_int("timeoutSec", default=1800, minimum=1, maximum=7200) or 1800,
            "label": params.as_str("label", default="", allow_empty=True) or "运行",
        }
    )


def _status(context: Any, params: Params) -> dict[str, Any]:
    run_id = params.as_str("runId", required=True)
    assert run_id is not None
    return context.runs_v2.status(
        run_id, include_tail=bool(params.as_bool("includeTail", default=False))
    )


def _cancel(context: Any, params: Params) -> dict[str, Any]:
    run_id = params.as_str("runId", required=True)
    assert run_id is not None
    return context.runs_v2.cancel(run_id)


def _list(context: Any, params: Params) -> dict[str, Any]:
    limit = params.as_int("limit", default=20, minimum=1, maximum=200) or 20
    return context.runs_v2.recent(limit)


def _history(context: Any, params: Params) -> dict[str, Any]:
    limit = params.as_int("limit", default=50, minimum=1, maximum=200) or 50
    return context.runs_v2.history(limit)


def _latest(context: Any, params: Params) -> dict[str, Any]:
    return {"run": context.runs_v2.latest()}


def _import(context: Any, params: Params) -> dict[str, Any]:
    return context.runs_v2.import_run(
        {
            "dir": params.as_str("dir", required=True) or "",
            "format": params.as_str("format", default=None, choices=("junit",)),
            "label": params.as_str("label", default="", allow_empty=True) or "",
        }
    )


def _log(context: Any, params: Params) -> dict[str, Any]:
    run_id = params.as_str("runId", required=True)
    assert run_id is not None
    record = context.runs_v2.ledger.find(run_id)
    if record is None:
        raise RpcError(
            RUN_NOT_FOUND,
            "RUN_NOT_FOUND",
            {"code": "E_RUN_NOT_FOUND", "id": run_id},
        )
    engine_id = str((record.get("engine") or {}).get("id") or "")
    text = context.runs_v2.ledger.read_log(engine_id, run_id) if engine_id else None
    text = text or ""
    return {
        "runId": run_id,
        "text": text,
        "path": record.get("log"),
        "lines": len(text.splitlines()),
    }


def _attachment(context: Any, params: Params) -> dict[str, Any]:
    run_id = params.as_str("runId", required=True)
    assert run_id is not None
    name = params.as_str("path", required=True) or ""
    record = context.runs_v2.ledger.find(run_id)
    if record is None:
        raise RpcError(
            RUN_NOT_FOUND,
            "RUN_NOT_FOUND",
            {"code": "E_RUN_NOT_FOUND", "id": run_id},
        )
    engine_id = str((record.get("engine") or {}).get("id") or "")
    artifacts = record.get("artifacts") or {}
    try:
        if artifacts.get("mode") == "reference":
            data = _read_reference(artifacts.get("dir"), name)
        else:
            data = context.runs_v2.ledger.read_artifact(engine_id, run_id, name)
    except LedgerError as error:
        raise RpcError(
            FS_FAILED,
            "FS_FAILED",
            {
                "code": error.code,
                "stage": "attachment",
                "message": error.message,
            },
        ) from error
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return {
        "mime": mime,
        "base64": base64.b64encode(data).decode("ascii"),
    }


def _read_reference(raw_dir: Any, name: str) -> bytes:
    if not isinstance(raw_dir, str) or not raw_dir:
        raise LedgerError("运行没有记录参照目录", code="E_NOT_FOUND")
    base = Path(raw_dir).resolve()
    target = (base / name.replace("\\", "/").lstrip("/")).resolve()
    try:
        target.relative_to(base)
    except ValueError as error:
        raise LedgerError("附件路径越界", code="E_OUTSIDE_ROOT") from error
    try:
        size = target.stat().st_size
    except OSError as error:
        raise LedgerError(f"附件不存在：{name}", code="E_NOT_FOUND") from error
    if size > MAX_ATTACHMENT_BYTES:
        raise LedgerError("附件过大", code="E_TOO_LARGE")
    try:
        return target.read_bytes()
    except OSError as error:
        raise LedgerError(f"附件读取失败：{error}", code="E_IO") from error


__all__ = ["register"]
