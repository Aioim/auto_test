"""ScreenshotHelper 失败截图链路回归（假 page，不启动浏览器）。

覆盖 B11 的三处问题：
- webp 不是 Playwright 支持的截图格式，必须回退 png 而不是把 driver 错误抛给用户；
- 元数据在写文件前读取，页面已关闭 / no_viewport 时不能把已保存的失败现场删掉；
- 截图目录与格式运行期读配置，不是导入期快照。
"""

from __future__ import annotations

from datetime import datetime as real_datetime
from pathlib import Path

import pytest

import core.screenshot as screenshot_mod
from core.screenshot import ScreenshotFormat, ScreenshotHelper, save_failure_screenshot


class _FakePage:
    def __init__(self, *, title_error: bool = False, viewport=None) -> None:
        self.calls: list[dict] = []
        self._title_error = title_error
        self.viewport_size = viewport

    @property
    def url(self) -> str:
        return "https://example.com/page"

    def title(self) -> str:
        if self._title_error:
            raise RuntimeError("Target page, context or browser has been closed")
        return "示例页面"

    def screenshot(self, **kwargs) -> bytes:
        self.calls.append(kwargs)
        return b"\x89PNG\r\n\x1a\nfake"


@pytest.fixture
def configured_dir(monkeypatch, tmp_path: Path) -> Path:
    original_get = screenshot_mod.settings.get

    def fake_get(path: str, default=None):
        if path == "visual.screenshot_dir":
            return str(tmp_path / "shots")
        return original_get(path, default)

    monkeypatch.setattr(screenshot_mod.settings, "get", fake_get)
    return tmp_path / "shots"


def test_default_screenshot_dir_follows_settings_at_runtime(configured_dir: Path):
    helper = ScreenshotHelper(_FakePage())

    assert helper.screenshot_dir == configured_dir

    metadata = helper.take_screenshot(name="home", add_timestamp=False)
    assert Path(metadata.filepath).exists()
    assert Path(metadata.filepath).parent == configured_dir


def test_webp_falls_back_to_png_with_warning(configured_dir: Path) -> None:
    page = _FakePage()
    helper = ScreenshotHelper(page)

    with pytest.warns(UserWarning):
        metadata = helper.take_screenshot(name="fallback", format="webp", add_timestamp=False)

    assert metadata.filepath.endswith(".png")
    assert page.calls[-1]["type"] == "png"


def test_jpeg_keeps_quality_and_png_ignores_it(configured_dir: Path) -> None:
    page = _FakePage()
    helper = ScreenshotHelper(page)

    helper.take_screenshot(name="j", format=ScreenshotFormat.JPEG, quality=60, add_timestamp=False)
    assert page.calls[-1]["type"] == "jpeg"
    assert page.calls[-1]["quality"] == 60

    helper.take_screenshot(name="p", format=ScreenshotFormat.PNG, quality=60, add_timestamp=False)
    assert page.calls[-1]["type"] == "png"
    assert "quality" not in page.calls[-1]


# ==================== 原子写：不留截断文件 / 不误删同名旧图 ====================
def test_atomic_write_leaves_no_temp_file(tmp_path: Path):
    target = tmp_path / "shot.png"

    ScreenshotHelper._atomic_write_bytes(target, b"\x89PNGdata")

    assert target.read_bytes() == b"\x89PNGdata"
    assert [p.name for p in tmp_path.iterdir()] == ["shot.png"]


def test_failed_capture_does_not_delete_preexisting_screenshot(configured_dir: Path, monkeypatch):
    """抓图失败时，同名旧截图（上一次成功）不能被当成残留删掉"""

    class _BrokenPage(_FakePage):
        def screenshot(self, **kwargs) -> bytes:
            raise RuntimeError("Target page has been closed")

    helper = ScreenshotHelper(_BrokenPage())
    target = helper._get_safe_filepath("kept", "png")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"old")

    with pytest.raises(RuntimeError, match="closed"):
        helper.take_screenshot(name="kept", add_timestamp=False)

    assert target.read_bytes() == b"old"


def test_write_failure_raises_screenshot_write_error(configured_dir: Path, monkeypatch):
    helper = ScreenshotHelper(_FakePage())

    def broken_replace(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(screenshot_mod.os, "replace", broken_replace)

    with pytest.raises(screenshot_mod.ScreenshotWriteError, match="截图写入失败"):
        helper.take_screenshot(name="full", add_timestamp=False)
    # 失败不能留下临时文件
    assert list(configured_dir.glob(".*.tmp")) == []


def test_metadata_failure_keeps_saved_screenshot(configured_dir: Path) -> None:
    """页面已关闭时 title() 抛错；文件已经写入，不能被回滚删除。"""
    page = _FakePage(title_error=True, viewport=None)
    helper = ScreenshotHelper(page)

    metadata = helper.take_screenshot(name="closed_page", add_timestamp=False)

    saved = Path(metadata.filepath)
    assert saved.exists()
    assert metadata.title == ""
    assert metadata.viewport.get("width", 0) == 0
    assert metadata.viewport.get("height", 0) == 0


def test_unsupported_configured_format_warns_and_falls_back(configured_dir: Path, monkeypatch):
    original_get = screenshot_mod.settings.get

    def fake_get(path: str, default=None):
        if path == "screenshot_format":
            return "webp"
        if path == "visual.screenshot_dir":
            return str(configured_dir)
        return original_get(path, default)

    monkeypatch.setattr(screenshot_mod.settings, "get", fake_get)
    helper = ScreenshotHelper(_FakePage())

    with pytest.warns(UserWarning, match="png"):
        metadata = helper.take_screenshot(name="configured", add_timestamp=False)

    assert metadata.filepath.endswith(".png")


def test_save_failure_screenshot_attach_failure_is_swallowed(configured_dir: Path, monkeypatch):
    class _Page:
        def screenshot(self, *, path, full_page=True):
            Path(path).write_bytes(b"png")

    def boom(path):
        raise RuntimeError("allure backend down")

    monkeypatch.setattr("utils.attach_file", boom)

    saved = save_failure_screenshot(_Page(), "login_fail", attach_to_allure=True)

    assert saved is not None
    assert saved.exists()


def test_timestamped_filenames_do_not_collide_within_same_millisecond(configured_dir: Path, monkeypatch):
    """固定在同一毫秒也必须生成两个不同文件，不能互相覆盖。"""
    fixed = real_datetime(2026, 1, 2, 3, 4, 5, 123000)

    class _FixedDateTime:
        @classmethod
        def now(cls):
            return fixed

        @classmethod
        def fromtimestamp(cls, ts):
            return real_datetime.fromtimestamp(ts)

    monkeypatch.setattr(screenshot_mod, "datetime", _FixedDateTime)
    helper = ScreenshotHelper(_FakePage())

    first = helper.take_screenshot(name="same")
    second = helper.take_screenshot(name="same")

    assert first.filepath != second.filepath
    assert Path(first.filepath).exists()
    assert Path(second.filepath).exists()
    assert Path(first.filepath).read_bytes() == Path(second.filepath).read_bytes()


def test_windows_reserved_and_trailing_dot_names_are_sanitized(configured_dir: Path):
    assert ScreenshotHelper._sanitize_filename("CON") == "CON_file"
    assert ScreenshotHelper._sanitize_filename("nul.txt") == "nul.txt_file"
    assert ScreenshotHelper._sanitize_filename("trailing.") == "trailing"

    metadata = ScreenshotHelper(_FakePage()).take_screenshot(name="CON", add_timestamp=False)
    assert Path(metadata.filepath).name == "CON_file.png"
    assert Path(metadata.filepath).exists()
