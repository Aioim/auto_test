"""NetworkCapture 行为回归测试（FakePage，不启动浏览器）。

覆盖 B10 的四处问题：
- 捕获窗口起点不再 `_clear_data()`，窗口内返回的慢接口响应不会丢
- `auto_attach` 默认 False，`capture()` 结束自动注销监听器
- 构造参数 `binary_mime_types` 真正生效
- 异常路径把 exc_info 传给 `expect_response.__exit__`，才能 cancel future
"""

from __future__ import annotations

import time
from typing import Any

import pytest
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from core.network_capture import NetworkCapture


class FakeRequest:
    def __init__(self, url: str):
        self.url = url
        self.method = "GET"
        self.headers: dict[str, str] = {}
        self.post_data = None
        self.redirected_from = None


class FakeResponse:
    def __init__(self, request: FakeRequest, status: int = 200, body: str = "{}"):
        self.request = request
        self.url = request.url
        self.status = status
        self.status_text = "OK"
        self.headers: dict[str, str] = {"content-type": "application/json"}
        self._body = body

    def text(self) -> str:
        return self._body


class FakeFuture:
    @property
    def value(self):
        raise PlaywrightTimeoutError("no matching response")


class FakeCM:
    def __init__(self):
        self.exit_args: tuple | None = None

    def __enter__(self):
        return FakeFuture()

    def __exit__(self, *args):
        self.exit_args = args
        return False


class FakePage:
    def __init__(self):
        self.listeners: dict[str, list] = {}
        self.cms: list[Any] = []

    def on(self, event: str, handler) -> None:
        self.listeners.setdefault(event, []).append(handler)

    def remove_listener(self, event: str, handler) -> None:
        self.listeners.get(event, []).remove(handler)

    def expect_response(self, predicate, timeout=None):
        cm = FakeCM()
        self.cms.append(cm)
        return cm

    def listener_count(self) -> int:
        return sum(len(handlers) for handlers in self.listeners.values())


def test_auto_attach_is_disabled_by_default_and_capture_cleans_up():
    page = FakePage()
    cap = NetworkCapture(page)

    assert page.listener_count() == 0

    cap.capture(lambda: None, wait_for_responses=None)
    assert page.listener_count() == 0


def test_constructor_binary_mime_types_is_used():
    cap = NetworkCapture(
        FakePage(),
        binary_mime_types={"text/x-custom"},
    )

    assert cap._is_binary_content("text/x-custom; charset=utf-8") is True
    # 旧实现读类常量，自定义集合永远不生效
    assert cap._is_binary_content("application/json") is False


def test_in_flight_slow_response_is_not_dropped():
    """请求在 capture 之前发出、响应落在窗口内时必须返回（慢接口场景）。"""
    page = FakePage()
    cap = NetworkCapture(page)
    cap.attach()

    request = FakeRequest("https://api.example.com/slow")
    cap._on_request(request)
    response = FakeResponse(request, status=503)

    def action():
        time.sleep(0.01)
        cap._on_response(response)

    entries = cap.capture(action, wait_for_responses=None)

    assert [entry["url"] for entry in entries] == ["https://api.example.com/slow"]
    assert entries[0]["status"] == 503


def test_pre_window_request_without_response_is_pruned():
    page = FakePage()
    cap = NetworkCapture(page)
    cap.attach()
    stale = FakeRequest("https://api.example.com/stale")
    cap._on_request(stale)

    assert cap.capture(lambda: None, wait_for_responses=None) == []
    assert stale not in cap.requests


def test_action_exception_is_passed_to_expect_response_exit():
    page = FakePage()
    cap = NetworkCapture(page)

    with pytest.raises(ValueError, match="boom"):
        cap.capture(
            lambda: (_ for _ in ()).throw(ValueError("boom")),
            wait_for_responses="*",
        )

    assert page.cms
    assert page.cms[0].exit_args is not None
    assert page.cms[0].exit_args[0] is ValueError
    assert page.listener_count() == 0


def test_second_capture_does_not_return_previous_entries():
    page = FakePage()
    cap = NetworkCapture(page)

    cap.capture(
        lambda: cap._on_request(FakeRequest("https://api.example.com/first")),
        wait_for_responses=None,
    )
    second = cap.capture(
        lambda: cap._on_request(FakeRequest("https://api.example.com/second")),
        wait_for_responses=None,
    )

    assert [entry["url"] for entry in second] == ["https://api.example.com/second"]


def test_explicit_wait_timeout_still_returns_entries():
    page = FakePage()
    cap = NetworkCapture(page)

    entries = cap.capture(lambda: None, wait_for_responses="*", timeout=10)

    assert entries == []
    assert page.cms and page.cms[0].exit_args is not None


class ValueFuture:
    def __init__(self, value):
        self._value = value

    @property
    def value(self):
        return self._value


