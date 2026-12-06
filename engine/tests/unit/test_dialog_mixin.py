"""DialogMixin 监听器叠加回归（FakePage，不启动浏览器）。

锁定两个容易在真实浏览器里才暴露的问题：
- ``expect_dialog()`` 与 ``auto_accept_dialogs()`` 同时生效时，同一个 dialog
  会被 accept 两次，Playwright 第二次直接抛 "already handled"；
- ``accept_dialog()`` / ``dismiss_dialog()`` 注册的一次性 handler 若不清理，
  会一直留到下一个弹窗。
"""

from __future__ import annotations

from pages.mixins.interaction import DialogMixin


class FakeDialog:
    def __init__(self, message: str = "确认删除？", dialog_type: str = "confirm") -> None:
        self.message = message
        self.type = dialog_type
        self.default_value = None
        self.handled = False
        self.accepted = 0
        self.dismissed = 0
        self.prompt_text: str | None = None

    def _ensure_unhandled(self) -> None:
        if self.handled:
            raise RuntimeError("Cannot accept/dismiss dialog which is already handled")

    def accept(self, prompt_text: str | None = None) -> None:
        self._ensure_unhandled()
        self.handled = True
        self.accepted += 1
        self.prompt_text = prompt_text

    def dismiss(self) -> None:
        self._ensure_unhandled()
        self.handled = True
        self.dismissed += 1


class FakePage:
    def __init__(self) -> None:
        self.persistent: list = []
        self.once_handlers: list = []

    def on(self, event: str, handler) -> None:
        assert event == "dialog"
        self.persistent.append(handler)

    def once(self, event: str, handler) -> None:
        assert event == "dialog"
        self.once_handlers.append(handler)

    def remove_listener(self, event: str, handler) -> None:
        assert event == "dialog"
        if handler in self.persistent:
            self.persistent.remove(handler)
            return
        if handler in self.once_handlers:
            self.once_handlers.remove(handler)
            return
        raise KeyError(handler)

    def fire(self, dialog: FakeDialog) -> None:
        # 模拟 Playwright：常驻 handler 全部调用；once handler 调用后移除
        for handler in list(self.persistent):
            handler(dialog)
        for handler in list(self.once_handlers):
            self.once_handlers.remove(handler)
            handler(dialog)


class _Host(DialogMixin):
    def __init__(self, page: FakePage) -> None:
        self.page = page
        self._dialog_handler = None
        self._pending_dialog_handler = None

    def _require_page(self, capability: str) -> None:
        return None


def test_expect_dialog_temporarily_disables_auto_accept():
    page = FakePage()
    host = _Host(page)
    host.auto_accept_dialogs()

    dialog = FakeDialog()
    with host.expect_dialog() as state:
        page.fire(dialog)

    assert state["message"] == dialog.message
    assert dialog.accepted == 1  # 不是 2
    assert dialog.dismissed == 0
    # 上下文结束后常驻 handler 恢复，后续弹窗仍自动处理
    assert host._dialog_handler is not None
    page.fire(FakeDialog("second"))
    assert len(page.persistent) == 1


def test_repeated_accept_dialog_does_not_stack_once_handlers():
    page = FakePage()
    host = _Host(page)

    host.accept_dialog()
    host.accept_dialog()

    assert len(page.once_handlers) == 1

    dialog = FakeDialog()
    page.fire(dialog)

    assert dialog.accepted == 1
    assert host._pending_dialog_handler is None


def test_expect_dialog_clears_pending_once_handler():
    page = FakePage()
    host = _Host(page)
    host.accept_dialog()

    dialog = FakeDialog()
    with host.expect_dialog(accept=False):
        page.fire(dialog)

    assert dialog.dismissed == 1
    assert dialog.accepted == 0
    assert host._pending_dialog_handler is None


def test_expect_dialog_prompt_text_is_forwarded():
    page = FakePage()
    host = _Host(page)
    dialog = FakeDialog(dialog_type="prompt")

    with host.expect_dialog(accept=True, prompt_text="new name"):
        page.fire(dialog)

    assert dialog.accepted == 1
    assert dialog.prompt_text == "new name"


def test_auto_accept_replaces_previous_auto_handler():
    page = FakePage()
    host = _Host(page)

    host.auto_accept_dialogs(accept=True)
    host.auto_accept_dialogs(accept=False)

    assert len(page.persistent) == 1
    dialog = FakeDialog()
    page.fire(dialog)
    assert dialog.dismissed == 1
    assert dialog.accepted == 0
