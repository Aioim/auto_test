"""通用工具模块。

不要把 ``network_capture`` **函数**重导出成包属性 ``core.network_capture``：
那会遮蔽同名子模块，``import core.network_capture as m`` / ``from core import
network_capture`` 拿到的是函数而不是模块（与 ``pages.components``、``data``
同类问题）。需要装饰器请显式导入：

    from core.network_capture import network_capture

导出走 PEP 562 的模块级 ``__getattr__`` 懒加载：``import core`` 不应该顺带把
``cv2`` / ``numpy`` / ``skimage`` / ``playwright`` 全部拉进 ``sys.modules``。
视觉栈是可选依赖（100MB+），在没装 `.[visual]` 的环境里 eager import 会让
任何 ``from core import x`` 直接 ImportError。需要什么就显式导入什么。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - 仅给类型检查器与 IDE 用
    from .browser_launcher import BrowserLaunchError, launch_browser, to_plain
    from .screenshot import ScreenshotHelper, save_failure_screenshot
    from .visual_validator import VisualValidator

#: 公开名字 -> (子模块, 属性名)
_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "BrowserLaunchError": (".browser_launcher", "BrowserLaunchError"),
    "launch_browser": (".browser_launcher", "launch_browser"),
    "to_plain": (".browser_launcher", "to_plain"),
    "ScreenshotHelper": (".screenshot", "ScreenshotHelper"),
    "save_failure_screenshot": (".screenshot", "save_failure_screenshot"),
    "VisualValidator": (".visual_validator", "VisualValidator"),
}

__all__ = [
    "BrowserLaunchError",
    "ScreenshotHelper",
    "VisualValidator",
    "launch_browser",
    "save_failure_screenshot",
    "to_plain",
]


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    module = importlib.import_module(target[0], __package__)
    value = getattr(module, target[1])
    # 缓存到模块命名空间：后续访问不再走 __getattr__
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_LAZY_EXPORTS))
