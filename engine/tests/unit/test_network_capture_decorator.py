"""``core.network_capture.network_capture`` 装饰器回归（假 Page，不启动浏览器）。

该装饰器是文档化的公共 API，但仓库内没有调用方；用假对象锁住三条路径：
- 直接传 Page：返回捕获列表
- ``return_original=True``：返回 ``(captured, original_result)``
- 实例方法：从 ``self.page``（或自定义 ``page_attr``）取 Page
- 配置拆分：构造参数留给 NetworkCapture，capture 参数留给 ``capture()``
"""

from __future__ import annotations

from typing import Literal

import pytest

import core.network_capture as nc


class FakePage:
    def __init__(self) -> None:
        self.url = "https://example.test"
        self.filled: list[tuple[str, str]] = []

    def fill(self, selector: str, value: str) -> None:
        self.filled.append((selector, value))


class FakeCapture:
    instances: list[FakeCapture] = []

    def __init__(self, page, **config) -> None:
        self.page = page
        self.config = config
        self.capture_params: dict = {}
        self.action_ran = False
        FakeCapture.instances.append(self)

    def __enter__(self) -> FakeCapture:
        return self

    def __exit__(self, *exc_info) -> Literal[False]:
        return False

    def capture(self, action, **params):
        self.capture_params = params
        action()
        self.action_ran = True
        return [{"url": self.page.url, "status": 200}]


@pytest.fixture
def patched(monkeypatch):
    FakeCapture.instances = []
    monkeypatch.setattr(nc, "Page", FakePage)
    monkeypatch.setattr(nc, "NetworkCapture", FakeCapture)
    attachments: list[tuple] = []
    monkeypatch.setattr(nc, "attach_json", lambda data, name=None: attachments.append((data, name)))

    def run(func, *args, **kwargs):
        return func(*args, **kwargs)

    return run, attachments


def test_decorator_returns_capture_list(patched):
    run, attachments = patched
    page = FakePage()

    @nc.network_capture(page, url_filters="*/api/*")
    def action():
        page.fill("#q", "demo")
        return "ignored"

    captured = action()

    assert captured == [{"url": page.url, "status": 200}]
    assert page.filled == [("#q", "demo")]
    assert FakeCapture.instances[0].config["url_filters"] == "*/api/*"
    assert attachments and attachments[0][1].startswith("Network_Capture_")


def test_decorator_return_original_returns_tuple(patched):
    run, _ = patched

    @nc.network_capture(FakePage(), return_original=True)
    def action():
        return 42

    captured, result = action()

    assert captured[0]["status"] == 200
    assert result == 42


def test_decorator_on_instance_method_uses_self_page(patched):
    run, _ = patched

    class PageObject:
        def __init__(self) -> None:
            self.page = FakePage()

        @nc.network_capture()
        def do_login(self, username, password):
            self.page.fill("#username", username)
            self.page.fill("#password", password)

    obj = PageObject()
    captured = obj.do_login("alice", "hunter2")

    assert captured[0]["url"] == obj.page.url
    assert obj.page.filled == [("#username", "alice"), ("#password", "hunter2")]


def test_decorator_custom_page_attr(patched):
    run, _ = patched

    class PageObject:
        def __init__(self) -> None:
            self.browser = FakePage()

        @nc.network_capture(page_attr="browser")
        def search(self):
            return "ok"

    obj = PageObject()
    assert obj.search()[0]["url"] == obj.browser.url
    assert FakeCapture.instances[0].page is obj.browser


def test_decorator_rejects_instance_without_page(patched):
    run, _ = patched

    class NoPage:
        @nc.network_capture()
        def action(self):
            return None

    with pytest.raises(TypeError, match="page"):
        NoPage().action()


def test_decorator_splits_capture_params_from_constructor_config(patched):
    run, _ = patched
    page = FakePage()

    @nc.network_capture(page, url_filters="x", parse_json=True, timeout=1234, ensure_response_body=False)
    def action():
        return None

    action()

    capture = FakeCapture.instances[0]
    assert capture.config == {"url_filters": "x", "parse_json": True}
    assert capture.capture_params == {"timeout": 1234, "ensure_response_body": False}
