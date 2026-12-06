"""
``settings.log`` 的实时代理（解决配置热重载后模块级快照失效）

历史问题
--------
各模块原来在**导入时**写死了快照::

    LogConfig = settings.log          # 绑定到导入那一刻的 LogConfig 实例

``settings.reload()`` / ``apply_overrides()`` / ``ConfigManager.load_from_file()``
都会用新的 ``AppConfig`` 替换 ``settings._config``，而旧的 ``LogConfig`` 实例
仍被这些模块引用。结果：``pytest --env prod`` 之后日志目录、轮转参数、
敏感词表全部还是旧环境的值 —— 不报错，只是静默失效。

修复方式
--------
不在导入时取对象，而是在**使用的那一刻**转发到当前 ``settings.log``。
``LogConfig`` 因此变成一个无状态代理，``settings.reload()`` 之后自动跟随。
"""

from __future__ import annotations

from typing import Any


class LiveLogConfig:
    """``settings.log`` 的只读代理，每次属性访问都重新解析当前配置"""

    __slots__ = ()

    @staticmethod
    def _target() -> Any:
        # 延迟导入：避免 logger 包 -> config 包 -> logger 包的循环导入
        from config import settings

        return settings.log

    def __getattr__(self, name: str) -> Any:
        return getattr(self._target(), name)

    def __dir__(self) -> list[str]:
        return sorted(dir(self._target()))

    def __repr__(self) -> str:  # pragma: no cover - 仅用于调试输出
        return f"LiveLogConfig({self._target()!r})"


# 供 `from .live_config import LogConfig` 使用；
# `LogConfig.SENSITIVE_KEYS` 这类 ClassVar 访问同样会被代理到当前配置模型。
LogConfig = LiveLogConfig()

__all__ = ["LiveLogConfig", "LogConfig"]
