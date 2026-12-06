"""断言 Mixin：``AssertionMixin`` 是 ``ExpectMixin`` 的业务语义别名。

历史问题：两套几乎逐字重复的断言实现各自演化（一套用被忽略 timeout 的
``is_visible``，另一套用 ``expect``），修好一套另一套照旧。现在
``AssertionMixin`` 的每个方法都只做"补默认消息 + 转调 ExpectMixin"，
行为只有一处定义。
"""

from __future__ import annotations

import re
from typing import Any

from playwright.sync_api import expect as playwright_expect

from pages.host import PageHost
from pages.support import SelectorArg


class AssertionMixin(PageHost):
    """断言功能（业务语义命名，底层委托 ExpectMixin）。"""

    def assert_exists(self, selector: SelectorArg, message: str | None = None, timeout: int | None = None) -> None:
        """断言元素存在（attached，不要求可见）"""
        self.expect_attached(selector, message or f"元素应存在: {selector}", timeout)

    def assert_not_exists(self, selector: SelectorArg, message: str | None = None, timeout: int | None = None) -> None:
        """断言没有任何匹配元素"""
        self.expect_count(selector, 0, message or f"元素不应存在: {selector}", timeout)

    def assert_visible(self, selector: SelectorArg, message: str | None = None, timeout: int | None = None) -> None:
        """断言元素可见（带轮询等待）"""
        self.expect_visible(selector, message or f"元素应可见: {selector}", timeout)

    def assert_hidden(self, selector: SelectorArg, message: str | None = None, timeout: int | None = None) -> None:
        """断言元素隐藏（带轮询等待）"""
        self.expect_hidden(selector, message or f"元素应隐藏: {selector}", timeout)

    def assert_text(
        self,
        selector: SelectorArg,
        expected: str,
        exact: bool = False,
        message: str | None = None,
        timeout: int | None = None,
    ) -> None:
        """断言元素文本包含（默认）或精确等于期望值"""
        self.expect_text(
            selector,
            expected,
            exact=exact,
            message=message or f"元素文本应{'等于' if exact else '包含'} '{expected}'",
            timeout=timeout,
        )

    def assert_attribute(
        self, selector: SelectorArg, name: str, expected: str, message: str | None = None, timeout: int | None = None
    ) -> None:
        """断言元素属性值"""
        self.expect_attribute(
            selector,
            name,
            expected,
            message or f"属性 {name} 应为 '{expected}'",
            timeout,
        )


class ExpectMixin(PageHost):
    """
    Playwright ``expect`` 断言封装（自动轮询重试）。

    超时说明：Playwright 的 ``expect`` 默认超时固定为 5s，既不受
    ``DEFAULT_TIMEOUT`` 影响，也不受 ``page.set_default_timeout()`` 影响。
    因此这里所有 ``expect_*`` 快捷方法都显式透传 ``timeout``（默认取
    ``DEFAULT_TIMEOUT``），保持与 ``assert_*``、元素操作一致的超时口径。

    另外：``message`` 参数属于 ``expect(locator, message=...)``，断言方法本身
    不接受它 —— 老实现写成 ``to_be_visible(message=...)`` 会直接 TypeError。
    """

    def expect(self, selector: SelectorArg, message: str | None = None) -> Any:
        """
        返回 Playwright 断言对象，支持链式调用。

        用法：``self.expect("#x", message="...").to_be_visible(timeout=3000)``
        """
        return playwright_expect(self.resolve(selector), message)

    def _assertion(self, selector: SelectorArg, message: str | None) -> Any:
        """单元素断言用 first，避免选择器命中多个时的 strict 冲突"""
        return playwright_expect(self.resolve(selector).first, message)

    def _resolve_timeout(self, timeout: int | None) -> int:
        return timeout if timeout is not None else self.DEFAULT_TIMEOUT

    # ----- 常用断言快捷方法 -----
    def expect_attached(self, selector: SelectorArg, message: str | None = None, timeout: int | None = None) -> None:
        """断言元素存在（attached，不要求可见）"""
        self._assertion(selector, message).to_be_attached(timeout=self._resolve_timeout(timeout))

    def expect_visible(self, selector: SelectorArg, message: str | None = None, timeout: int | None = None) -> None:
        """断言元素可见"""
        self._assertion(selector, message).to_be_visible(timeout=self._resolve_timeout(timeout))

    def expect_hidden(self, selector: SelectorArg, message: str | None = None, timeout: int | None = None) -> None:
        """断言元素不可见"""
        self._assertion(selector, message).to_be_hidden(timeout=self._resolve_timeout(timeout))

    def expect_enabled(self, selector: SelectorArg, message: str | None = None, timeout: int | None = None) -> None:
        """断言元素启用"""
        self._assertion(selector, message).to_be_enabled(timeout=self._resolve_timeout(timeout))

    def expect_disabled(self, selector: SelectorArg, message: str | None = None, timeout: int | None = None) -> None:
        """断言元素禁用"""
        self._assertion(selector, message).to_be_disabled(timeout=self._resolve_timeout(timeout))

    def expect_checked(self, selector: SelectorArg, message: str | None = None, timeout: int | None = None) -> None:
        """断言复选框/单选框选中"""
        self._assertion(selector, message).to_be_checked(timeout=self._resolve_timeout(timeout))

    def expect_text(
        self,
        selector: SelectorArg,
        expected: str,
        exact: bool = False,
        message: str | None = None,
        timeout: int | None = None,
    ) -> None:
        """断言元素文本包含或精确匹配"""
        assertion = self._assertion(selector, message)
        if exact:
            assertion.to_have_text(expected, timeout=self._resolve_timeout(timeout))
        else:
            assertion.to_contain_text(expected, timeout=self._resolve_timeout(timeout))

    def expect_value(
        self, selector: SelectorArg, expected: str, message: str | None = None, timeout: int | None = None
    ) -> None:
        """断言输入框的值"""
        self._assertion(selector, message).to_have_value(expected, timeout=self._resolve_timeout(timeout))

    def expect_count(
        self, selector: SelectorArg, expected: int, message: str | None = None, timeout: int | None = None
    ) -> None:
        """断言匹配元素的数量（用完整 locator，不能用 first）"""
        playwright_expect(self.resolve(selector), message).to_have_count(
            expected, timeout=self._resolve_timeout(timeout)
        )

    def expect_attribute(
        self, selector: SelectorArg, name: str, value: str, message: str | None = None, timeout: int | None = None
    ) -> None:
        """断言元素属性值"""
        self._assertion(selector, message).to_have_attribute(name, value, timeout=self._resolve_timeout(timeout))

    def expect_url(self, url: str | re.Pattern, message: str | None = None, timeout: int | None = None) -> None:
        """断言当前页面 URL"""
        self._require_page("expect_url")
        playwright_expect(self.page, message).to_have_url(url, timeout=self._resolve_timeout(timeout))

    def expect_title(self, title: str | re.Pattern, message: str | None = None, timeout: int | None = None) -> None:
        """断言当前页面标题"""
        self._require_page("expect_title")
        playwright_expect(self.page, message).to_have_title(title, timeout=self._resolve_timeout(timeout))
