"""
BaiduPage 页面对象层单测（不启动浏览器）

目的：页面对象层此前完全没有验证（``pytest --cov=pages`` 里 baidu_page.py
是 0%）。真实浏览器的覆盖交给 ``tests/e2e/test_baidu_search.py``，这里用
替身把"选择器是否被正确使用、调用顺序是否正确"锁死 —— 这类回归不会报错，
只会让用例在真实环境里假通过。
"""

from __future__ import annotations

from typing import Any, cast

import pytest

import pages.baidu_page as baidu_module
from pages.baidu_page import BaiduPage

# 模块级选择器常量都应有值（None/空串会让 Playwright 报奇怪的选择器错误）
SELECTOR_CONSTANTS = [
    "search_input",
    "search_button",
    "search_results",
    "first_result_title",
    "search_suggestions",
    "baidu_logo",
]


class _Stub:
    """用属性表替换 BasePage 的实际浏览器操作，记录调用"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple, dict]] = []
        self._returns: dict[str, Any] = {}

    def __getattr__(self, name: str):
        def _record(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            value = self._returns.get(name)
            return value() if callable(value) else value

        return _record

    def set_return(self, name: str, value: Any) -> None:
        self._returns[name] = value

    def names(self) -> list[str]:
        return [c[0] for c in self.calls]

    def find(self, name: str) -> tuple:
        for call_name, args, kwargs in self.calls:
            if call_name == name:
                return args, kwargs
        raise AssertionError(f"没有调用 {name}；实际调用: {self.names()}")


@pytest.fixture
def baidu(monkeypatch) -> tuple[BaiduPage, _Stub]:
    page = object()  # BasePage 只检查 page 不为 None
    obj = BaiduPage(cast(Any, page))
    stub = _Stub()
    for name in (
        "goto",
        "wait_for",
        "fill",
        "press",
        "exists",
        "text",
        "is_visible",
        "is_enabled",
        "is_disabled",
        "debug_info",
        "wait_for_timeout",
        "assert_visible",
        "assert_exists",
        "assert_text",
        "screenshot_on_failure",
        "all_texts",
    ):
        monkeypatch.setattr(obj, name, getattr(stub, name))
    return obj, stub


def test_selectors_are_defined():
    for name in SELECTOR_CONSTANTS:
        selector = getattr(baidu_module, name)
        assert isinstance(selector, str) and selector.strip(), f"{name} 选择器为空"


class TestOpen:
    def test_open_navigates_and_waits(self, baidu):
        obj, stub = baidu
        obj.open()

        args, kwargs = stub.find("goto")
        assert args == ("https://www.baidu.com",)

        args, kwargs = stub.find("wait_for")
        assert args == (baidu_module.search_input,)
        assert kwargs["state"] == "visible"
        assert kwargs["timeout"] == 10000


class TestSearch:
    def test_search_fills_presses_enter_and_waits_results(self, baidu):
        obj, stub = baidu
        stub.set_return("exists", False)  # 没有联想词

        obj.search("Playwright")

        assert stub.find("fill")[0] == (baidu_module.search_input, "Playwright")
        assert stub.find("press")[0] == (baidu_module.search_input, "Enter")
        args, kwargs = stub.find("wait_for")
        assert args == (baidu_module.search_results,)
        assert kwargs["state"] == "visible"
        # 联想词没出现时不应白等
        assert "wait_for_timeout" not in stub.names()

    def test_search_waits_suggestion_settle_when_present(self, baidu):
        obj, stub = baidu
        stub.set_return("exists", True)

        obj.search("Playwright")
        assert stub.find("wait_for_timeout")[0] == (300,)

    def test_search_with_keyboard_delegates(self, baidu):
        obj, stub = baidu
        stub.set_return("exists", False)

        obj.search_with_keyboard("abc")
        assert stub.find("fill")[0][1] == "abc"


class TestQueries:
    def test_get_first_result_title(self, baidu):
        obj, stub = baidu
        stub.set_return("text", "示例标题")

        assert obj.get_first_result_title() == "示例标题"
        assert stub.find("text")[0] == (baidu_module.first_result_title,)

    def test_has_search_results_uses_timeout(self, baidu):
        obj, stub = baidu
        stub.set_return("exists", True)

        assert obj.has_search_results() is True
        args, kwargs = stub.find("exists")
        assert args == (baidu_module.search_results,)
        assert kwargs["timeout"] == 3000

    def test_is_search_input_visible(self, baidu):
        obj, stub = baidu
        stub.set_return("is_visible", True)

        assert obj.is_search_input_visible() is True
        assert stub.find("is_visible")[0] == (baidu_module.search_input,)


class TestVerifyFlow:
    def test_success_path_asserts_logo_input_and_result(self, baidu):
        obj, stub = baidu
        stub.set_return("exists", False)

        obj.verify_search_flow("Playwright", "Playwright")

        names = stub.names()
        assert "goto" in names
        assert "assert_visible" in names
        assert "assert_exists" in names
        assert "assert_text" in names
        assert "screenshot_on_failure" not in names

    def test_failure_takes_screenshot_and_reraises(self, baidu):
        obj, stub = baidu

        def boom(*args, **kwargs):
            raise AssertionError("标题不匹配")

        obj.assert_text = boom  # type: ignore[method-assign]

        with pytest.raises(AssertionError, match="标题不匹配"):
            obj.verify_search_flow("Playwright", "不存在的文本")

        args, _ = stub.find("screenshot_on_failure")
        assert "search_verification_failed" in args[0]


def test_debug_search_elements_shape(baidu):
    obj, stub = baidu
    stub.set_return("exists", True)
    stub.set_return("is_visible", True)
    stub.set_return("is_enabled", True)
    stub.set_return("debug_info", {"count": 1})

    info = obj.debug_search_elements()

    assert set(info) == {"search_input", "search_button", "logo"}
    assert info["search_input"]["exists"] is True
    assert info["search_input"]["debug_info"] == {"count": 1}
    assert info["logo"]["exists"] is True
