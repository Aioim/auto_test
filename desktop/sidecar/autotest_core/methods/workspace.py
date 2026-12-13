"""Workspace methods (``workspace.*``): lifecycle and v2 native payloads.

The sidecar no longer projects the v2 index into a v1 UI shape: ``workspace.open``
publishes the workspace facts, ``workspace.git`` passes the host Git snapshot
through, ``workspace.runs`` serves the ledger index, and ``workspace.delta`` /
``workspace.refresh`` answer ``{versions, changed}``. The React layer owns any
display mapping. Cases and data are read through ``workspace.get``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..errors import UNSUPPORTED, WORKSPACE_FAILED, RpcError
from ..params import Params
from ..registry import ParamDoc, Registry
from ..services import git as git_service
from ..workspace.index import ALL_KINDS
from ..workspace.service import WorkspaceError

KINDS = ("cases", "data")


def register(registry: Registry) -> None:
    registry.method(
        "workspace.open",
        summary="为当前项目打开工作区：发布能力、版本与引擎事实",
    )(_open)

    registry.method(
        "workspace.status",
        summary="工作区阶段、版本、监听、引擎实例与计数",
    )(_status)

    registry.method(
        "workspace.refresh",
        summary="强制重建指定语义域；返回刷新前后的 delta",
        params=(ParamDoc("kinds", "string[]", False, "只重建指定域（cases/data）", None),),
    )(_refresh)

    registry.method(
        "workspace.close",
        summary="停止监听、关闭适配器并清空语义缓存",
    )(_close)

    registry.method(
        "workspace.git",
        summary="宿主 Git 快照透传（分支/HEAD/变更文件）",
    )(_git)

    registry.method(
        "workspace.runs",
        summary="运行账本索引（run center 文档）；since 命中返回 unchanged",
        params=(
            ParamDoc("since", "string", False, "上一份 runs version"),
            ParamDoc("limit", "integer", False, "最多返回条数", 50),
        ),
    )(_runs)

    registry.method(
        "workspace.data.rows",
        summary="按 group 懒加载参数行（data 投影不携带 rows）",
        params=(
            ParamDoc("ids", "string[]", True, "group id 列表，最多 100 条"),
            ParamDoc("offset", "integer", False, "起始行，默认 0", 0),
            ParamDoc("limit", "integer", False, "单组最多行数（≤1000），默认 200", 200),
        ),
    )(_data_rows)

    registry.method(
        "workspace.delta",
        summary="按 since 版本返回变化的语义域（补漏/重连用）",
        positional=("since",),
        params=(ParamDoc("since", "object", False, "各域 version 映射"),),
    )(_delta)

    registry.method(
        "workspace.get",
        summary="v2 瘦投影：cases/data 的单位，since 命中返回 unchanged",
        params=(
            ParamDoc("kind", "string", True, "cases / data"),
            ParamDoc("since", "string", False, "上一份投影的 version"),
        ),
    )(_get)

    registry.method(
        "workspace.unit",
        summary="v2 单位详情：完整 payload（resultKeys / runTarget 等）",
        positional=("uri",),
        params=(ParamDoc("uri", "string", True, "单位 uri"),),
    )(_unit)

    registry.method(
        "workspace.diagnostics",
        summary="v2 分析诊断（编辑器波浪线）",
    )(_diagnostics)


def _require_v2(context: Any) -> Any:
    if context.workspace_v2 is None:
        raise RpcError(
            UNSUPPORTED,
            "UNSUPPORTED",
            {
                "code": "E_UNSUPPORTED",
                "stage": "workspace",
                "message": "当前项目不是 v2 工作区",
            },
        )
    return context.workspace_v2


def _open(context: Any, params: Params) -> dict[str, Any]:
    return _require_v2(context).open()


def _status(context: Any, params: Params) -> dict[str, Any]:
    service = _require_v2(context)
    payload = service.status()
    analyzer = getattr(context, "analyzer_v2", None)
    if analyzer is not None:
        payload["analyzer"] = analyzer.status()
    watcher = getattr(context, "watcher_v2", None)
    if watcher is not None:
        payload["watch"] = watcher.status()
    payload["diagnostics"] = len(service.diagnostics()["items"])
    manifest = service.manifest
    engine_id = manifest.id if manifest is not None else None
    payload["ledger"] = context.runs_v2.ledger.stats(engine_id)
    return payload


def _refresh(context: Any, params: Params) -> dict[str, Any]:
    raw = params.as_str_list("kinds", default=None)
    service = _require_v2(context)
    # No list (or an empty one) means "every analysis kind". An explicit list is
    # filtered, so a caller that only asks for host-side domains (git/runs)
    # rebuilds nothing — otherwise ``service.refresh([])`` would clear *all*
    # kinds, because an empty selection means "everything" there.
    kinds = (
        list(KINDS)
        if not raw
        else [kind for kind in raw if kind in KINDS]
    )
    # Versions *before* the rebuild: ``index.clear`` bumps the revision, so a
    # kind that was actually rebuilt always shows up in ``changed``.
    before = {kind: service.index.version(kind) for kind in ALL_KINDS}
    if kinds:
        service.refresh(kinds)
        analyzer = getattr(context, "analyzer_v2", None)
        if analyzer is not None:
            analyzer.reset_loaded()
        for kind in kinds:
            service.ensure_loaded(kind)
    return service.delta(before, reason="refresh", kinds=kinds)


def _close(context: Any, params: Params) -> dict[str, Any]:
    analyzer = getattr(context, "analyzer_v2", None)
    if analyzer is not None:
        analyzer.close()
        context.analyzer_v2 = None
    _require_v2(context).close()
    return {"ok": True}


def _git(context: Any, params: Params) -> dict[str, Any]:
    """Pass the host's read-only Git snapshot through untouched."""
    service = _require_v2(context)
    return git_service.status(Path(service.root))