class ValueCM:
    def __init__(self, response):
        self._response = response

    def __enter__(self):
        return ValueFuture(self._response)

    def __exit__(self, *args):
        return False


class ExplicitPage(FakePage):
    """expect_response 立即返回固定 response（用于验证显式响应配对）。"""

    def __init__(self, response: FakeResponse):
        super().__init__()
        self._response = response

    def expect_response(self, predicate, timeout=None):
        cm = ValueCM(self._response)
        self.cms.append(cm)
        return cm


def test_explicit_response_pairs_by_request_identity_not_url_and_method():
    """同一 URL+Method 调用两次时，显式响应不能把后一个 body 写到前一个条目。"""
    request_one = FakeRequest("https://api.example.com/dupe")
    request_two = FakeRequest("https://api.example.com/dupe")
    response_one = FakeResponse(request_one, status=201, body='{"n":1}')
    response_two = FakeResponse(request_two, status=202, body='{"n":2}')

    page = ExplicitPage(response_two)
    cap = NetworkCapture(page)
    cap.attach()
    cap._on_request(request_one)
    cap._on_request(request_two)

    def action():
        cap._on_response(response_one)
        cap._on_response(response_two)

    entries = cap.capture(action, wait_for_responses="*", timeout=100, settle_timeout=0)

    assert [entry["status"] for entry in entries] == [201, 202]
    assert [entry["response_body"] for entry in entries] == [{"n": 1}, {"n": 2}]


class DrainingPage(FakePage):
    """模拟 Playwright 事件派发：wait_for_timeout 期间 response 才到达。"""

    def __init__(self):
        super().__init__()
        self.waits = 0
        self.cap: NetworkCapture | None = None
        self.late_response: FakeResponse | None = None

    def wait_for_timeout(self, ms: int) -> None:
        self.waits += 1
        if self.waits == 2 and self.late_response is not None and self.cap is not None:
            self.cap._on_response(self.late_response)


def test_action_drains_slow_response_before_returning():
    page = DrainingPage()
    cap = NetworkCapture(page)
    page.cap = cap
    cap.attach()
    request = FakeRequest("https://api.example.com/late")
    page.late_response = FakeResponse(request, status=500)

    entries = cap.capture(lambda: cap._on_request(request), wait_for_responses=None)

    assert page.waits >= 2
    assert len(entries) == 1
    assert entries[0]["status"] == 500


def test_settle_timeout_zero_disables_draining():
    page = DrainingPage()
    cap = NetworkCapture(page)
    page.cap = cap
    cap.attach()
    request = FakeRequest("https://api.example.com/late")
    page.late_response = FakeResponse(request, status=500)

    entries = cap.capture(lambda: cap._on_request(request), wait_for_responses=None, settle_timeout=0)

    assert page.waits == 0
    assert "status" not in entries[0]


# ==================== P1 回归：传输层失败不能"无声通过" ====================
class FailedRequest(FakeRequest):
    def __init__(self, url: str, failure: str | None = "net::ERR_CONNECTION_RESET"):
        super().__init__(url)
        self.failure = failure


def test_request_failed_is_recorded_as_failure():
    page = FakePage()
    cap = NetworkCapture(page)
    cap.attach()
    request = FailedRequest("https://api.example.com/broken")

    def action():
        cap._on_request(request)
        cap._on_request_failed(request)

    entries = cap.capture(action, wait_for_responses=None, settle_timeout=0)

    assert len(entries) == 1
    entry = entries[0]
    assert entry["failed"] is True
    assert entry["ok"] is False
    assert entry["status"] is None
    assert "ERR_CONNECTION_RESET" in entry["failure_text"]
    assert NetworkCapture.failed_requests(entries) == [entries[0]]


def test_failed_request_does_not_block_drain():
    """失败请求永远等不到 response，不能让它把 settle 超时空等满"""
    page = DrainingPage()
    cap = NetworkCapture(page)
    page.cap = cap
    cap.attach()
    request = FailedRequest("https://api.example.com/broken")

    def action():
        cap._on_request(request)
        cap._on_request_failed(request)

    entries = cap.capture(action, wait_for_responses=None, settle_timeout=5000)

    assert page.waits == 0
    assert entries[0]["failed"] is True


def test_detach_removes_requestfailed_listener():
    page = FakePage()
    cap = NetworkCapture(page)
    cap.attach()

    assert "requestfailed" in page.listeners

    cap.detach()

    assert page.listener_count() == 0


def test_capture_default_does_not_wait_for_any_response():
    """默认不再等价于传 "*"：动作不发请求时不应该空等满 timeout"""
    page = FakePage()
    cap = NetworkCapture(page)

    assert cap.capture(lambda: None) == []
    assert page.cms == []
