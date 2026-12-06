"""ScreenshotHelper 公共 API 回归（假 Page，不启动浏览器）。

覆盖截图历史/导出、错误截图元数据、清理、base64、Allure 失败降级、
locator 缓存与目录解析等此前未被测试触达的路径。
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path

import pytest

import core.screenshot as screenshot_mod
from core.screenshot import ScreenshotHelper


class _Page:
    def __init__(self) -> None:
        self.screenshot_calls: list[dict] = []
        self.locator_calls: list[str] = []

    @property
    def url(self) -> str:
        return "https://example.test/page"

    def title(self) -> str:
        return "示例页面"

    def screenshot(self, **kwargs) -> bytes:
        self.screenshot_calls.append(kwargs)
        return b"fake-png-bytes"

    def locator(self, selector: str):
        self.locator_calls.append(selector)
        return f"locator:{selector}"


@pytest.fixture
def page() -> _Page:
    return _Page()


@pytest.fixture
def helper(page: _Page, tmp_path: Path) -> ScreenshotHelper:
    return ScreenshotHelper(page, screenshot_dir=tmp_path / "shots", enable_allure=False)


def test_take_error_screenshot_records_context_and_tags(helper: ScreenshotHelper):
    helper.set_context_tags({"suite": "smoke"})

    metadata = helper.take_error_screenshot("AssertionError", "test_login", "登录失败", add_timestamp=False)

    assert metadata.error_context["error_type"] == "AssertionError"
    assert metadata.error_context["function"] == "test_login"
    assert "smoke" in Path(metadata.filepath).name
    assert Path(metadata.filepath).exists()


def test_history_latest_and_export(helper: ScreenshotHelper, tmp_path: Path):
    first = helper.take_screenshot(name="one", add_timestamp=False)
    second = helper.take_screenshot(name="two", add_timestamp=False)

    assert [m.name for m in helper.get_history()] == ["one", "two"]
    assert helper.get_latest_screenshot() is second

    export = tmp_path / "history.json"
    helper.export_history(export)

    records = json.loads(export.read_text(encoding="utf-8"))
    assert [r["name"] for r in records] == ["one", "two"]
    assert records[0]["filepath"] == first.filepath


def test_save_screenshot_data_and_base64(helper: ScreenshotHelper):
    metadata = helper.save_screenshot_data(b"abc", name="data", add_timestamp=False)

    assert Path(metadata.filepath).read_bytes() == b"abc"
    assert metadata.size == 3

    encoded = helper.get_screenshot_as_base64()
    assert base64.b64decode(encoded) == b"fake-png-bytes"


def test_cleanup_keeps_latest_n(helper: ScreenshotHelper):
    directory = helper.screenshot_dir
    for index in range(3):
        path = directory / f"shot_{index}.png"
        path.write_bytes(b"x")
        os.utime(path, (1000 + index, 1000 + index))

    deleted = helper.cleanup_screenshots(keep_latest=1)

    assert deleted == 2
    assert [p.name for p in directory.glob("*.png")] == ["shot_2.png"]


def test_cleanup_directory_keep_latest_zero_removes_all(tmp_path: Path):
    for name in ("a.png", "b.png"):
        (tmp_path / name).write_bytes(b"x")

    deleted = ScreenshotHelper.cleanup_directory(tmp_path, keep_latest=0)

    assert deleted == 2
    assert list(tmp_path.glob("*.png")) == []


def test_attach_failure_never_breaks_screenshot(page: _Page, tmp_path: Path, monkeypatch):
    helper = ScreenshotHelper(page, screenshot_dir=tmp_path / "shots", enable_allure=True)

    def boom(*args, **kwargs):
        raise RuntimeError("allure backend down")

    monkeypatch.setattr(screenshot_mod.allure, "attach", boom)

    metadata = helper.take_screenshot(name="attach_fail", add_timestamp=False)

    assert Path(metadata.filepath).exists()


def test_locator_cache_reuses_and_clears(page: _Page, helper: ScreenshotHelper):
    helper._resolve_locator("#a")
    helper._resolve_locator("#a")
    assert page.locator_calls == ["#a"]

    helper.clear_locator_cache()
    helper._resolve_locator("#a")
    assert page.locator_calls == ["#a", "#a"]


def test_ensure_dir_and_get_screenshot_dir(tmp_path: Path, monkeypatch):
    created = ScreenshotHelper.ensure_dir(tmp_path / "nested")
    assert created.is_dir()

    original_get = screenshot_mod.settings.get
    monkeypatch.setattr(
        screenshot_mod.settings,
        "get",
        lambda path, default=None: str(tmp_path) if path == "visual.screenshot_dir" else original_get(path, default),
    )

    assert ScreenshotHelper.get_screenshot_dir("case-1") == (tmp_path / "case-1").resolve()


def test_clear_context_tags_removes_them_from_filename(helper: ScreenshotHelper):
    helper.set_context_tags({"suite": "smoke"})
    with_tags = helper.take_screenshot(add_timestamp=False)

    helper.clear_context_tags()
    without_tags = helper.take_screenshot(add_timestamp=False)

    assert "smoke" in Path(with_tags.filepath).name
    assert "smoke" not in Path(without_tags.filepath).name