def _runs(context: Any, params: Params) -> dict[str, Any]:
    since = params.as_str("since", default=None)
    limit = params.as_int("limit", default=50, minimum=1, maximum=200) or 50
    _require_v2(context)
    return context.runs_v2.index(limit=limit, since=since)


def _data_rows(context: Any, params: Params) -> dict[str, Any]:
    ids = params.as_str_list("ids", required=True, max_items=100, item_max_len=1024) or []
    offset = params.as_int("offset", default=0, minimum=0) or 0
    limit = params.as_int("limit", default=200, minimum=1, maximum=1000) or 200
    service = _require_v2(context)
    try:
        raw = service.rows(
            [{"id": item, "offset": offset, "limit": limit} for item in ids]
        )
    except WorkspaceError as exc:
        raise RpcError(WORKSPACE_FAILED, "WORKSPACE_FAILED", exc.as_data()) from exc
    groups: dict[str, list[dict[str, Any]]] = {}
    for group_id, entry in (raw.get("groups") or {}).items():
        if not isinstance(entry, dict):
            continue
        columns = [
            str(column.get("name"))
            for column in entry.get("columns") or []
            if isinstance(column, dict) and column.get("name")
        ]
        rows = []
        for row in entry.get("rows") or []:
            if isinstance(row, dict):
                rows.append(row)
            elif isinstance(row, list):
                rows.append(
                    {
                        column: row[index] if index < len(row) else None
                        for index, column in enumerate(columns)
                    }
                )
        groups[str(group_id)] = rows
    return {
        "version": service.index.version("data"),
        "groups": groups,
    }


def _delta(context: Any, params: Params) -> dict[str, Any]:
    raw = params.as_dict("since", default={}) or {}
    since: dict[str, str | None] = {
        key: value
        for key, value in raw.items()
        if key in KINDS and isinstance(value, str) and value
    }
    return _require_v2(context).delta(since, reason="sync")


def _get(context: Any, params: Params) -> dict[str, Any]:
    kind = params.as_str("kind", required=True, choices=KINDS) or "cases"
    since = params.as_str("since", default=None)
    try:
        return _require_v2(context).get(kind, since)
    except WorkspaceError as exc:
        raise RpcError(WORKSPACE_FAILED, "WORKSPACE_FAILED", exc.as_data()) from exc


def _unit(context: Any, params: Params) -> dict[str, Any]:
    uri = params.as_str("uri", required=True) or ""
    try:
        return _require_v2(context).unit(uri)
    except WorkspaceError as exc:
        raise RpcError(WORKSPACE_FAILED, "WORKSPACE_FAILED", exc.as_data()) from exc


def _diagnostics(context: Any, params: Params) -> dict[str, Any]:
    return _require_v2(context).diagnostics()


__all__ = ["KINDS", "register"]
