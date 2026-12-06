"""导航、等待与滚动相关 Mixin。"""

from __future__ import annotations

import time
from collections.abc import Callable
from re import Pattern
from typing import Any, Literal
from urllib.parse import urljoin

from playwright.sync_api import Response

from logger import logger
from pages.host import PageHost
from pages.support import SelectorArg, _to_url_predicate


class NavigationMixin(PageHost):
    """导航相关功能"""

    def goto(
        self,
        url: str,
        timeout: int | None = None,
        wait_until: Literal["load", "domcontentloaded", "networkidle", "commit"] = "load",
    ) -> Response | None:
        """导航到指定 URL（支持相对路径拼接 base_url）"""
        self._require_page("goto")
        if not url.startswith(("http://", "https://")) and self.base_url:
            url = urljoin(self.base_url, url)
        timeout = timeout if timeout is not None else self.DEFAULT_NAV_TIMEOUT
        logger.info("Navigate to: %s", url)
        start = time.monotonic()
        response = self.page.goto(url, timeout=timeout, wait_until=wait_until)
        self._load_time = time.monotonic() - start
        logger.info(
            "Page loaded in %.2fs (status=%s)",
            self._load_time,
            response.status if response is not None else "n/a",
        )
        return response

    def reload(
        self,
        timeout: int | None = None,
        wait_until: Literal["load", "domcontentloaded", "networkidle", "commit"] = "load",
    ) -> Response | None:
        self._require_page("reload")
        timeout = timeout if timeout is not None else self.DEFAULT_NAV_TIMEOUT
        logger.info("Reloading page...")
        start = time.monotonic()
        response = self.page.reload(timeout=timeout, wait_until=wait_until)
        self._load_time = time.monotonic() - start
        logger.info("Page reloaded in %.2fs", self._load_time)
        return response

    def go_back(self, timeout: int | None = None) -> Response | None:
        self._require_page("go_back")
        timeout = timeout if timeout is not None else self.DEFAULT_NAV_TIMEOUT
        logger.info("Going back...")
        return self.page.go_back(timeout=timeout)

    def go_forward(self, timeout: int | None = None) -> Response | None:
        self._require_page("go_forward")
        timeout = timeout if timeout is not None else self.DEFAULT_NAV_TIMEOUT
        logger.info("Going forward...")
        return self.page.go_forward(timeout=timeout)

    def current_url(self) -> str:
        return self.page.url

    def title(self) -> str:
        """页面标题（Frame 没有 title，显式报 FrameContextUnsupportedError）"""
        self._require_page("title")
        return self.page.title()


class WaitMixin(PageHost):
    """等待相关功能"""

    def wait_for_url(self, url: str | Pattern | Callable[[str], bool], timeout: int | None = None) -> None:
        """
        等待 URL 匹配（字符串默认子串、含 ``*`` 时 glob、正则按 ``search``）。

        与 ``wait_for_response`` 共用 :func:`pages.support._to_url_predicate`；
        旧实现把字符串直接交给 Playwright，走的是 glob 全匹配，同一个
        ``"/api/login"`` 在两个方法里语义不同。

        不支持在 Frame 上下文使用：等待的是整个 Page 的 URL。
        """
        self._require_page("wait_for_url")
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        predicate = _to_url_predicate(url)
        self.page.wait_for_url(lambda current: predicate(str(current)), timeout=timeout)

    def wait_for_load_state(
        self, state: Literal["load", "domcontentloaded", "networkidle"] = "networkidle", timeout: int | None = None
    ) -> None:
        self._require_page("wait_for_load_state")
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        self.page.wait_for_load_state(state, timeout=timeout)

    def wait_for_function(self, expression: str, timeout: int | None = None, polling: int | str = "raf") -> Any:
        self._require_page("wait_for_function")
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        return self.page.wait_for_function(expression, timeout=timeout, polling=polling)

    def wait_for_response(
        self,
        url_matcher: str | Pattern | Callable[[str], bool],
        timeout: int | None = None,
        trigger_action: Callable[..., Any] | None = None,
        *args: Any,
        **kwargs: Any,
    ) -> Response:
        """
        等待匹配的响应返回。

        推荐传 ``trigger_action``：内部用 ``expect_response`` 先监听再触发，
        不会漏掉已经返回的快响应。不传时只监听（调用方必须先监听后动作）。

        字符串匹配语义见 :func:`pages.support._to_url_predicate`：默认子串，
        含 ``*`` 时按 glob。
        """
        self._require_page("wait_for_response")
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        predicate = _to_url_predicate(url_matcher)
        if trigger_action is not None:
            with self.page.expect_response(lambda resp: predicate(resp.url), timeout=timeout) as info:
                trigger_action(*args, **kwargs)
            return info.value
        return self.page.wait_for_event(
            "response",
            predicate=lambda resp: predicate(resp.url),
            timeout=timeout,
        )

    def wait_for_timeout(self, timeout: int) -> None:
        """硬等待（毫秒）。仅作为兜底，优先使用显式状态等待。"""
        self.page.wait_for_timeout(timeout)


class ScrollMixin(PageHost):
    """滚动操作"""

    def scroll_to(
        self,
        selector: SelectorArg,
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
        timeout: int | None = None,
        retries: int | None = None,
    ) -> None:
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        deadline = time.monotonic() + timeout / 1000
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        remaining = max(1, int((deadline - time.monotonic()) * 1000))
        locator.scroll_into_view_if_needed(timeout=remaining)

    def scroll_by(self, x: int = 0, y: int = 0) -> None:
        # 强制转 int，避免将外部字符串直接拼进 JS 造成注入
        self.page.evaluate("([dx, dy]) => window.scrollBy(dx, dy)", [int(x), int(y)])

    def scroll_to_top(self) -> None:
        self.page.evaluate("window.scrollTo(0, 0)")

    def scroll_to_bottom(self) -> None:
        self.page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
