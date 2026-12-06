"""
BasePage - Page Object Pattern 基类

实现已按职责拆分到 ``pages.mixins`` 的 5 个模块（导航/元素/断言/交互/网络/截图），
本模块只负责：

1. 组合 13 个 Mixin 并声明类级默认值（超时、重试、控制台日志上限）；
2. 控制台日志监听、页面元数据、表格 helper 等"宿主"能力；
3. 重导出 Mixin 与异常，保持 ``from pages.base_page import ...`` 兼容。

Mixin 之间的依赖由 :class:`pages.host.PageHost` 显式声明 —— 静态检查能看到
``self.page`` / ``self.find()`` / ``self._require_page()``，不会再出现"只组合
2–3 个 Mixin 就在运行期 AttributeError"。
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from contextlib import suppress
from typing import Any

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from config import settings
from logger import logger
from pages.errors import (
    DownloadError,
    ElementNotFoundError,
    FrameContextUnsupportedError,
    FrameNotFoundError,
    NetworkActionError,
    PageActionError,
)
from pages.mixins.assertions import AssertionMixin, ExpectMixin
from pages.mixins.elements import ElementActionsMixin, FrameMixin, JavaScriptMixin
from pages.mixins.interaction import DialogMixin, PopupMixin, StorageMixin
from pages.mixins.media import ScreenshotMixin
from pages.mixins.navigation import NavigationMixin, ScrollMixin, WaitMixin
from pages.mixins.network import NetworkMixin
from pages.support import SelectorArg, _mask_payload  # noqa: F401 - 兼容 tests 的导入路径

__all__ = [
    "AssertionMixin",
    "BasePage",
    "DialogMixin",
    "DownloadError",
    "ElementActionsMixin",
    "ElementNotFoundError",
    "ExpectMixin",
    "FrameContextUnsupportedError",
    "FrameMixin",
    "FrameNotFoundError",
    "JavaScriptMixin",
    "NavigationMixin",
    "NetworkActionError",
    "NetworkMixin",
    "PageActionError",
    "PopupMixin",
    "ScreenshotMixin",
    "ScrollMixin",
    "SelectorArg",
    "StorageMixin",
    "WaitMixin",
]


class BasePage(
    NavigationMixin,
    ElementActionsMixin,
    AssertionMixin,
    WaitMixin,
    FrameMixin,
    NetworkMixin,
    DialogMixin,
    PopupMixin,
    StorageMixin,
    ScrollMixin,
    ScreenshotMixin,
    JavaScriptMixin,
    ExpectMixin,
):
    """页面对象基类 - 组合所有功能模块"""

    # 默认元素等待超时时间（毫秒），__init__ 会用 timeouts.element_wait 覆盖
    DEFAULT_TIMEOUT = 5000

    # 默认导航超时（毫秒），__init__ 会用 timeouts.navigation 覆盖
    DEFAULT_NAV_TIMEOUT = 30000

    # 默认重试次数（总尝试次数，不是"额外重试次数"）
    DEFAULT_RETRIES = 3

    # 控制台日志最多保留条数，避免长跑用例把内存吃满
    CONSOLE_LOG_LIMIT = 1000

    def __init__(self, page: Page, base_url: str | None = None):
        """
        初始化 BasePage

        Args:
            page: Playwright Page 对象
            base_url: 基础 URL（可选，默认取配置中的 base_url）
        """
        if page is None:
            raise ValueError("BasePage 需要一个 Playwright Page 对象")
        self.page = page
        # frame_context 会把 self.page 换成 Frame；失败截图/整页能力仍需要
        # 最初的 Page 引用（Frame 没有 screenshot 方法）
        self._root_page = page
        # 配置键统一为小写 base_url（曾因取大写 "BASE_URL" 恒为 None，
        # 导致相对路径跳转与 send_request 的域名拼接全部失效）
        self.base_url = base_url or settings.get("base_url") or ""

        # 页面元数据
        self._page_name = self.__class__.__name__
        self._load_time: float | None = None

        # frame 上下文深度（0 表示当前操作的是真实 Page）
        self._frame_depth = 0

        # 超时配置化：与 environments/*.yaml 联动。
        # 只在类属性仍是 BasePage 默认值时覆盖：子类显式写的
        # ``DEFAULT_TIMEOUT = 15000`` 不应被 YAML 静默改回 5000。
        element_wait = settings.get("timeouts.element_wait")
        if isinstance(element_wait, int) and element_wait > 0 and self.DEFAULT_TIMEOUT == BasePage.DEFAULT_TIMEOUT:
            self.DEFAULT_TIMEOUT = element_wait
        navigation = settings.get("timeouts.navigation")
        if isinstance(navigation, int) and navigation > 0 and self.DEFAULT_NAV_TIMEOUT == BasePage.DEFAULT_NAV_TIMEOUT:
            self.DEFAULT_NAV_TIMEOUT = navigation

        # 控制台日志（可选监听）
        self._console_logs: deque[str] = deque(maxlen=self.CONSOLE_LOG_LIMIT)
        self._console_handler: Callable[[Any], None] | None = None

        # 弹窗自动处理器（auto_accept_dialogs 注册）
        self._dialog_handler: Callable[[Any], None] | None = None
        # 一次性弹窗处理器（accept_dialog / dismiss_dialog 注册）
        self._pending_dialog_handler: Callable[[Any], None] | None = None

    # ----- 控制台日志监听（可选）-----
    def start_console_listener(self) -> None:
        """开始监听控制台日志（重复调用不会重复注册）"""
        self._require_page("start_console_listener")
        if self._console_handler is not None:
            return

        def handle_console(msg) -> None:
            self._console_logs.append(msg.text())

        self._console_handler = handle_console
        self.page.on("console", self._console_handler)
        logger.debug("控制台日志监听已启动")

    def stop_console_listener(self) -> None:
        """停止监听控制台日志"""
        if self._console_handler is not None:
            with suppress(PlaywrightError):  # page 已关闭时移除监听会抛错
                self.page.remove_listener("console", self._console_handler)
            self._console_handler = None
            logger.debug("控制台日志监听已停止")

    def console_logs(self) -> list[str]:
        """获取控制台日志（需先启动监听）"""
        return list(self._console_logs)

    # ----- 实用工具 -----
    def get_page_load_time(self) -> float | None:
        return self._load_time

    def get_page_name(self) -> str:
        return self._page_name

    def table_helper(self, row_selector: str = "tr") -> Any:
        """构造 core.table_helper.TableHelper（表格行定位/点按/校验的完整能力）"""
        self._require_page("table_helper")
        from core.table_helper import TableHelper

        return TableHelper(self.page, row_selector)

    def __repr__(self) -> str:
        try:
            url = self.current_url()
        except Exception:
            url = "<closed>"
        return f"<{self.__class__.__name__} url={url}>"
