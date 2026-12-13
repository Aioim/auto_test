"""日志处理器工厂模块

文件处理器会感知 pytest-xdist / 自定义 worker：

- 设置 ``PYTEST_XDIST_WORKER``（如 ``gw0``）或 ``AUTOTEST_WORKER_ID`` 时，
  文件名自动变成 ``<stem>-<worker><suffix>``，各 worker 不再争抢同一个文件
  （Windows 上并发轮转 rename 会报 ``WinError 32``）；
- 未设置时保持原文件名，主进程行为不变；
- 控制台输出仍然共享（本来就只有一份 stdout/stderr），不做区分。

轮转失败（``PermissionError`` / 其他 ``OSError``）只向 stderr 打印一条
warning 并丢弃当前记录，绝不让 ``logger.info/error`` 抛异常。
"""

import atexit
import logging
import os
import re
import sys
import threading
from contextlib import suppress
from logging.handlers import RotatingFileHandler, TimedRotatingFileHandler
from pathlib import Path
from typing import TYPE_CHECKING, TextIO, cast

from .formatters import JSONFormatter, SecurityFormatter
from .live_config import LogConfig


def console_stream() -> "TextIO":
    """控制台日志该写哪个流。

    分析器（`scripts/adapter_v2`）的 stdout 是 NDJSON 协议通道：用户项目的
    conftest 一执行就可能触发引擎日志，哪怕 adapter 用 `redirect_stdout`
    包住了 pytest，handler 绑定的仍是重定向前那个真实 stdout，帧就会被日志
    冲掉（宿主侧表现为「适配器输出了非 JSON 行」）。引擎清单在启动适配器时
    注入 `AUTOTEST_ENGINE=1`，就按它把控制台日志让到 stderr。
    """
    return sys.stderr if os.environ.get("AUTOTEST_ENGINE") else sys.stdout

INITIALIZED_FLAG = "__logger_initialized__"

_WORKER_ENV_VARS = ("PYTEST_XDIST_WORKER", "AUTOTEST_WORKER_ID")
_UNSAFE_WORKER_CHARS = re.compile(r"[^A-Za-z0-9_.-]")

# 初始化状态
_module_initialized = os.environ.get(INITIALIZED_FLAG, "False") == "True"
_module_lock = threading.RLock()
_initialized_dirs: set = set()


def _worker_id() -> str | None:
    """返回当前进程的 worker 标识（未设置时返回 ``None``）。"""
    for env_name in _WORKER_ENV_VARS:
        raw = os.environ.get(env_name, "").strip()
        if raw:
            # 只保留文件名安全字符，防止 worker 值里混入路径分隔符
            return _UNSAFE_WORKER_CHARS.sub("_", raw)
    return None


def _worker_scoped_filename(filename: str) -> str:
    """按 worker 拆分日志文件名；主进程/未设置变量时原样返回。"""
    worker = _worker_id()
    if not worker:
        return filename
    path = Path(filename)
    return str(path.with_name(f"{path.stem}-{worker}{path.suffix}"))


