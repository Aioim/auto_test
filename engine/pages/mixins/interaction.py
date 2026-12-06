"""弹窗、多窗口与登录态存储 Mixin。"""

from __future__ import annotations

from collections.abc import Callable, Generator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from logger import logger
from pages.host import PageHost


class DialogMixin(PageHost):
    """
    弹窗（alert / confirm / prompt）处理。

    关键前提：Playwright 在**没有注册 dialog 监听器**时会自动 dismiss 弹窗。
    因此"先点按钮、再 wait_for_event('dialog')"的写法拿不到事件，只会等到
    超时。正确姿势只有两种：

    1. ``expect_dialog()`` 上下文包住触发动作（推荐，可拿到 message）；
    2. 先用 ``accept_dialog()`` / ``auto_accept_dialogs()`` 注册监听，再触发动作。

    为什么不能用 ``expect_event("dialog")``：弹窗会阻塞渲染进程，sync API 里
    「进入 expect_event → 触发 click」会让 click 自己卡住，直到 30s 超时。
    """

    @contextmanager
    def expect_dialog(
        self, accept: bool = True, prompt_text: str | None = None
    ) -> Generator[dict[str, Any], None, None]:
        """
        断言/记录下一次弹窗，并在其中执行触发动作。

        实现方式是"先注册一次性 handler、再触发动作"，yield 出的字典在 block
        结束后会被填充 ``message`` / ``type`` / ``default_value``，弹窗本身已按
        ``accept`` 参数处理完毕（sync API 下无法先拿到 Dialog 再手动 accept，
        因为 alert 会阻塞 click）。

        用法::

            with page.expect_dialog() as dialog:
                page.click("#delete")
            assert "确认删除" in dialog["message"]

        Args:
            accept: True 接受（确定），False 取消。
            prompt_text: prompt 弹窗的输入值（仅 accept 时生效）。

        Raises:
            AssertionError: block 内没有出现任何弹窗。
        """
        self._require_page("expect_dialog")
        state: dict[str, Any] = {}
        # auto_accept_dialogs 的常驻 handler 与本次一次性 handler 同时存在时，
        # 同一个 dialog 会被 accept 两次，第二次直接抛 "already handled"。
        # 上下文期间先摘掉常驻 handler，结束后恢复。
        auto_handler = getattr(self, "_dialog_handler", None)
        if auto_handler is not None:
            with suppress(PlaywrightError):
                self.page.remove_listener("dialog", auto_handler)
            self._dialog_handler = None
        # 之前注册但还没触发的一次性 handler 也必须让位给本次 expect_dialog
        self._clear_pending_dialog()

        def handler(dialog) -> None:
            state["message"] = dialog.message
            state["type"] = dialog.type
            state["default_value"] = dialog.default_value
            logger.info("弹窗（%s）: %s", dialog.type, dialog.message)
            if accept:
                if prompt_text is not None:
                    dialog.accept(prompt_text)
                else:
                    dialog.accept()
            else:
                dialog.dismiss()

        self.page.once("dialog", handler)
        try:
            yield state
        finally:
            with suppress(PlaywrightError, KeyError):
                self.page.remove_listener("dialog", handler)
            if auto_handler is not None:
                with suppress(PlaywrightError):
                    self.page.on("dialog", auto_handler)
                    self._dialog_handler = auto_handler

        # 显式 raise 而不是裸 assert：``python -O`` 会把 assert 整段删掉，
        # 框架级校验不能依赖它
        if not state:
            raise AssertionError("expect_dialog: 在 block 内没有出现弹窗")

    def accept_dialog(self) -> None:
        """
        注册"下一次弹窗自动接受"（一次性）。

        必须在触发弹窗的动作 **之前** 调用；需要拿到 message 请用 expect_dialog。
        """
        self._require_page("accept_dialog")
        self._register_pending_dialog(True)
        logger.debug("已注册一次性 dialog 处理器（accept）")

    def dismiss_dialog(self) -> None:
        """注册"下一次弹窗自动取消"（一次性），必须在触发动作之前调用"""
        self._require_page("dismiss_dialog")
        self._register_pending_dialog(False)
        logger.debug("已注册一次性 dialog 处理器（dismiss）")

    def handle_dialog(self, accept: bool = True) -> None:
        """
        注册"下一次弹窗按指定方式处理"（一次性），必须在触发动作之前调用。

        与老实现不同，本方法不再阻塞等待事件、也不返回消息 —— 老实现等的是
        "已经发生过的"事件，必然超时。需要消息请用 ``expect_dialog()``。
        """
        if accept:
            self.accept_dialog()
        else:
            self.dismiss_dialog()

    @staticmethod
    def _make_dialog_handler(accept: bool) -> Callable[[Any], None]:
        def handler(dialog) -> None:  # pragma: no cover - 依赖真实浏览器事件
            action = "accept" if accept else "dismiss"
            logger.info("处理弹窗（%s）: %s", action, dialog.message)
            if accept:
                dialog.accept()
            else:
                dialog.dismiss()

        return handler

    def _clear_pending_dialog(self) -> None:
        """移除尚未触发的一次性 dialog handler，避免串到下一个弹窗。"""
        handler = getattr(self, "_pending_dialog_handler", None)
        if handler is None:
            return
        with suppress(PlaywrightError, KeyError):
            self.page.remove_listener("dialog", handler)
        self._pending_dialog_handler = None

    def _register_pending_dialog(self, accept: bool) -> None:
        """注册一次性 handler；重复调用时后一次覆盖前一次。"""
        self._clear_pending_dialog()
        base = self._make_dialog_handler(accept)

        def handler(dialog) -> None:
            # once 触发后 Playwright 会移除监听；同步清掉引用
            self._pending_dialog_handler = None
            base(dialog)

        self._pending_dialog_handler = handler
        self.page.once("dialog", handler)

    def auto_accept_dialogs(self, accept: bool = True) -> None:
        """
        自动处理**后续所有**弹窗（常驻监听）。

        适合"页面一进来就 alert"的场景；测试结束前请调用
        ``stop_auto_dialogs()`` 释放监听器，避免污染同 Page 的后续用例。
        """
        self._require_page("auto_accept_dialogs")
        self.stop_auto_dialogs()
        # 常驻 handler 与一次性 handler 同时存在会导致双重 accept
        self._clear_pending_dialog()
        self._dialog_handler = self._make_dialog_handler(accept)
        self.page.on("dialog", self._dialog_handler)
        logger.debug("已开启弹窗自动处理: accept=%s", accept)

    def stop_auto_dialogs(self) -> None:
        """移除自动弹窗处理器"""
        self._require_page("stop_auto_dialogs")
        handler = getattr(self, "_dialog_handler", None)
        if handler is not None:
            self.page.remove_listener("dialog", handler)
            self._dialog_handler = None
            logger.debug("已关闭弹窗自动处理")


