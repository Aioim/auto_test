"""
SmartLogin 启动参数语义（不启动真实浏览器，纯 monkeypatch）。

锁住两个容易回退的约定：
- ``start_browser()`` 不传 ``headless`` 时必须传 None，交给 launch_browser 读配置
  （之前默认写死 False，配置里 ``browser.headless: true`` 对它无效）
- ``launch_browser(headless=None)`` 必须回落到 ``settings.browser.headless``
"""

from __future__ import annotations

import pytest

import auth.smart_login as smart_login_module
from auth.smart_login import SmartLogin
from config import settings
from core.browser_launcher import launch_browser


class _FakeBrowserType:
    """只记录 launch 入参，不真的启动浏览器"""

    def __init__(self):
        self.calls: list[dict] = []

    def launch(self, **kwargs):
        self.calls.append(kwargs)
        return object()


class _FakePlaywright:
    def __init__(self):
        self.chromium = _FakeBrowserType()


class _FakePlaywrightManager:
    def start(self):
        return _FakePlaywright()


@pytest.fixture
def launch_calls(monkeypatch) -> list[dict]:
    """拦截 smart_login 内部的 launch_browser 与 sync_playwright"""
    calls: list[dict] = []

    def fake_launch(playwright, headless=None, extra_args=None):
        calls.append({"headless": headless, "extra_args": extra_args})
        return object()

    monkeypatch.setattr(smart_login_module, "launch_browser", fake_launch)
    monkeypatch.setattr(smart_login_module, "sync_playwright", lambda: _FakePlaywrightManager())
    return calls


def test_start_browser_defaults_to_config(launch_calls):
    """无参调用应传 headless=None（跟随配置），而不是写死 False"""
    SmartLogin("u", "p").start_browser()

    assert len(launch_calls) == 1
    assert launch_calls[0]["headless"] is None
    assert "--no-sandbox" in launch_calls[0]["extra_args"]


def test_start_browser_explicit_headless_overrides(launch_calls):
    SmartLogin("u", "p").start_browser(headless=True)

    assert launch_calls[0]["headless"] is True


def test_launch_browser_follows_config_when_headless_is_none(monkeypatch):
    monkeypatch.setattr(settings.browser, "headless", True)
    fake = _FakePlaywright()

    launch_browser(fake, headless=None)

    assert fake.chromium.calls[-1]["headless"] is True


def test_launch_browser_explicit_headless_wins_over_config(monkeypatch):
    monkeypatch.setattr(settings.browser, "headless", False)
    fake = _FakePlaywright()

    launch_browser(fake, headless=True)

    assert fake.chromium.calls[-1]["headless"] is True