class _SafeRotationMixin:
    """轮转/写入失败时降级为 stderr warning，避免日志调用抛异常。"""

    # 以下成员由混入的 FileHandler 子类在运行期提供，这里只声明类型。
    baseFilename: str
    _last_emit_error: str | None = None

    if TYPE_CHECKING:
        # 由 RotatingFileHandler / TimedRotatingFileHandler / Handler 提供
        def shouldRollover(self, record: logging.LogRecord) -> bool: ...
        def doRollover(self) -> None: ...
        def handleError(self, record: logging.LogRecord) -> None: ...
        def _open(self): ...

    def emit(self, record: logging.LogRecord) -> None:
        try:
            if self.shouldRollover(record):
                self.doRollover()
            logging.FileHandler.emit(cast(logging.FileHandler, self), record)
        except OSError as exc:
            # PermissionError 是 OSError 的子类；Windows 上文件被另一个
            # worker/进程占用时 rename 就会走到这里。
            self._warn_failure(exc)
            # stdlib 的 doRollover() 在 rename 前就 close() 了 stream；rename
            # 失败后 stream 处于已关闭状态，之后每条日志都会变成
            # "--- Logging error --- I/O operation on closed file"。
            # 这里重开一次并补写当前记录，避免一次轮转失败让日志永久静默。
            if self._recover_stream():
                try:
                    logging.FileHandler.emit(cast(logging.FileHandler, self), record)
                except Exception:
                    self.handleError(record)
        except Exception:
            # 其他异常维持标准库行为（打印 --- Logging error ---），不吞掉
            self.handleError(record)
        else:
            self._last_emit_error = None

    def _recover_stream(self) -> bool:
        """轮转失败后重开文件流；成功返回 True。"""
        try:
            current = getattr(self, "stream", None)
            if current is not None:
                with suppress(Exception):
                    current.close()
            self.stream = self._open()
            return True
        except OSError as exc:
            # 重开也失败（文件仍被占用）时保持降级：只告警，不让日志调用抛错。
            self._warn_failure(exc)
            return False

    def _warn_failure(self, exc: OSError) -> None:
        message = f"{type(exc).__name__}: {exc}"
        # 同一个错误连续出现时只提示一次，避免日志风暴刷爆 stderr
        if getattr(self, "_last_emit_error", None) == message:
            return
        self._last_emit_error = message
        # stderr 不可用（如 pythonw）时也不能让日志调用失败
        with suppress(Exception):
            print(
                f"[WARN] Log write/rotation failed for {self.baseFilename}: {message}",
                file=sys.stderr,
            )


class _SafeTimedRotatingFileHandler(_SafeRotationMixin, TimedRotatingFileHandler):
    """按时间轮转，轮转失败不抛异常。"""


class _SafeRotatingFileHandler(_SafeRotationMixin, RotatingFileHandler):
    """按大小轮转，轮转失败不抛异常。"""