class PopupMixin(PageHost):
    """
    多窗口 / 新标签页 / 文件选择器。

    Playwright 对弹窗的正确姿势是 ``expect_popup()`` 包住触发动作 —— 先点再
    ``wait_for_event("popup")`` 会漏事件（与 dialog 同理）。
    """

    def expect_popup(
        self, trigger_action: Callable[..., Any], *args: Any, timeout: int | None = None, **kwargs: Any
    ) -> Page:
        """
        执行触发操作并返回新打开的 Page（新窗口/新标签页）。

        用法::

            popup = page.expect_popup(page.click, "#open-new-tab")
            popup.wait_for_load_state()
        """
        self._require_page("expect_popup")
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        with self.page.context.expect_page(timeout=timeout) as page_info:
            trigger_action(*args, **kwargs)
        popup = page_info.value
        logger.info("捕获到新窗口: %s", popup.url)
        return popup

    def open_url_in_new_page(self, url: str) -> Page:
        """在当前 context 中直接新开一个页面并导航（不做点击触发）"""
        self._require_page("open_url_in_new_page")
        page = self.page.context.new_page()
        page.goto(url, wait_until="domcontentloaded")
        return page

    def close_extra_pages(self) -> int:
        """关闭除当前页外的所有页面，返回关闭数量（用例结束清理用）"""
        self._require_page("close_extra_pages")
        closed = 0
        for page in self.page.context.pages:
            if page is not self.page:
                page.close()
                closed += 1
        if closed:
            logger.info("已关闭 %s 个多余窗口", closed)
        return closed

    def pages(self) -> list[Page]:
        """当前 context 的所有页面（第 0 个通常是初始页）"""
        self._require_page("pages")
        return list(self.page.context.pages)


class StorageMixin(PageHost):
    """Cookie / localStorage 登录态管理（与 core.cache_utils 的 storage_state 缓存配合）"""

    def storage_state(self, path: str | Path | None = None) -> dict[str, Any]:
        """导出当前 context 的 storage_state（cookies + localStorage）"""
        self._require_page("storage_state")
        if path is not None:
            target = Path(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            return self.page.context.storage_state(path=str(target))
        return self.page.context.storage_state()

    def save_storage_state(self, path: str | Path) -> Path:
        """把登录态保存到文件，返回绝对路径"""
        target = Path(path).resolve()
        self.storage_state(target)
        logger.info("登录态已保存: %s", target)
        return target

    def add_cookies(self, cookies: list[dict[str, Any]]) -> None:
        """批量注入 cookie（常用于绕过 UI 登录）"""
        self._require_page("add_cookies")
        self.page.context.add_cookies(cookies)
        logger.debug("已注入 %s 条 cookie", len(cookies))

    def clear_cookies(self) -> None:
        """清空当前 context 的 cookie"""
        self._require_page("clear_cookies")
        self.page.context.clear_cookies()
        logger.debug("已清空 cookie")

    def local_storage(self, key: str, value: str | None = None) -> str | None:
        """
        读写 localStorage：``value`` 为 None 时读取；否则写入并 **返回写入的值**。

        origin 不匹配时 localStorage 访问会报错，请先导航到目标站点。
        """
        if value is None:
            return self.evaluate("(k) => window.localStorage.getItem(k)", key)
        self.evaluate("([k, v]) => window.localStorage.setItem(k, v)", [key, value])
        return value
