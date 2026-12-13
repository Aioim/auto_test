"""延迟初始化日志实例模块

日志器按名字缓存：第一次 ``LazyLogger.get(name)`` 时才创建 handler。
配置重载（``--env`` 切换 / ``settings.reload()``）后，缓存里的日志器还带着
旧环境的日志目录与轮转参数，因此 ``reconfigure()`` 会**原地**重建 handler
（不换 Logger 对象，模块级 ``logger`` 引用继续有效）。

轮转策略（``automation`` 日志器）：

- ``log.max_bytes > 0``：主日志使用 ``RotatingFileHandler``，按大小轮转，
  ``maxBytes`` / ``backupCount`` 都来自配置；
- ``log.max_bytes <= 0``：改用 ``TimedRotatingFileHandler``，按天轮转，
  备份数同样读 ``log.backup_count``。``max_bytes`` 对时间轮转无效，所以
  不会出现“配了上限却永不按大小切分”的假象；
- ``error.log`` 始终使用 ``RotatingFileHandler``（``max_bytes <= 0`` 即按配置
  禁用大小轮转），``backupCount`` 也读配置（不再写死 5），并且只在真的存在
  ``exc_info`` 时追加堆栈。

多 worker（pytest-xdist）下文件 handler 由 ``HandlerFactory`` 按
``PYTEST_XDIST_WORKER`` / ``AUTOTEST_WORKER_ID`` 自动加 ``-<worker>`` 后缀，
各 worker 不共享文件；控制台输出仍然共享。
"""

import logging
import threading
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any, cast

# 使用模块级别的变量来存储日志实例，这样即使模块被多次导入，这些变量也不会被重新初始化
_module_instances: dict[str, Any] = {}
_module_lock = threading.Lock()


