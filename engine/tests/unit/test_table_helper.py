"""TableHelper 行为回归测试（FakePage，不启动浏览器）。

覆盖 B7 的三处假通过风险：
- 点击超时不得重试（删除/提交按钮会被点两次）
- ``verify_row_exists`` 只把"超时"当不存在，页面关闭等错误必须抛出
- ``label`` 必须参与列过滤，而不是退化成整行文本 AND
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from core.table_helper import MatchMode, TableHelper


class FakeLocator:
    """足够 TableHelper 使用的 Locator 替身。"""

    def __init__(self, page: FakePage, name: str, *, texts: list[str] | None = None):
        self.page = page
        self.name = name
        self.texts = texts or []
        self.filters: list[dict] = []
        self.first = self

    def filter(self, has_text=None, exact: bool = False, has=None):
        self.filters.append({"has_text": has_text, "exact": exact, "has": has})
        return self

    def get_by_text(self, text, exact: bool = False):
        action = FakeLocator(self.page, f"action:{text}")
        self.page.actions.append(action)
        return action

    def wait_for(self, state: str = "visible", timeout=None):
        self.page.waits.append((self.name, state, timeout))
        if self.page.wait_error is not None:
            raise self.page.wait_error

    def click(self, timeout=None):
        self.page.clicks.append(self.name)
        if self.page.click_error is not None:
            raise self.page.click_error

    def all_inner_texts(self) -> list[str]:
        return list(self.texts)

    def count(self) -> int:
        return 0

    def nth(self, index: int):
        return self


class FakePage:
    def __init__(
        self,
        *,
        headers: list[str] | None = None,
        wait_error: Exception | None = None,
        click_error: Exception | None = None,
    ):
        self.headers = headers or []
        self.wait_error = wait_error
        self.click_error = click_error
        self.waits: list[tuple] = []
        self.clicks: list[str] = []
        self.waited_ms: list[int] = []
        self.actions: list[FakeLocator] = []

    def locator(self, selector: str) -> FakeLocator:
        if selector == "th" or selector.endswith(" th"):
            return FakeLocator(self, selector, texts=self.headers)
        return FakeLocator(self, selector)

    def wait_for_timeout(self, ms: int) -> None:
        self.waited_ms.append(ms)


class TestClickRowAction:
    def test_clicks_once_on_success(self):
        page = FakePage()
        helper = TableHelper(page)

        assert helper.click_row_action({"name": "张三"}, "编辑") is True
        assert page.clicks == ["action:编辑"]
        assert page.waits  # 点击前等待过可见性

    def test_click_timeout_is_not_retried(self):
        """click 自身超时只尝试一次；重试会重复点击删除/提交按钮。"""
        page = FakePage(click_error=PlaywrightTimeoutError("click timeout"))
        helper = TableHelper(page)

        with pytest.raises(PlaywrightTimeoutError):
            helper.click_row_action({"name": "张三"}, "删除", max_retries=3)

        assert page.clicks == ["action:删除"]
        assert len(page.waits) == 1

    def test_wait_timeout_is_retried(self):
        page = FakePage(wait_error=PlaywrightTimeoutError("not visible"))
        helper = TableHelper(page)

        with pytest.raises(PlaywrightTimeoutError):
            helper.click_row_action({"name": "张三"}, "编辑", max_retries=3, retry_interval=10)

        assert len(page.waits) == 3
        assert page.waited_ms == [10, 10]
        assert page.clicks == []


class TestVerifyRowExists:
    def test_uses_attached_not_visible(self):
        """行存在但隐藏（加载中/折叠）仍是存在，不能报 False。"""
        page = FakePage()

        assert TableHelper(page).verify_row_exists({"name": "张三"}) is True
        assert page.waits[-1][1] == "attached"

    def test_timeout_means_not_exists(self):
        page = FakePage(wait_error=PlaywrightTimeoutError("timeout"))
        assert TableHelper(page).verify_row_exists({"name": "nobody"}) is False

    def test_non_timeout_error_propagates(self):
        """页面已关闭 / 选择器非法不能折叠成 False。"""
        page = FakePage(wait_error=RuntimeError("Target page has been closed"))
        with pytest.raises(RuntimeError, match="closed"):
            TableHelper(page).verify_row_exists({"name": "张三"})

    def test_empty_conditions_raise(self):
        with pytest.raises(ValueError, match="搜索条件不能为空"):
            TableHelper(FakePage()).verify_row_exists({})


class TestColumnFiltering:
    def test_exact_mode_uses_anchored_regex_not_unsupported_exact_kwarg(self):
        """Locator.filter() 没有 exact 参数；EXACT 模式必须用锚定正则实现"""
        page = FakePage(headers=["Name"])
        helper = TableHelper(page)

        filtered = helper._apply_text_filter(page.locator("tr"), "张三", MatchMode.EXACT)

        has_text = filtered.filters[-1]["has_text"]
        assert isinstance(has_text, re.Pattern)
        assert filtered.filters[-1]["exact"] is False

    def test_label_is_resolved_to_column(self):
        page = FakePage(headers=["Name", "Dept", "Note"])
        row = TableHelper(page).get_row_locator({"name": "张三", "dept": "测试部"})

        assert [f["has"].name for f in row.filters] == [
            "td:nth-child(1)",
            "td:nth-child(2)",
        ]
        # 不能退化成整行文本过滤
        assert all(f["has_text"] is None for f in row.filters)

    def test_unknown_label_falls_back_to_row_filter(self):
        page = FakePage(headers=["Name"])
        row = TableHelper(page).get_row_locator({"dept": "测试部"})

        assert row.filters == [{"has_text": "测试部", "exact": False, "has": None}]

    def test_explicit_column_map_wins(self):
        page = FakePage(headers=["Name", "Dept"])
        row = TableHelper(page).get_row_locator({"部门": "测试部"}, column_map={"部门": 2})

        assert row.filters[0]["has"].name == "td:nth-child(2)"

    def test_count_timeout_returns_zero(self):
        page = FakePage(wait_error=PlaywrightTimeoutError("timeout"))
        assert TableHelper(page).count_matching_rows({"name": "x"}) == 0
