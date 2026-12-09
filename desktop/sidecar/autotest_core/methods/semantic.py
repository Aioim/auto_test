"""Semantic projection methods (``semantic.*``)."""

from __future__ import annotations

from typing import Any

from ..params import Params
from ..registry import ParamDoc, Registry

PROJECTIONS = ("cases", "data", "git", "runs")


def register(registry: Registry) -> None:
    registry.method(
        "semantic.cases",
        summary="用例投影：按文件的行、行号范围与 meta",
        params=(ParamDoc("since", "string", False, "上一份 cases version"),),
    )(_cases)

    registry.method(
        "semantic.data",
        summary="测试数据投影：group、绑定、来源与校验告警",
        params=(ParamDoc("since", "string", False, "上一份 data version"),),
    )(_data)

    registry.method(
        "semantic.git",
        summary="Git 文件状态投影",
        params=(ParamDoc("since", "string", False, "上一份 git version"),),
    )(_git)

    registry.method(
        "semantic.runs",
        summary="Allure 运行记录投影（首次调用时懒构建）",
        params=(ParamDoc("since", "string", False, "上一份 runs version"),),
    )(_runs)

    registry.method(
        "semantic.delta",
        summary="按 since 版本返回变化的语义域（补漏/重连用）",
        positional=("since",),
        params=(ParamDoc("since", "object", False, "各域 version 映射"),),
    )(_delta)


def _projection(context: Any, kind: str, params: Params) -> dict[str, Any]:
    since = params.as_str("since", default=None)
    return context.require_workspace().get(kind, since)


def _cases(context: Any, params: Params) -> dict[str, Any]:
    return _projection(context, "cases", params)


def _data(context: Any, params: Params) -> dict[str, Any]:
    return _projection(context, "data", params)


def _git(context: Any, params: Params) -> dict[str, Any]:
    return _projection(context, "git", params)


def _runs(context: Any, params: Params) -> dict[str, Any]:
    return _projection(context, "runs", params)


def _delta(context: Any, params: Params) -> dict[str, Any]:
    raw = params.as_dict("since", default={}) or {}
    since = {key: value for key, value in raw.items() if key in PROJECTIONS and isinstance(value, str) and value}
    return context.require_workspace().delta(since)


__all__ = ["PROJECTIONS", "register"]