class HandlerFactory:
    """日志处理器工厂"""

    _handlers: dict[int, logging.Handler] = {}
    _refcount: dict[int, int] = {}
    _lock = threading.RLock()

    @classmethod
    def _ensure_log_dir(cls, target_dir: Path | None = None) -> Path:
        """确保日志目录存在"""
        global _initialized_dirs, _module_initialized, _module_lock, INITIALIZED_FLAG
        log_dir = (target_dir or LogConfig.log_dir).resolve()
        try:
            with _module_lock:
                if log_dir in _initialized_dirs:
                    return log_dir
                # 只创建目录，不执行写入测试，减少初始化时间
                log_dir.mkdir(parents=True, exist_ok=True)
                _initialized_dirs.add(log_dir)

                # 设置环境变量，标记已经初始化
                os.environ[INITIALIZED_FLAG] = "True"
                _module_initialized = True
                return log_dir
        except Exception as e:
            error_msg = f"❌ Log directory initialization failed: {e} (path: {log_dir})"
            if not LogConfig.quiet:
                print(error_msg, file=sys.stderr)
            # 重新抛出异常，附带更详细的信息
            raise RuntimeError(error_msg) from e

    @classmethod
    def _build_formatter(
        cls,
        fmt: str | None = None,
        datefmt: str | None = None,
        *,
        append_exception: bool = False,
    ) -> logging.Formatter:
        """按配置选择文件日志的格式化器。

        ``log.structured=true`` 时输出 JSON（异常通过 ``exception`` 字段），
        否则维持人类可读的 ``SecurityFormatter``；``append_exception=True``
        时改用 ``ExceptionFormatter``，仅在 ``record.exc_info`` 存在时于消息
        末尾追加完整堆栈，无异常时不追加任何内容（不再出现
        ``EXCEPTION: None``）。JSON 路径不受该参数影响。
        """
        if LogConfig.structured:
            return JSONFormatter()
        if fmt is None:
            fmt = SecurityFormatter.STANDARD_FORMAT
        if datefmt is None:
            datefmt = SecurityFormatter.DATE_FORMAT
        if append_exception:
            from .formatters import ExceptionFormatter

            return ExceptionFormatter(fmt, datefmt)
        return SecurityFormatter(fmt, datefmt)

    @classmethod
    def create_handler(
        cls,
        handler_type: str,
        filename: str,
        level: int,
        fmt: str | None = None,
        datefmt: str | None = None,
        **kwargs,
    ) -> logging.Handler:
        """创建日志处理器。

        文件处理器会自动应用 worker 后缀（见模块 docstring），并按
        ``log.backup_count`` 设置备份数；``rotating`` 的 ``maxBytes``
        默认读 ``log.max_bytes``。``append_exception=True`` 时使用只在
        有异常时追加堆栈的格式化器。
        """
        log_dir = cls._ensure_log_dir()
        formatter = cls._build_formatter(fmt, datefmt, append_exception=kwargs.get("append_exception", False))
        filename = _worker_scoped_filename(filename)

        handler: logging.Handler
        if handler_type == "timed":
            handler = _SafeTimedRotatingFileHandler(
                filename=str(log_dir / filename),
                when=kwargs.get("when", "midnight"),
                interval=kwargs.get("interval", 1),
                backupCount=kwargs.get("backupCount", LogConfig.backup_count),
                encoding="utf-8",
                delay=False,
            )
        elif handler_type == "rotating":
            handler = _SafeRotatingFileHandler(
                filename=str(log_dir / filename),
                maxBytes=kwargs.get("maxBytes", LogConfig.max_bytes),
                backupCount=kwargs.get("backupCount", LogConfig.backup_count),
                encoding="utf-8",
                delay=False,
            )
        elif handler_type == "console":
            handler = logging.StreamHandler(console_stream())
        else:
            raise ValueError(f"Unknown handler type: {handler_type}")

        handler.setLevel(level)
        handler.setFormatter(formatter)
        cls._register(handler)
        return handler

    @classmethod
    def _register(cls, handler: logging.Handler) -> None:
        """注册处理器（每注册一次引用计数 +1）"""
        hid = id(handler)
        with cls._lock:
            cls._handlers[hid] = handler
            cls._refcount[hid] = cls._refcount.get(hid, 0) + 1

    @classmethod
    def cleanup(cls, force: bool = False) -> None:
        """清理处理器。

        ``force=False``：对每个已注册处理器递减一次引用计数，只有计数归零
        才从注册表移除并关闭；仍有其他引用的 handler 保持可用。
        ``force=True``：无视引用计数关闭全部（进程退出 / 配置重载使用）。
        """
        with cls._lock:
            for hid in list(cls._handlers.keys()):
                ref = cls._refcount.get(hid, 0)
                if not force and ref > 1:
                    cls._refcount[hid] = ref - 1
                    continue
                handler = cls._handlers.pop(hid, None)
                cls._refcount.pop(hid, None)
                if handler:
                    try:
                        handler.acquire()
                        try:
                            handler.flush()
                            handler.close()
                        finally:
                            handler.release()
                    except Exception:
                        pass

    @classmethod
    def forget(cls, handler: logging.Handler) -> None:
        """把已关闭的 handler 从注册表移除。

        ``LazyLogger._configure()`` 会直接 close 旧 handler；如果只 close 不
        forget，``_handlers`` 会一直持有已关闭对象，``get_handler_count()``
        也会虚高。
        """
        with cls._lock:
            hid = id(handler)
            cls._handlers.pop(hid, None)
            cls._refcount.pop(hid, None)

    @classmethod
    def get_handler_count(cls) -> int:
        """获取处理器数量"""
        with cls._lock:
            return len(cls._handlers)


# 只在解释器正常退出时清理。
#
# 历史问题：这里曾把 SIGINT/SIGTERM 也接管成「关闭全部 handler」，
# 后果是 Ctrl+C 不再抛 KeyboardInterrupt（pytest 无法中断），而且关闭的
# 正是 logger 仍在引用的文件流，之后每条日志都变成
# ``--- Logging error --- I/O operation on closed file``。
atexit.register(lambda: HandlerFactory.cleanup(force=True))
