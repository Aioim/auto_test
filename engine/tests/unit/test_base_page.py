"""
BasePage 行为回归测试（真实浏览器，无需登录态）

覆盖的是"改错了会静默失效"的几处关键语义：
- assert_visible / assert_hidden 必须真的等待（走 expect，而不是被忽略 timeout 的 is_visible）
- find 的超时是总预算，不是"每次尝试都等满 timeout"
- exists 遇到多匹配 / 非法选择器必须返回 bool，不能崩
- expect_* 快捷方法必须把 timeout 透传给 Playwright（默认 5s 会与配置脱节）
- 截图目录必须读 visual.screenshot_dir，而不是回落到相对路径
- frame_context 必须 yield Frame，并在上下文中拦住 Page 级 API

浏览器不可用（未执行 playwright install）时整体跳过，不让 CI 变红。
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest

from config import settings
from core.browser_launcher import BrowserLaunchError, launch_browser
from pages.base_page import (
    BasePage,
    ElementNotFoundError,
    FrameContextUnsupportedError,
)

HTML = """
<style>.hide{display:none}</style>
<div id="late" class="hide">late</div>
<div id="gone">gone</div>
<input id="name" type="text">
<input id="secret_password" type="password">
<select id="sel">
  <option value="a">选项A</option>
  <option value="b">选项B</option>
</select>
<input type="checkbox" id="cb">
<div class="multi">1</div><div class="multi">2</div>
<iframe name="inner" srcdoc="<div id='in'>frame-text</div>"></iframe>
<button id="alert-btn" onclick="alert('hi')">alert</button>
<table id="user-table">
  <thead><tr><th>Name</th><th>Dept</th><th>Note</th></tr></thead>
  <tbody>
    <tr><td>张三</td><td>测试部</td><td>备注测试部</td></tr>
    <tr><td>李四</td><td>产品部</td><td>测试部</td></tr>
  </tbody>