class LazyLogger:
    """延迟初始化日志实例"""

    # 每个日志器创建时的参数，供 reconfigure() 原样重放
    _kwargs: dict[str, dict[str, Any]] = {}

    @classmethod
    def get(cls, name: str, **kwargs):
        """获取或创建日志实例"""
        global _module_instances, _module_lock
        # 直接在锁的保护下检查和创建日志实例，避免多次创建
        with _module_lock:
            if name not in _module_instances:
                # 导入依赖
                logger = logging.getLogger(name)
                cls._kwargs[name] = dict(kwargs)
                cls._configure(logger, name, announce=True, **kwargs)
                _module_instances[name] = logger
        return _module_instances[name]

    @classmethod
    def _configure(cls, logger: logging.Logger, name: str, announce: bool = False, **kwargs) -> None:
        """（重）建单个日志器的 handler 与过滤器。

        Args:
            logger: 已存在的 Logger 对象（原地修改）
            name: 日志器名字
            announce: 是否输出启动横幅（首次创建时输出，重载时静默）
        """
        # 用代理而不是快照：配置重载后这里的取值也会跟着变
        from config import settings

        from .filters import SecurityAuditFilter, SensitiveDataFilter
        from .formatters import ColoredFormatter, SecurityFormatter
        from .handlers import HandlerFactory, console_stream
        from .live_config import LogConfig

        # 清理旧处理器
        if logger.handlers:
            handlers = logger.handlers[:]
            for handler in handlers:
                try:
                    logger.removeHandler(handler)
                    handler.close()
                except Exception:
                    pass
                finally:
                    # close 后必须从工厂注册表移除，否则注册表继续持有已关闭对象
                    HandlerFactory.forget(handler)
            logger.handlers.clear()
        # 过滤器也必须先清空：否则每次 reconfigure 都会再挂一套，
        # total_logs/审计指标按 filter 实例数翻倍
        logger.filters.clear()

        level = getattr(logging, (kwargs.get("log_level") or LogConfig.log_level).upper(), logging.INFO)
        logger.setLevel(level)
        logger.propagate = False

        # 审计过滤器挂 logger：它统计的是"经本 logger 输出的记录"
        logger.addFilter(SecurityAuditFilter())

        # 添加控制台处理器
        if kwargs.get("log_to_console", True):
            handler = logging.StreamHandler(console_stream())
            handler.setLevel(logging.DEBUG)
            # log.enable_colors 现在真正生效（此前 ColoredFormatter 无引用）
            formatter_cls = ColoredFormatter if LogConfig.enable_colors else SecurityFormatter
            formatter = formatter_cls(SecurityFormatter.STANDARD_FORMAT, SecurityFormatter.DATE_FORMAT)
            handler.setFormatter(formatter)
            logger.addHandler(handler)

        # 添加文件处理器
        if kwargs.get("log_to_file", True):
            # 主日志器：log_file（max_bytes > 0 按大小轮转，否则按天轮转）
            if name == "automation":
                if LogConfig.max_bytes > 0:
                    logger.addHandler(
                        HandlerFactory.create_handler(
                            "rotating",
                            str(LogConfig.log_file),
                            logging.DEBUG,
                            maxBytes=LogConfig.max_bytes,
                            backupCount=LogConfig.backup_count,
                        )
                    )
                else:
                    logger.addHandler(
                        HandlerFactory.create_handler(
                            "timed",
                            str(LogConfig.log_file),
                            logging.DEBUG,
                            backupCount=LogConfig.backup_count,
                        )
                    )
                # 错误日志（含堆栈）：异常堆栈由 ExceptionFormatter 在存在
                # exc_info 时追加，无异常时不输出 "EXCEPTION: None"
                logger.addHandler(
                    HandlerFactory.create_handler(
                        "rotating",
                        "error.log",
                        logging.ERROR,
                        fmt=("%(asctime)s %(levelname)-8s [%(filename)s:%(funcName)s:%(lineno)d] %(message)s"),
                        maxBytes=LogConfig.max_bytes,
                        backupCount=LogConfig.backup_count,
                        append_exception=True,
                    )
                )
            # 其他自定义日志器
            elif kwargs.get("separate_log_file"):
                separate_log_file = kwargs.get("separate_log_file")
                filename = f"{name}.log" if separate_log_file is True else cast(str, separate_log_file)
                logger.addHandler(HandlerFactory.create_handler("timed", filename, logging.DEBUG))

        # 脱敏过滤器必须挂在 **handler** 上：``logger.addFilter`` 只作用于
        # 直接经该 logger 记录的 record，``automation.child`` 这类子 logger
        # （propagate=True）以及第三方库的记录会绕过它，原样落盘。
        sensitive_filter = SensitiveDataFilter()
        for handler in logger.handlers:
            handler.addFilter(sensitive_filter)

        # 初始化横幅
        if announce and name == "automation" and not LogConfig.quiet:
            logger.info("=" * 70)
            logger.info(f"[OK] Secure Logger | Env: {settings.env} | Level: {logging.getLevelName(level)}")
            logger.info(f"[TIME] UTC: {datetime.now(UTC).isoformat()}")
            logger.info("=" * 70)

    @classmethod
    def reconfigure(cls) -> None:
        """配置重载后重建全部已创建日志器（原地替换 handler，保留 Logger 对象）"""
        global _module_lock
        from .handlers import HandlerFactory

        with _module_lock:
            # 先统一关闭旧 handler，再逐个重建；否则第一个日志器重建出的新
            # handler 会被下一个日志器的清理动作误关。
            with suppress(Exception):
                HandlerFactory.cleanup(force=True)
            for name, logger in list(_module_instances.items()):
                kwargs = cls._kwargs.get(name, {})
                try:
                    cls._configure(logger, name, announce=False, **kwargs)
                except Exception as conflict:
                    # 不要静默吞掉：日志目录不可写/权限问题时必须可见，
                    # 同时保留旧 handler 比"半新半旧"更安全
                    import warnings

                    warnings.warn(f"[日志] 重建 {name} 的 handler 失败: {conflict}", UserWarning, stacklevel=2)

    @classmethod
    def cleanup(cls):
        """清理所有日志实例"""
        global _module_instances, _module_lock
        from .handlers import HandlerFactory

        with _module_lock:
            for logger in _module_instances.values():
                if hasattr(logger, "handlers"):
                    for handler in logger.handlers:
                        # 关闭失败不应中断其余 handler 的清理
                        with suppress(Exception):
                            handler.close()
                        HandlerFactory.forget(handler)
                # 从 logging 模块内部注册表中移除
                if hasattr(logger, "name"):
                    logging.Logger.manager.loggerDict.pop(logger.name, None)
            _module_instances.clear()
