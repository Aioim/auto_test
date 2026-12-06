"""
``save_failure_screenshot`` 的行为（假 page，不启动浏览器）。

锁住三个约定：
- 目录来自 ``visual.screenshot_dir`` 且相对路径按项目根解析（不能落到 CWD）
- 文件名里的非法字符被清洗（用户名可能含 ``/`` ``:`` 等）
- 截图本身失败时返回 None 且不抛异常（不能盖住原始报错）
"""

from __future__ import annotations

from pathlib import Path

from config import PROJECT_ROOT, settings
from core.screenshot import save_failure_screenshot


class _FakePage:
    """只实现 screenshot()，异常场景用 exc 模拟"""

    def __init__(self, exc: Exception | None = None):
        self.exc = exc

    def screenshot(self, path: str, full_page: bool = True) -> None:
        if self.exc is not None:
            raise self.exc
        Path(path).write_bytes(b"fake-png")


def test_returns_path_and_writes_file(tmp_path):
    path = save_failure_screenshot(_FakePage(), name="login_fail", screenshot_dir=tmp_path)

    assert path is not None
    assert path.exists()
    assert path.parent == tmp_path
    assert path.name.startswith("login_fail_")
    assert path.suffix == ".png"
    path.unlink()


def test_sanitizes_illegal_characters(tmp_path):
    """用户名常带 @ / : 等字符，不能拼进路径"""
    path = save_failure_screenshot(_FakePage(), name="login_fail_beta_a/b:c d", screenshot_dir=tmp_path)

    assert path is not None
    assert "/" not in path.name
    assert ":" not in path.name
    assert " " not in path.name
    path.unlink()


def test_never_raises_when_page_is_closed(tmp_path):
    page = _FakePage(exc=RuntimeError("Target page, context or browser has been closed"))

    assert save_failure_screenshot(page, name="closed", screenshot_dir=tmp_path) is None


def test_default_dir_follows_project_config():
    """默认目录必须是 <项目根>/visual.screenshot_dir，而不是 CWD 下的相对路径"""
    path = save_failure_screenshot(_FakePage(), name="pytest_tmp_probe")

    assert path is not None
    try:
        assert path.parent == PROJECT_ROOT / settings.get("visual.screenshot_dir")
    finally:
        path.unlink(missing_ok=True)