</table>
<script>
setTimeout(() => document.querySelector('#late').classList.remove('hide'), 350);
setTimeout(() => { document.querySelector('#gone').remove(); }, 300);
</script>
"""


# ==================== fixtures ====================
@pytest.fixture(scope="session")
def browser(playwright):
    """
    用共享的 launch_browser 启动，自带「本机 Edge / Chrome」回退。

    与 e2e 的区别：单测不需要登录态，浏览器起不来时整体 skip，
    不让没装浏览器的环境变红。

    ``playwright`` 来自 tests/conftest.py 的会话级 fixture：同一线程里
    嵌套两个 sync_playwright 会报错，必须共用。
    """
    try:
        browser = launch_browser(playwright, headless=True)
    except BrowserLaunchError as e:
        pytest.skip(f"无法启动浏览器（未安装或无可用通道）: {e}")
    yield browser
    browser.close()


@pytest.fixture(scope="session")
def context(browser):
    """
    整个会话复用一个 context。

    注意：本机 Edge 通道下每多一个 context，session 结束时的 browser.close()
    就要多等约 2s（16 个 context 直接 30s+）。这些用例只依赖 DOM，不需要
    cookie/storage 隔离，所以共用 context、每个用例新开 page 就够了。
    """
    ctx = browser.new_context()
    yield ctx
    ctx.close()


@pytest.fixture
def bp(context) -> Iterator[BasePage]:
    page = context.new_page()
    page.set_content(HTML)
    base_page = BasePage(page)
    # 测试用更短的超时，避免负向用例拖慢套件
    base_page.DEFAULT_TIMEOUT = 3000
    yield base_page
    page.close()


# ==================== 超时口径 ====================
def test_default_timeout_comes_from_config(context):
    base_page = BasePage(context.new_page())  # 不覆盖默认值，验证配置联动
    assert settings.get("timeouts.element_wait") == base_page.DEFAULT_TIMEOUT
    assert settings.get("timeouts.navigation") == base_page.DEFAULT_NAV_TIMEOUT


def test_expect_shortcuts_forward_timeout_and_message(monkeypatch, bp: BasePage):
    """expect_* 必须显式透传 timeout，message 必须交给 expect() 而不是断言方法"""
    calls: list[tuple[str, str | None, int | None]] = []

    class _Recorder:
        def __init__(self, message: str | None):
            self.message = message

        def to_be_visible(self, *, timeout=None):
            calls.append(("to_be_visible", self.message, timeout))

    monkeypatch.setattr(
        "pages.mixins.assertions.playwright_expect",
        lambda actual, message=None: _Recorder(message),
    )

    bp.expect_visible("#name")
    assert calls[-1] == ("to_be_visible", None, bp.DEFAULT_TIMEOUT)

    bp.assert_visible("#name", message="自定义提示")
    assert calls[-1] == ("to_be_visible", "自定义提示", bp.DEFAULT_TIMEOUT)


# ==================== find / exists ====================
def test_find_uses_total_budget_not_per_attempt(bp: BasePage):
    started = time.monotonic()
    with pytest.raises(ElementNotFoundError):
        bp.find("#not-exist", timeout=400, retries=3)
    elapsed = time.monotonic() - started
    # 老实现是 3 × 400ms 再叠加退避；预算制应明显短于 1.5s
    assert elapsed < 1.5, f"find 耗时 {elapsed:.2f}s，超时预算没有生效"


def test_find_rejects_unknown_kwargs(bp: BasePage):
    # 删掉 **kwargs 后，拼错的参数必须立刻报错，而不是被静默丢弃
    with pytest.raises(TypeError):
        bp.find("#name", strict=True)  # type: ignore[call-arg]  # 故意传未知参数


def test_exists_handles_multiple_matches(bp: BasePage):
    assert bp.exists(".multi") is True
    assert bp.count(".multi") == 2


def test_exists_returns_false_on_invalid_selector(bp: BasePage):
    # 非法选择器抛的是 Playwright Error（不是 TimeoutError），exists 不能崩
    assert bp.exists(">>>not-a-selector") is False


# ==================== 断言真的会等待 ====================
def test_assert_visible_waits_for_late_element(bp: BasePage):
    # #late 350ms 后才显示：老实现（is_visible，timeout 被忽略）会立即失败
    bp.assert_visible("#late", timeout=2000)


def test_assert_hidden_waits_until_element_is_removed(bp: BasePage):
    # #gone 300ms 后从 DOM 移除：老实现可能在元素还在时假通过
    bp.assert_hidden("#gone", timeout=2000)


def test_assert_text_and_not_exists(bp: BasePage):
    bp.assert_text(".multi", "1", timeout=1000)
    bp.assert_not_exists("#ghost", timeout=300)


# ==================== 表单能力 ====================
def test_check_uncheck_set_checked(bp: BasePage):
    bp.check("#cb")
    assert bp.is_checked("#cb") is True
    bp.uncheck("#cb")
    assert bp.is_checked("#cb") is False
    bp.set_checked("#cb", True)
    assert bp.is_checked("#cb") is True


def test_input_value_and_select_by_label(bp: BasePage):
    bp.fill("#name", "hello")
    assert bp.input_value("#name") == "hello"
    assert bp.select_option("#sel", label="选项B") == ["b"]
    assert bp.input_value("#sel") == "b"


def test_sensitive_value_is_masked_in_log_description(bp: BasePage):
    # 密码框按选择器自动识别为敏感，日志里只应出现掩码
    description = bp._describe_value("#secret_password", "p@ssw0rd-123456", None)
    assert "p@ssw0rd-123456" not in description
    assert "*" in description
    # 非敏感字段保留可读值（截断到 50 字符）
    assert bp._describe_value("#name", "hello", None) == "hello"


# ==================== 截图 ====================
def test_screenshot_on_failure_uses_configured_dir(monkeypatch, bp: BasePage, tmp_path: Path):
    original_get = settings.get

    def fake_get(path: str, default=None):
        if path == "visual.screenshot_dir":
            return str(tmp_path)
        return original_get(path, default)

    monkeypatch.setattr(settings, "get", fake_get)

    saved = bp.screenshot_on_failure("用例 失败/名称")
    assert saved is not None
    path = Path(saved)
    assert path.parent == tmp_path
    assert path.exists()
    # 文件名必须被清洗（不能残留 / 与空格）
    assert re.fullmatch(r"[\w\-\u4e00-\u9fff]+\.png", path.name)


# ==================== Frame / Dialog ====================
def test_frame_context_yields_frame_and_guards_page_api(bp: BasePage):
    with bp.frame_context(frame_name="inner") as frame:
        assert frame is not None
        assert bp.text("#in") == "frame-text"
        with pytest.raises(FrameContextUnsupportedError):
            bp.goto("/relative-path")

    # 退出后必须恢复成原来的 Page
    assert bp.current_url().startswith("about:")


def test_expect_dialog_records_message_and_accepts(bp: BasePage):
    with bp.expect_dialog() as dialog:
        bp.click("#alert-btn", timeout=2000)
    assert dialog["message"] == "hi"
    assert dialog["type"] == "alert"


def test_repr_survives_closed_page(context, monkeypatch):
    page = context.new_page()
    base_page = BasePage(page)
    page.close()
    # 关闭后 current_url() 在部分 Playwright 版本仍返回 about:blank；
    # 直接模拟它抛错，验证 repr 真的走了 <closed> 兜底分支
    monkeypatch.setattr(BasePage, "current_url", lambda self: (_ for _ in ()).throw(RuntimeError("closed")))
    assert repr(base_page) == "<BasePage url=<closed>>"


# ==================== 语义修正回归 ====================
def test_is_disabled_distinguishes_missing_from_disabled(bp: BasePage):
    """ "元素不存在"不等于"元素被禁用"。

    旧实现 is_disabled = not is_enabled，而 is_enabled 在元素缺失时返回 False，
    于是"断言按钮应禁用"在按钮压根不存在时也会通过。现在缺元素必须显式报错，
    让调用方无法把"不存在"当成"禁用/可用"。
    """
    with pytest.raises(ElementNotFoundError):
        bp.is_disabled("#no-such-element")

    # 可交互元素
    assert bp.is_disabled("#name") is False

    # 真正被禁用的元素
    bp.page.eval_on_selector("#name", "el => el.disabled = true")
    assert bp.is_disabled("#name") is True
    bp.page.eval_on_selector("#name", "el => el.disabled = false")
    assert bp.is_disabled("#name") is False


def test_download_file_raises_instead_of_returning_none(monkeypatch):
    """download.path() 为 None 时必须抛错，而不是返回 None 却声明 -> str"""
    from unittest.mock import MagicMock, patch

    from pages.base_page import DownloadError

    page = MagicMock()
    base_page = BasePage(page)

    download = MagicMock()
    download.path.return_value = None
    download.suggested_filename = "report.csv"

    class _FakeDownloadInfo:
        value = download

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    with patch.object(page, "expect_download", return_value=_FakeDownloadInfo()):
        monkeypatch.setattr(base_page, "click", lambda *a, **k: None)
        with pytest.raises(DownloadError):
            base_page.download_file("#download-btn")


# ==================== find 预算 / 下载 / 脱敏 ====================
def test_find_retries_within_total_budget():
    """retries 必须真的生效：旧实现在第一次尝试就吃满全部预算。"""
    from unittest.mock import MagicMock

    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

    page = MagicMock()
    page.locator.return_value.first.wait_for.side_effect = PlaywrightTimeoutError("nope")
    base_page = BasePage(page)

    with pytest.raises(ElementNotFoundError):
        base_page.find("#x", timeout=300, retries=3, initial_delay=0.01, backoff_factor=1.0)

    assert page.locator.return_value.first.wait_for.call_count == 3


def test_download_file_to_returns_real_saved_path(tmp_path):
    from unittest.mock import MagicMock, patch

    target = tmp_path / "报告.csv"
    page = MagicMock()
    base_page = BasePage(page)

    download = MagicMock()
    download.suggested_filename = "报告.csv"
    download.save_as.side_effect = lambda path: Path(path).write_text("ok", encoding="utf-8")

    class _FakeDownloadInfo:
        value = download

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    with patch.object(page, "expect_download", return_value=_FakeDownloadInfo()):
        result = base_page.download_file_to("#download-btn", str(target))

    assert result == str(target)
    assert target.read_text(encoding="utf-8") == "ok"


def test_download_file_to_raises_when_file_missing(tmp_path):
    from unittest.mock import MagicMock, patch

    from pages.base_page import DownloadError

    target = tmp_path / "missing.csv"
    page = MagicMock()
    base_page = BasePage(page)

    download = MagicMock()
    download.suggested_filename = "missing.csv"
    download.save_as.return_value = None  # 什么也没写

    class _FakeDownloadInfo:
        value = download

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    with (
        patch.object(page, "expect_download", return_value=_FakeDownloadInfo()),
        pytest.raises(DownloadError, match="目标文件不存在"),
    ):
        base_page.download_file_to("#download-btn", str(target))


def test_send_request_masks_secrets_in_logs():
    import logging
    from unittest.mock import MagicMock

    from logger import logger as app_logger

    page = MagicMock()
    page.request.request.return_value = MagicMock(status=200)
    base_page = BasePage(page)

    records: list[logging.LogRecord] = []

    class _Capture(logging.Handler):
        def emit(self, record):
            records.append(record)

    handler = _Capture()
    old_level = app_logger.level
    app_logger.addHandler(handler)
    app_logger.setLevel(logging.DEBUG)
    try:
        base_page.send_request("POST", "https://example.com/login", data={"password": "top-secret"})
    finally:
        app_logger.removeHandler(handler)
        app_logger.setLevel(old_level)

    assert records
    assert all("top-secret" not in record.getMessage() for record in records)


def test_mask_payload_masks_nested_secrets():
    from pages.base_page import _mask_payload

    text = _mask_payload({"password": "top-secret", "nested": {"token": "abc123"}, "n": 1})

    assert "top-secret" not in text
    assert "abc123" not in text


def test_capture_requests_masks_post_data():
    from unittest.mock import MagicMock

    class _EventPage:
        def __init__(self):
            self.handlers: dict[str, list[Any]] = {"request": [], "response": []}

        def on(self, event, handler):
            self.handlers[event].append(handler)

        def remove_listener(self, event, handler):
            self.handlers[event].remove(handler)

    page = _EventPage()
    base_page = BasePage(cast(Any, page))

    with base_page.capture_requests("api") as captured:
        request = MagicMock()
        request.url = "https://example.com/api/login"
        request.method = "POST"
        request.headers = {}
        request.post_data = '{"password": "top-secret"}'
        for handler in list(page.handlers["request"]):
            handler(request)

    assert captured
    assert "top-secret" not in captured[0]["post_data"]


def test_table_helper_filters_by_resolved_column(bp: BasePage):
    """``{"name": "张三", "dept": "测试部"}`` 不能被备注列里的"测试部"误命中。"""
    helper = bp.table_helper("#user-table tr")

    row = helper.get_row_locator({"name": "张三", "dept": "测试部"})

    assert row.count() == 1


# ==================== 批次 C：页面层语义 ====================
def test_text_returns_first_of_multiple_matches(bp: BasePage):
    """find 等的是 first，text 也必须取 first，否则多结果页触发 strict violation"""
    assert bp.text(".multi") == "1"
    assert bp.text_content(".multi") == "1"
    assert bp.all_texts(".multi") == ["1", "2"]


def test_is_checked_raises_when_element_missing(bp: BasePage):
    """元素不存在不能伪装成"未勾选"，否则 assert not is_checked 会假通过"""
    with pytest.raises(ElementNotFoundError):
        bp.is_checked("#not-exist", timeout=200)


def test_local_storage_write_returns_written_value():
    """写入应返回写入值（旧实现 docstring 说返回原值、实际返回 None）"""

    class _StoragePage:
        def __init__(self) -> None:
            self.store: dict[str, str] = {}

        def evaluate(self, expression, arg=None):
            if "getItem" in expression:
                return self.store.get(arg)
            key, value = arg
            self.store[key] = value
            return None

    page = BasePage(cast(Any, _StoragePage()))

    assert page.local_storage("probe_key", "probe_value") == "probe_value"
    assert page.local_storage("probe_key") == "probe_value"


def test_frame_context_cannot_nest(bp: BasePage):
    """嵌套 frame_context 应抛 FrameContextUnsupportedError，而不是 AttributeError"""
    with bp.frame_context(frame_name="inner"):  # noqa: SIM117 - 必须在外层上下文内再进一次
        with pytest.raises(FrameContextUnsupportedError):
            with bp.frame_context(frame_name="inner"):
                pass


def test_title_requires_page_context(bp: BasePage):
    with bp.frame_context(frame_name="inner"), pytest.raises(FrameContextUnsupportedError):
        bp.title()
