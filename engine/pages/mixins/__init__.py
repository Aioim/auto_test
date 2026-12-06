"""按职责拆分的页面 Mixin。

拆分原则（原 ``pages/base_page.py`` 1700 行 → 5 个职责模块）：

- ``navigation``：页面级导航、等待、滚动
- ``elements``：元素定位/操作、输入、Frame 上下文、JS 执行
- ``assertions``：``AssertionMixin``（业务语义）与 ``ExpectMixin``（底层实现）
- ``interaction``：弹窗、多窗口、Cookie/localStorage
- ``network``：请求等待/捕获、下载、共享上下文的 HTTP 调用
- ``media``：截图、视觉断言、调试信息

所有 Mixin 继承 :class:`pages.host.PageHost`，它声明了宿主必须提供的属性与
跨 Mixin 方法；``BasePage`` 负责组合并提供真实实现。``pages.base_page``
继续重导出全部名字，历史导入路径不受影响。
"""

from pages.mixins.assertions import AssertionMixin, ExpectMixin
from pages.mixins.elements import ElementActionsMixin, FrameMixin, JavaScriptMixin
from pages.mixins.interaction import DialogMixin, PopupMixin, StorageMixin
from pages.mixins.media import ScreenshotMixin
from pages.mixins.navigation import NavigationMixin, ScrollMixin, WaitMixin
from pages.mixins.network import NetworkMixin

__all__ = [
    "AssertionMixin",
    "DialogMixin",
    "ElementActionsMixin",
    "ExpectMixin",
    "FrameMixin",
    "JavaScriptMixin",
    "NavigationMixin",
    "NetworkMixin",
    "PopupMixin",
    "ScreenshotMixin",
    "ScrollMixin",
    "StorageMixin",
    "WaitMixin",
]
