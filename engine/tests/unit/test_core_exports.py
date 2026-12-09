"""``core`` 包导出回归：懒加载，不把可选视觉栈拉进任何进程。

历史问题：``core/__init__.py`` eager import ``screenshot`` / ``visual_validator``，
于是 ``import core`` 就顺带导入 ``cv2`` / ``numpy`` / ``skimage`` / ``playwright``
—— 视觉栈是可选依赖（100MB+），在没装 `.[visual]` 的环境里任何
``from core import x`` 都会直接 ImportError，``import core`` 也不再是轻操作。
"""

from __future__ import annotations

import subprocess
import sys

from config import PROJECT_ROOT

_EXPECTED = {
    "BrowserLaunchError",
    "ScreenshotHelper",
    "VisualValidator",
    "launch_browser",
    "save_failure_screenshot",
    "to_plain",
}


def test_import_core_does_not_pull_optional_stacks():
    code = (
        "import sys;"
        "sys.path.insert(0, 'src');"
        "import core;"
        "print('cv2' in sys.modules, 'playwright.sync_api' in sys.modules)"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines()[-1] == "False False"


def test_lazy_exports_resolve_to_submodule_objects():
    import core
    from core import browser_launcher, screenshot, visual_validator

    assert core.ScreenshotHelper is screenshot.ScreenshotHelper
    assert core.VisualValidator is visual_validator.VisualValidator
    assert core.launch_browser is browser_launcher.launch_browser
    # 访问导出名不能遮蔽同名子模块
    assert core.screenshot.__name__ == "core.screenshot"  # type: ignore[attr-defined]
    assert set(_EXPECTED) <= set(dir(core))


def test_unknown_export_raises_attribute_error():
    import core

    try:
        core.not_a_real_export  # noqa: B018
    except AttributeError as exc:
        assert "not_a_real_export" in str(exc)
    else:  # pragma: no cover - 失败路径
        raise AssertionError("未知属性必须抛 AttributeError")
