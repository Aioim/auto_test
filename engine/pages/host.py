"""Mixin 与宿主页面之间的显式契约（host protocol）。

拆分 ``pages/base_page.py`` 前的核心问题是：13 个 Mixin 互相调用 ``self.page``、
``self.find()``、``self._require_page()`` 等成员，但这些成员只在
``BasePage.__init__`` 里赋值 —— 静态检查完全看不见，只组合 2–3 个 Mixin 的
页面对象会在运行期才 ``AttributeError``。

本模块把这份隐式契约显式化：所有 Mixin 继承 :class:`PageHost`，由它声明
"一个可用的宿主必须提供什么"，真实实现仍在 ``BasePage`` / 各 Mixin 中。
它不参与运行期逻辑（契约里的方法若真被调用会抛 ``NotImplementedError``，
说明宿主漏组合了对应 Mixin）。
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from playwright.sync_api import Locator

from pages.support import SelectorArg

WaitForState = Literal["visible", "hidden", "attached", "detached"]


class PageHost:
    """页面宿主契约：Mixin 依赖的属性与跨 Mixin 方法。"""

    page: Any
    base_url: str

    DEFAULT_TIMEOUT: int
    DEFAULT_NAV_TIMEOUT: int
    DEFAULT_RETRIES: int

    _frame_depth: int
    _load_time: float | None
    _console_logs: deque[str]
    _console_handler: Callable[[Any], None] | None
    _dialog_handler: Callable[[Any], None] | None
    _pending_dialog_handler: Callable[[Any], None] | None

    # ----- 由 FrameMixin 提供 -----
    def _require_page(self, capability: str) -> None:
        raise NotImplementedError("宿主未组合 FrameMixin（_require_page）")

    # ----- 由 ElementActionsMixin 提供 -----
    def resolve(self, selector: SelectorArg) -> Locator:
        raise NotImplementedError("宿主未组合 ElementActionsMixin（resolve）")

    def find(
        self,
        selector: SelectorArg,
        wait_for: WaitForState = "visible",
        timeout: int | None = None,
        retries: int | None = None,
        initial_delay: float = 0.2,
        backoff_factor: float = 2.0,
    ) -> Locator:
        raise NotImplementedError("宿主未组合 ElementActionsMixin（find）")

    def exists(self, selector: SelectorArg, timeout: int | None = None, retries: int | None = None) -> bool:
        raise NotImplementedError("宿主未组合 ElementActionsMixin（exists）")

    def click(
        self,
        selector: SelectorArg,
        wait_for: WaitForState = "visible",
        timeout: int | None = None,
        retries: int | None = None,
        force: bool = False,
        position: dict[str, float] | None = None,
        modifiers: list[str] | None = None,
        trial: bool = False,
    ) -> None:
        raise NotImplementedError("宿主未组合 ElementActionsMixin（click）")

    # ----- 由 JavaScriptMixin 提供 -----
    def evaluate(self, expression: str, *args: Any) -> Any:
        raise NotImplementedError("宿主未组合 JavaScriptMixin（evaluate）")

    # ----- 由 ScreenshotMixin 提供 -----
    def screenshot(
        self,
        path: str | Path | None = None,
        full_page: bool = False,
        selector: SelectorArg | None = None,
        **kwargs: Any,
    ) -> bytes:
        raise NotImplementedError("宿主未组合 ScreenshotMixin（screenshot）")

    def screenshot_dir(self) -> Path:
        raise NotImplementedError("宿主未组合 ScreenshotMixin（screenshot_dir）")

    # ----- 由 DialogMixin 提供 -----
    def stop_auto_dialogs(self) -> None:
        raise NotImplementedError("宿主未组合 DialogMixin（stop_auto_dialogs）")

    @staticmethod
    def _make_dialog_handler(accept: bool) -> Callable[[Any], None]:
        raise NotImplementedError("宿主未组合 DialogMixin（_make_dialog_handler）")

    # ----- 由 ExpectMixin 提供（AssertionMixin 委托它）-----
    def expect_visible(self, selector: SelectorArg, message: str | None = None, timeout: int | None = None) -> None:
        raise NotImplementedError("宿主未组合 ExpectMixin（expect_visible）")

    def expect_hidden(self, selector: SelectorArg, message: str | None = None, timeout: int | None = None) -> None:
        raise NotImplementedError("宿主未组合 ExpectMixin（expect_hidden）")

    def expect_attached(self, selector: SelectorArg, message: str | None = None, timeout: int | None = None) -> None:
        raise NotImplementedError("宿主未组合 ExpectMixin（expect_attached）")

    def expect_count(
        self, selector: SelectorArg, expected: int, message: str | None = None, timeout: int | None = None
    ) -> None:
        raise NotImplementedError("宿主未组合 ExpectMixin（expect_count）")

    def expect_text(
        self,
        selector: SelectorArg,
        expected: str,
        exact: bool = False,
        message: str | None = None,
        timeout: int | None = None,
    ) -> None:
        raise NotImplementedError("宿主未组合 ExpectMixin（expect_text）")

    def expect_attribute(
        self, selector: SelectorArg, name: str, value: str, message: str | None = None, timeout: int | None = None
    ) -> None:
        raise NotImplementedError("宿主未组合 ExpectMixin（expect_attribute）")
