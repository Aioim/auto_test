"""浏览器启动回退/错误分类回归（不启动真实浏览器）。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import core.browser_launcher as launcher
from core.browser_launcher import BrowserLaunchError, launch_browser


class _FakeBrowserType:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.errors: list[Exception] = []

    def launch(self, **kwargs):
        self.calls.append(kwargs)
        if self.errors:
            raise self.errors.pop(0)
        return f"browser:{kwargs.get('channel')}"


def _playwright(browser_type: _FakeBrowserType):
    return SimpleNamespace(chromium=browser_type, firefox=browser_type, webkit=browser_type)


def _settings(**overrides):
    values = {
        "type": "chromium",
        "headless": True,
        "slow_mo": 0,
        "args": [],
        "channel": None,
        "executable_path": None,
    }
    values.update(overrides)
    return SimpleNamespace(browser=SimpleNamespace(**values))


def test_missing_bundled_binary_falls_back_to_local_edge(monkeypatch):
    browser_type = _FakeBrowserType()
    browser_type.errors = [RuntimeError("Executable doesn't exist at ...")]
    monkeypatch.setattr(launcher, "settings", _settings())

    browser = launch_browser(_playwright(browser_type), headless=True)

    assert browser == "browser:msedge"
    assert [call.get("channel") for call in browser_type.calls] == [None, "msedge"]


def test_invalid_launch_argument_is_not_misdiagnosed_as_missing_binary(monkeypatch):
    browser_type = _FakeBrowserType()
    browser_type.errors = [RuntimeError("Unknown argument: --typo")]
    monkeypatch.setattr(launcher, "settings", _settings())

    with pytest.raises(BrowserLaunchError, match="参数/协议错误"):
        launch_browser(_playwright(browser_type), headless=True)

    # 参数错误对所有 channel 都一样，不应继续尝试 Edge/Chrome
    assert len(browser_type.calls) == 1


def test_type_error_from_bad_kwargs_is_fatal(monkeypatch):
    browser_type = _FakeBrowserType()
    browser_type.errors = [TypeError("unexpected keyword argument 'bogus'")]
    monkeypatch.setattr(launcher, "settings", _settings())

    with pytest.raises(BrowserLaunchError, match="启动参数/协议错误"):
        launch_browser(_playwright(browser_type), headless=True)

    assert len(browser_type.calls) == 1


def test_explicit_executable_path_is_used_without_channel_guessing(monkeypatch):
    browser_type = _FakeBrowserType()
    monkeypatch.setattr(launcher, "settings", _settings(executable_path="C:/browsers/chrome.exe"))

    browser = launch_browser(_playwright(browser_type), headless=True)

    assert browser == "browser:None"
    assert len(browser_type.calls) == 1
    assert browser_type.calls[0]["executable_path"] == "C:/browsers/chrome.exe"
    assert "channel" not in browser_type.calls[0]


def test_all_candidates_failing_reports_each_attempt(monkeypatch):
    browser_type = _FakeBrowserType()
    browser_type.errors = [
        RuntimeError("Executable doesn't exist at chromium"),
        RuntimeError("Chromium distribution 'msedge' is not found"),
        RuntimeError("Chromium distribution 'chrome' is not found"),
    ]
    monkeypatch.setattr(launcher, "settings", _settings())

    with pytest.raises(BrowserLaunchError) as excinfo:
        launch_browser(_playwright(browser_type), headless=True)

    message = str(excinfo.value)
    assert "playwright 自带" in message
    assert "msedge" in message
    assert "chrome" in message
    assert "playwright install chromium" in message
