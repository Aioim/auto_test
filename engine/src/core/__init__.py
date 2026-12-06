"""通用工具模块。

不要把 ``network_capture`` **函数**重导出成包属性 ``core.network_capture``：
那会遮蔽同名子模块，``import core.network_capture as m`` / ``from core import
network_capture`` 拿到的是函数而不是模块（与 ``pages.components``、``data``
同类问题）。需要装饰器请显式导入：

    from core.network_capture import network_capture
"""

from .browser_launcher import BrowserLaunchError, launch_browser, to_plain
from .screenshot import ScreenshotHelper, save_failure_screenshot
from .visual_validator import VisualValidator

__all__ = [
    "BrowserLaunchError",
    "ScreenshotHelper",
    "VisualValidator",
    "launch_browser",
    "save_failure_screenshot",
    "to_plain",
]
