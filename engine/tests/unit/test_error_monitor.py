"""ErrorMonitor 冒烟测试（不启动浏览器）。

只验证三件事：监听器是否正确装配/移除、错误是否被收集、
ignore_errors 正则是否生效。截图路径由 ScreenshotHelper 自行覆盖，
这里显式关闭。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from monitoring import ErrorMonitor


class FakePage:
    """只实现 ErrorMonitor 用到的最小 Page 接口"""

    def __init__(self):
        self.listeners: dict[str, list] = {}
        self.page_errors: list[dict[str, str]] = []

    def on(self, event: str, handler) -> None:
        self.listeners.setdefault(event, []).append(handler)

    def remove_listener(self, event: str, handler) -> None:
        self.listeners.get(event, []).remove(handler)

    def evaluate(self, _js: str, _selectors: list[str]):
        return self.page_errors


class FakeConsoleMessage:
    def __init__(self, msg_type: str, text: str):
        self.type = msg_type
        self.text = text


class FakeDialog:
    def __init__(self, message: str = "alert"):
        self.type = "alert"
        self.message = message
        self.accepted = False
        self.dismissed = False

    def accept(self) -> None:
        self.accepted = True

    def dismiss(self) -> None:
        self.dismissed = True


@pytest.fixture
def page() -> FakePage:
    return FakePage()


def _monitor(page: FakePage, **kwargs) -> ErrorMonitor:
    return ErrorMonitor(page=page, screenshot_on_error=False, func_name="unit", **kwargs)


def test_listeners_attached_and_cleared(page):
    monitor = _monitor(page)

    # 默认不监听 dialog：Playwright 只有在完全没有 dialog 监听器时才自动
    # dismiss，注册了却不处理会把页面卡死
    assert set(page.listeners) == {"console", "requestfailed"}

    monitor.clear()

    assert all(handlers == [] for handlers in page.listeners.values())


def test_dialog_listener_is_opt_in(page):
    monitor = _monitor(page, monitor_dialogs=True)

    assert "dialog" in page.listeners
    monitor.clear()
    assert page.listeners["dialog"] == []


def test_console_error_collected_and_formatted(page):
    monitor = _monitor(page)
    handler = page.listeners["console"][0]

    handler(FakeConsoleMessage("error", "Uncaught TypeError"))
    handler(FakeConsoleMessage("warning", "deprecated API"))

    result = monitor.check_errors()

    assert result["has_error"] is True
    assert len(result["console_errors"]) == 2
    assert "控制台：1 个错误，1 个警告" in monitor.format_error_message(result)


def test_ignore_patterns_skip_matching_errors(page):
    monitor = _monitor(page, ignore_errors=[r"favicon\.ico"])
    handler = page.listeners["requestfailed"][0]

    class _Request:
        url = "https://example.com/favicon.ico"
        failure = "net::ERR_ABORTED"

    handler(_Request())

    assert monitor.check_errors()["failed_requests"] == []


def test_dialog_is_recorded_but_not_accepted_by_default(page):
    """开启监听但不 auto accept：必须 dismiss，不能把页面卡住"""
    monitor = _monitor(page, monitor_dialogs=True)
    dialog = FakeDialog("确定要离开吗？")

    page.listeners["dialog"][0](dialog)

    assert dialog.accepted is False
    assert dialog.dismissed is True
    assert monitor.check_errors()["dialogs"][0]["message"] == "确定要离开吗？"


def test_dialog_auto_accept_is_opt_in(page):
    monitor = _monitor(page, monitor_dialogs=True, auto_accept_dialogs=True)
    dialog = FakeDialog("confirm?")

    page.listeners["dialog"][0](dialog)

    assert dialog.accepted is True
    assert monitor.check_errors()["has_error"] is True


def test_check_errors_consumes_new_errors(page):
    """旧错误不应在后续每轮都让 has_error=True"""
    monitor = _monitor(page)
    handler = page.listeners["console"][0]

    handler(FakeConsoleMessage("error", "first"))
    first = monitor.check_errors()
    assert first["has_error"] is True
    assert first["new_error_count"] == 1

    second = monitor.check_errors()
    assert second["has_error"] is False
    assert second["new_error_count"] == 0
    assert len(second["console_errors"]) == 1  # 历史仍完整保留

    handler(FakeConsoleMessage("error", "second"))
    assert monitor.check_errors()["has_error"] is True


def test_page_errors_are_deduplicated_across_checks(page):
    monitor = _monitor(page)
    page.page_errors = [{"selector": ".error", "text": "boom"}]

    assert monitor.check_errors([".error"])["has_error"] is True
    assert monitor.check_errors([".error"])["has_error"] is False

    page.page_errors = [{"selector": ".error", "text": "changed"}]
    assert monitor.check_errors([".error"])["has_error"] is True


class FakeScreenshotHelper:
    """按调用次数生成真实临时文件，用于验证截图去重/上限"""

    def __init__(self, directory: Path):
        self.directory = directory
        self.calls = 0

    def take_error_screenshot(self, **_kwargs):
        self.calls += 1
        path = self.directory / f"error_{self.calls}.png"
        path.write_bytes(b"png")
        return SimpleNamespace(name=path.name, filepath=str(path), size=3)


def test_screenshot_only_once_per_error_and_keeps_recent_n(page, tmp_path):
    helper = FakeScreenshotHelper(tmp_path)
    monitor = ErrorMonitor(
        page=page,
        screenshot_helper=helper,
        screenshot_on_error=True,
        func_name="unit",
        max_screenshots=2,
    )
    handler = page.listeners["console"][0]

    handler(FakeConsoleMessage("error", "one"))
    assert monitor.check_errors()["screenshot"] == "error_1.png"
    assert monitor.check_errors()["screenshot"] is None
    assert helper.calls == 1

    handler(FakeConsoleMessage("error", "two"))
    assert monitor.check_errors()["screenshot"] == "error_2.png"

    handler(FakeConsoleMessage("error", "three"))
    assert monitor.check_errors()["screenshot"] == "error_3.png"

    assert helper.calls == 3
    # 只保留最近 2 份：第一份被淘汰
    remaining = sorted(p.name for p in tmp_path.glob("*.png"))
    assert remaining == ["error_2.png", "error_3.png"]
    assert not (tmp_path / "error_1.png").exists()


# ==================== 装饰器：不能把断言失败吞成通过 ====================
from monitoring.error_monitor import monitor_errors  # noqa: E402


def test_monitor_errors_reraises_body_assertion(page):
    """auto_continue 只影响"检测到的页面错误"，被测函数的断言失败必须上抛"""

    @monitor_errors(page, auto_continue_after_screenshot=True, screenshot_on_error=False)
    def body():
        raise AssertionError("业务断言失败")

    with pytest.raises(AssertionError, match="业务断言失败"):
        body()


def test_monitor_errors_reraises_body_exception(page):
    @monitor_errors(page, auto_continue_after_screenshot=True, screenshot_on_error=False)
    def body():
        raise ValueError("boom")

    with pytest.raises(ValueError, match="boom"):
        body()


def test_monitor_errors_auto_continue_applies_to_detected_page_errors(page):
    """检测到页面错误时，auto_continue=True 不抛异常，但返回值仍是函数结果"""
    page.page_errors = [{"selector": ".error", "text": "页面报错"}]

    @monitor_errors(
        page,
        error_selectors=[".error"],
        auto_continue_after_screenshot=True,
        screenshot_on_error=False,
    )
    def body():
        return "result"

    assert body() == "result"


def test_monitor_errors_raises_assertion_for_detected_errors_by_default(page):
    page.page_errors = [{"selector": ".error", "text": "页面报错"}]

    @monitor_errors(page, error_selectors=[".error"], screenshot_on_error=False)
    def body():
        return "result"

    with pytest.raises(AssertionError, match="检测到错误"):
        body()
