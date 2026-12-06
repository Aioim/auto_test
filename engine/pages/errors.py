"""页面对象层的异常体系。

从 ``pages.base_page`` 抽出，供各 Mixin 共享，避免 Mixin 之间互相 import
造成循环依赖。``pages.base_page`` 仍然重导出这些名字，历史导入路径不变。
"""

from __future__ import annotations


class PageActionError(Exception):
    """页面操作失败（区别于 AssertionError 的框架级异常基类）"""


class FrameNotFoundError(PageActionError):
    """Frame not found"""

    pass


class NetworkActionError(PageActionError):
    """网络请求/响应相关操作失败"""


class ElementNotFoundError(PageActionError):
    """元素在预算时间内未达到期望状态"""


class FrameContextUnsupportedError(PageActionError):
    """在 Frame 上下文中调用了仅 Page 支持的能力"""


class DownloadError(PageActionError):
    """下载动作没有产生可读文件（例如远程浏览器、下载被取消）"""
