"""页面对象层的共享类型与纯函数工具。

这些 helper 原本散落在 1700 行的 ``pages/base_page.py`` 顶部，现在集中到
一个没有 Playwright 状态依赖的模块，Mixin 拆分后各自 import 即可。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from fnmatch import fnmatchcase
from re import Pattern
from typing import Any

from playwright.sync_api import Locator

from logger import mask_sensitive_data

SelectorArg = str | Locator

# 选择器中出现这些词时，视为敏感输入框，日志中不打印真实值
_SENSITIVE_SELECTOR_HINTS = (
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "apikey",
    "api_key",
    "credit",
    "cvv",
    "otp",
    "captcha",
)

# 日志用的长文本截断长度（非敏感值）
_LOG_VALUE_LIMIT = 50


def _is_sensitive_selector(selector: SelectorArg) -> bool:
    """判断选择器是否指向敏感输入框"""
    text = str(selector).lower()
    return any(hint in text for hint in _SENSITIVE_SELECTOR_HINTS)


def _mask_value(value: str, visible: int = 3) -> str:
    """日志用的值掩码：只保留首尾少量字符"""
    if value is None:
        return ""
    text = str(value)
    if len(text) <= visible * 2:
        return "*" * max(len(text), 6)
    return f"{text[:visible]}{'*' * 6}{text[-visible:]}"


def _truncate(value: Any, limit: int = 1024) -> Any:
    """把过长的请求/响应体截断，避免把整页 JSON 灌进日志与内存"""
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + f"...(truncated, total={len(value)})"
    return value


def _mask_payload(value: Any) -> str:
    """把请求体/响应体转成可落日志的字符串并脱敏。

    直接把 dict 塞进 f-string 会得到单引号 dict，脱敏正则匹配不到
    ``'password': 'xxx'``；先 json.dumps 成标准 JSON 再交给脱敏引擎。
    """
    if value is None:
        return ""
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(value)
    return mask_sensitive_data(text)


def _safe_filename(name: str, limit: int = 80) -> str:
    """把任意名称清洗成安全文件名片段（Windows 不允许 \\ / : * ? " < > |）"""
    cleaned = re.sub(r"[^0-9A-Za-z0-9_\-\u4e00-\u9fff]+", "_", str(name)).strip("_")
    return (cleaned or "capture")[:limit]


def _to_url_predicate(matcher: str | Pattern | Callable[[str], bool]) -> Callable[[str], bool]:
    """
    把 URL 匹配器统一成 ``Callable[[str], bool]``。

    字符串默认按 **子串** 匹配（``"/api/login"`` 可命中
    ``https://host/api/login?x=1``）；含 ``*`` 时按 glob 全匹配
    （``"**/api/*"`` 这类 Playwright 写法仍然有效）；正则用 ``search``；
    可调用对象原样返回。

    注意：``?`` 是 URL 查询串的合法字符，**不** 当作通配符（旧实现会把
    ``"/api/login?x=1"`` 误判成 glob，导致永远匹配不到）。
    """
    if callable(matcher):
        return matcher
    if isinstance(matcher, Pattern):
        return lambda url: matcher.search(url) is not None
    text = str(matcher)
    if "*" in text:
        # fnmatchcase：Windows 上 fnmatch 会做大小写规范化，与 Linux 不一致
        return lambda url: fnmatchcase(url, text)
    return lambda url: text in url
