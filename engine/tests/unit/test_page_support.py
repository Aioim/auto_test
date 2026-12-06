"""页面层纯函数与超时预算的回归测试（不启动浏览器）。

锁住批次 C 的三处行为：
- URL 匹配器：字符串子串 / 含 ``*`` 的 glob / 正则 / callable 语义统一，
  ``get_api_response`` 与 ``wait_for_response`` 不再一个按 glob、一个按子串；
- ``click`` 的 timeout 是"查找 + 点击"的总预算，不再 2×；
- 文件名清洗对中文安全、拒绝路径分隔符。
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable

import pytest

from pages.mixins.elements import ElementActionsMixin
from pages.mixins.navigation import NavigationMixin, ScrollMixin, WaitMixin
from pages.support import _safe_filename, _to_url_predicate


class _FakeLocator:
    def __init__(self) -> None:
        self.click_timeout: int | None = None
        self.fill_timeout: int | None = None
        self.focus_timeout: int | None = None
        self.scroll_timeout: int | None = None
        self.waited = 0.0

    @property
    def first(self) -> _FakeLocator:
        return self

    def wait_for(self, *, state=None, timeout=None):
        self.waited += 0.06
        time.sleep(0.06)
        return None

    def click(self, **opts):
        self.click_timeout = opts.get("timeout")

    def fill(self, value, **opts):
        self.fill_timeout = opts.get("timeout")

    def focus(self, timeout=None):
        self.focus_timeout = timeout

    def scroll_into_view_if_needed(self, timeout=None):
        self.scroll_timeout = timeout


class _FakePage:
    def __init__(self, locator: _FakeLocator) -> None:
        self._locator = locator

    def locator(self, selector: str) -> _FakeLocator:
        return self._locator


class _Host(ElementActionsMixin):
    DEFAULT_TIMEOUT = 500
    DEFAULT_RETRIES = 1
    DEFAULT_NAV_TIMEOUT = 30000
    _frame_depth = 0
    base_url = ""

    def __init__(self, locator: _FakeLocator) -> None:
        self.page = _FakePage(locator)


# ==================== URL 匹配器 ====================
def test_predicate_string_is_substring_match():
    predicate = _to_url_predicate("/api/login")

    assert predicate("https://host/api/login?x=1")
    assert not predicate("https://host/api/logout")


def test_predicate_glob_when_wildcard_present():
    predicate = _to_url_predicate("*/api/*")

    assert predicate("https://host/api/users")
    assert not predicate("https://host/static/app.js")


def test_predicate_regex_and_callable_passthrough():
    assert _to_url_predicate(re.compile(r"/api/v\d+/"))("https://host/api/v2/users")

    custom = lambda url: url.endswith("/health")  # noqa: E731
    assert _to_url_predicate(custom) is custom


# ==================== 超时预算 ====================
def test_click_timeout_is_remaining_budget_not_full_timeout():
    locator = _FakeLocator()
    host = _Host(locator)

    host.click("#ok", timeout=400)

    assert locator.click_timeout is not None
    # find 已经花掉约 60ms，点击只能拿剩余预算；绝不能还是完整的 400ms
    assert 0 < locator.click_timeout <= 400 - 40
    assert locator.fill_timeout is None


def test_fill_timeout_is_remaining_budget():
    locator = _FakeLocator()
    host = _Host(locator)

    host.fill("#name", "alice", timeout=300)

    assert locator.fill_timeout is not None
    assert 0 < locator.fill_timeout <= 300 - 40


class _ScrollHost(ScrollMixin):
    DEFAULT_TIMEOUT = 500

    def __init__(self, locator: _FakeLocator) -> None:
        self.locator = locator

    def find(self, *args, **kwargs):
        return self.locator

    def _require_page(self, capability: str) -> None:
        return None


def test_focus_timeout_is_remaining_budget():
    locator = _FakeLocator()
    host = _Host(locator)

    host.focus("#name", timeout=300)

    assert locator.focus_timeout is not None
    assert 0 < locator.focus_timeout <= 300 - 40


def test_scroll_timeout_is_remaining_budget():
    locator = _FakeLocator()
    host = _ScrollHost(locator)

    host.scroll_to("#name", timeout=300)

    assert locator.scroll_timeout is not None
    assert 0 < locator.scroll_timeout <= 300


# ==================== 文件名清洗 ====================
def test_safe_filename_keeps_unicode_and_strips_path_separators():
    cleaned = _safe_filename("用例 失败/名称: a.b")

    assert "/" not in cleaned
    assert ":" not in cleaned
    assert "用例" in cleaned
    assert "失败" in cleaned


def test_url_predicate_treats_question_mark_as_literal_when_no_star():
    """查询串里的 ? 不能触发 glob 全匹配（回归）"""
    predicate = _to_url_predicate("/api/login?x=1")

    assert predicate("https://host/api/login?x=1") is True
    assert predicate("https://host/api/login?x=2") is False


def test_url_predicate_still_supports_star_glob():
    predicate = _to_url_predicate("**/api/*")

    assert predicate("https://host/v1/api/users") is True


# ==================== 宿主组合契约 ====================
def test_partial_mixin_host_raises_explicit_contract_error():
    """只组合 NavigationMixin 时，缺 FrameMixin 应报明确错误而不是 AttributeError。"""

    class _Partial(NavigationMixin):
        DEFAULT_TIMEOUT = 1000
        DEFAULT_NAV_TIMEOUT = 1000

    host = _Partial()
    host.page = object()
    host.base_url = ""

    with pytest.raises(NotImplementedError, match="FrameMixin"):
        host.goto("/")


class _WaitPage:
    def __init__(self) -> None:
        self.matcher: Callable[[str], bool] | None = None
        self.timeout = None

    def wait_for_url(self, matcher, timeout=None) -> None:
        self.matcher = matcher
        self.timeout = timeout


class _WaitHost(WaitMixin):
    DEFAULT_TIMEOUT = 1000

    def __init__(self, page: _WaitPage) -> None:
        self.page = page

    def _require_page(self, capability: str) -> None:
        return None


def test_wait_for_url_uses_substring_semantics():
    page = _WaitPage()
    host = _WaitHost(page)

    host.wait_for_url("/api/login", timeout=500)

    assert page.timeout == 500
    assert page.matcher is not None
    assert page.matcher("https://host/api/login?x=1") is True
    assert page.matcher("https://host/api/logout") is False


def test_wait_for_url_keeps_glob_semantics_when_star_present():
    page = _WaitPage()
    host = _WaitHost(page)

    host.wait_for_url("*/api/*")

    assert page.matcher is not None
    assert page.matcher("https://host/v1/api/users") is True
    assert page.matcher("https://host/static/app.js") is False
