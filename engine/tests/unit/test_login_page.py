"""
login_page 登录流程单测（不启动浏览器）

覆盖：
- 需要跳转登录页 / 已在登录页
- 提交后 URL 变化 = 登录成功；仍停留 = 失败并留存现场
- 未配置登录地址时报错
- login_config 里的自定义选择器与「记住我」
- 未知参数不再被 **kwargs 静默吞掉

用替身 Page 记录调用，真实浏览器路径由 e2e 覆盖。
"""

from __future__ import annotations

import importlib
from typing import Any, cast

import pytest
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

# 注意：不能写 `import pages.components.login_page as login_module` ——
# pages.components.__init__ 把同名属性重绑定成了**函数**，这种写法会拿到函数。
login_module = importlib.import_module("pages.components.login_page")
from pages.components.login_page import login_page  # noqa: E402


class FakePage:
    """只实现 login_page 用到的最小 Page 接口"""

    def __init__(self, url: str = "https://example.com/") -> None:
        self.url = url
        self.calls: list[tuple[str, tuple, dict]] = []
        self.form_visible = True
        self.indicator_visible = False
        # 模拟 SSO/服务端重定向：goto(login) 之后实际停在已登录页面
        self.redirect_after_goto: str | None = None
        # 重定向后是否出现用户菜单（= 已登录）
        self.show_indicator_after_redirect = False
        # 点击提交后页面跳到哪里（与登录页相同 = 登录失败）
        self.url_after_submit: str | None = "https://example.com/home"

    def goto(self, url: str, **kwargs) -> None:
        self.calls.append(("goto", (url,), kwargs))
        self.url = self.redirect_after_goto or url
        if self.redirect_after_goto and self.show_indicator_after_redirect:
            self.indicator_visible = True

    def wait_for_selector(self, selector: str, **kwargs) -> None:
        self.calls.append(("wait_for_selector", (selector,), kwargs))
        if (selector == "#username" or selector.endswith("user")) and not self.form_visible:
            raise PlaywrightTimeoutError(f"timeout waiting for {selector}")
        if not self.indicator_visible and "avatar" in selector:
            raise PlaywrightTimeoutError(f"timeout waiting for {selector}")

    def fill(self, selector: str, value: str) -> None:
        self.calls.append(("fill", (selector, value), {}))

    def click(self, selector: str) -> None:
        self.calls.append(("click", (selector,), {}))
        if self.url_after_submit:
            self.url = self.url_after_submit

    def check(self, selector: str) -> None:
        self.calls.append(("check", (selector,), {}))

    def names(self) -> list[str]:
        return [c[0] for c in self.calls]

    def find(self, name: str) -> tuple:
        for call_name, args, kwargs in self.calls:
            if call_name == name:
                return args, kwargs
        raise AssertionError(f"没有调用 {name}；实际调用: {self.names()}")


class FakeSettings:
    def __init__(
        self,
        base_url: str = "https://example.com",
        login_url: str = "",
        login_config: dict | None = None,
    ):
        self.base_url = base_url
        self.login_url = login_url
        self.login_config = login_config or {}
        self.env = "beta"


def _page(fake: FakePage) -> Any:
    """FakePage 只实现 login_page 用到的接口；类型上按 Page 传入测试替身。"""
    return cast(Any, fake)


@pytest.fixture(autouse=True)
def fake_settings(monkeypatch):
    """默认配置：无自定义 login_config"""
    monkeypatch.setattr(login_module, "settings", FakeSettings())
    return login_module.settings


def test_navigates_fills_and_submits(fake_settings):
    page = FakePage(url="https://example.com/home")

    login_page(_page(page), "alice", "secret")

    assert page.find("goto")[0] == ("https://example.com/login",)
    assert page.find("fill")[0] == ("#username", "alice")
    assert page.find("click")[0] == ("button[type=submit]",)


def test_skips_navigation_when_already_on_login_page(fake_settings):
    page = FakePage(url="https://example.com/login")

    login_page(_page(page), "alice", "secret")

    assert "goto" not in page.names()


def test_already_logged_in_returns_before_navigation(fake_settings):
    """首页已出现用户菜单 = 已有会话，连登录页都不该跳"""
    page = FakePage(url="https://example.com/home")
    page.indicator_visible = True

    login_page(_page(page), "alice", "secret")

    assert "goto" not in page.names()
    assert "fill" not in page.names()
    assert "click" not in page.names()


def test_redirect_back_from_login_page_returns_early(fake_settings):
    """访问登录页后被服务端直接重定向回站内页面 = 已有会话，不应再填表"""
    page = FakePage(url="https://example.com/home")
    page.redirect_after_goto = "https://example.com/dashboard"
    page.show_indicator_after_redirect = True

    login_page(_page(page), "alice", "secret")

    assert page.find("goto")[0] == ("https://example.com/login",)
    assert "fill" not in page.names()
    assert "click" not in page.names()


def test_login_failure_raises_and_takes_screenshot(monkeypatch, fake_settings):
    """提交后仍停在登录页 = 登录失败（旧实现会静默返回成功）"""
    page = FakePage(url="https://example.com/login")
    page.url_after_submit = None  # 点击后 URL 不变

    saved: list[str] = []
    monkeypatch.setattr(login_module, "save_failure_screenshot", lambda pg, name: saved.append(name))

    with pytest.raises(RuntimeError, match="登录未成功"):
        login_page(_page(page), "alice", "secret", timeout=50)

    assert saved == ["login_failed_beta"]


def test_missing_form_saves_screenshot_and_raises(monkeypatch, fake_settings):
    page = FakePage(url="https://example.com/login")
    page.form_visible = False

    saved: list[str] = []
    monkeypatch.setattr(login_module, "save_failure_screenshot", lambda pg, name: saved.append(name))

    with pytest.raises(RuntimeError, match="登录表单未加载"):
        login_page(_page(page), "alice", "secret")

    assert saved and "login_form_missing" in saved[0]


def test_missing_login_url_raises(monkeypatch):
    monkeypatch.setattr(login_module, "settings", FakeSettings(base_url=""))
    page = FakePage(url="about:blank")

    with pytest.raises(RuntimeError, match="未配置登录地址"):
        login_page(_page(page), "alice", "secret")


def test_unknown_kwarg_is_rejected(fake_settings):
    """**kwargs 已删除：拼错参数要立刻 TypeError，而不是静默无效"""
    page = FakePage(url="https://example.com/login")

    with pytest.raises(TypeError):
        login_page(_page(page), "alice", "secret", remember_me=True)  # type: ignore[call-arg]


def test_env_specific_selectors_and_remember_me(monkeypatch):
    monkeypatch.setattr(
        login_module,
        "settings",
        FakeSettings(
            login_config={
                "beta": {
                    "url": "https://example.com/signin",
                    "username_selector": "#user",
                    "password_selector": "#pass",
                    "submit_selector": "#submit",
                    "remember_me_selector": "#remember",
                }
            }
        ),
    )
    page = FakePage(url="https://example.com/")

    login_page(_page(page), "alice", "secret", env="beta")

    assert page.find("goto")[0] == ("https://example.com/signin",)
    assert ("#user", "alice") in [args for name, args, _ in page.calls if name == "fill"]
    assert ("#remember",) in [args for name, args, _ in page.calls if name == "check"]
    assert page.find("click")[0] == ("#submit",)
