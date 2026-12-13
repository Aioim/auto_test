"""B15 回归测试：日志轮转、异常格式、worker 隔离与 handler 引用计数。"""

from __future__ import annotations

import io
import logging
import sys
from contextlib import redirect_stderr
from logging.handlers import RotatingFileHandler, TimedRotatingFileHandler
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

import logger.handlers as handlers_mod
import logger.lazy as lazy_mod
import logger.live_config as live_config
from logger.formatters import ExceptionFormatter


def _record(message: str = "hello", level: int = logging.INFO, exc_info=None) -> logging.LogRecord:
    return logging.LogRecord("test", level, __file__, 1, message, None, exc_info)


@pytest.fixture(autouse=True)
def _clear_worker_env(monkeypatch):
    """默认按主进程行为测试；需要 worker 的用例自己 setenv。"""
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
    monkeypatch.delenv("AUTOTEST_WORKER_ID", raising=False)


@pytest.fixture
def isolated_factory(monkeypatch):
    """让每个测试使用独立的 handler 注册表，结束后关闭自己创建的 handler。"""
    monkeypatch.setattr(handlers_mod.HandlerFactory, "_handlers", {})
    monkeypatch.setattr(handlers_mod.HandlerFactory, "_refcount", {})
    yield
    handlers_mod.HandlerFactory.cleanup(force=True)


@pytest.fixture
def log_config(monkeypatch, tmp_path):
    """返回一个函数：按需把 logger/handlers 的 LogConfig 指向临时目录。"""

    def apply(*, max_bytes: int = 2048, backup_count: int = 7) -> SimpleNamespace:
        config = SimpleNamespace(
            log_dir=tmp_path,
            log_level="INFO",
            log_file="auto_test.log",
            backup_count=backup_count,
            max_bytes=max_bytes,
            enable_colors=False,
            quiet=True,
            replace_main_with_filename=False,
            structured=False,
        )
        monkeypatch.setattr(live_config, "LogConfig", config)
        monkeypatch.setattr(handlers_mod, "LogConfig", config)
        return config

    return apply


def _make_automation_logger(log_config, *, max_bytes: int = 2048) -> logging.Logger:
    """直接配置一个独立的 automation Logger，避免动到包级全局 logger。"""
    log_config(max_bytes=max_bytes)
    logger = logging.Logger("test-automation")
    lazy_mod.LazyLogger._configure(logger, "automation", announce=False, log_to_console=False)
    return logger


def _file_handlers(logger: logging.Logger) -> list[logging.FileHandler]:
    return [handler for handler in logger.handlers if isinstance(handler, logging.FileHandler)]


# ---------------------------------------------------------------------------
# 轮转策略
# ---------------------------------------------------------------------------


def test_main_log_uses_size_rotation_when_max_bytes_configured(log_config, isolated_factory):
    logger = _make_automation_logger(log_config, max_bytes=2048)
    handlers = _file_handlers(logger)
    assert len(handlers) == 2
    main = next(handler for handler in handlers if Path(handler.baseFilename).name == "auto_test.log")
    error = next(handler for handler in handlers if Path(handler.baseFilename).name == "error.log")

    assert isinstance(main, RotatingFileHandler)
    assert main.maxBytes == 2048
    assert main.backupCount == 7

    # error.log 的 backupCount 也必须读配置（旧代码写死 5）
    assert isinstance(error, RotatingFileHandler)
    assert error.maxBytes == 2048
    assert error.backupCount == 7


def test_main_log_uses_time_rotation_when_max_bytes_disabled(log_config, isolated_factory):
    logger = _make_automation_logger(log_config, max_bytes=0)
    main = next(handler for handler in _file_handlers(logger) if Path(handler.baseFilename).name == "auto_test.log")

    assert isinstance(main, TimedRotatingFileHandler)
    assert not isinstance(main, RotatingFileHandler)
    assert main.backupCount == 7


# ---------------------------------------------------------------------------
# error.log 异常格式
# ---------------------------------------------------------------------------


def test_exception_formatter_appends_stack_only_for_exceptions():
    formatter = ExceptionFormatter("%(message)s")

    assert formatter.format(_record("plain message")) == "plain message"

    stale = _record("plain message")
    stale.exc_text = "stale traceback"
    assert formatter.format(stale) == "plain message"

    try:
        raise RuntimeError("kaput")
    except RuntimeError:
        record = _record("failed", logging.ERROR, sys.exc_info())

    output = formatter.format(record)
    assert output.startswith("failed")
    assert output.count("Traceback (most recent call last)") == 1
    assert "RuntimeError: kaput" in output


def test_error_log_has_no_exception_none_and_one_traceback(log_config, isolated_factory):
    logger = _make_automation_logger(log_config)
    error_path = Path(next(h for h in _file_handlers(logger) if h.baseFilename.endswith("error.log")).baseFilename)

    logger.error("plain failure")
    assert "EXCEPTION" not in error_path.read_text(encoding="utf-8")

    try:
        raise ValueError("bad login password=hunter2")
    except ValueError:
        logger.exception("login failed")

    text = error_path.read_text(encoding="utf-8")
    assert "EXCEPTION" not in text
    assert text.count("Traceback (most recent call last)") == 1
    assert "hunter2" not in text


# ---------------------------------------------------------------------------
# 多 worker：文件名隔离
# ---------------------------------------------------------------------------


def test_worker_suffix_from_pytest_xdist(monkeypatch, log_config, isolated_factory):
    log_config()
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw2")
    monkeypatch.delenv("AUTOTEST_WORKER_ID", raising=False)

    handler = handlers_mod.HandlerFactory.create_handler("timed", "app.log", logging.INFO, backupCount=1)

    assert Path(handler.baseFilename).name == "app-gw2.log"


def test_worker_suffix_falls_back_to_autotest_worker_id(monkeypatch, log_config, isolated_factory):
    log_config()
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
    monkeypatch.setenv("AUTOTEST_WORKER_ID", "7")

    handler = handlers_mod.HandlerFactory.create_handler("timed", "app.log", logging.INFO, backupCount=1)

    assert Path(handler.baseFilename).name == "app-7.log"


def test_automation_files_are_all_worker_scoped(monkeypatch, log_config, isolated_factory):
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw0")
    monkeypatch.delenv("AUTOTEST_WORKER_ID", raising=False)
    logger = _make_automation_logger(log_config)

    names = {Path(handler.baseFilename).name for handler in _file_handlers(logger)}

    assert names == {"auto_test-gw0.log", "error-gw0.log"}


def test_no_worker_env_keeps_original_filename(monkeypatch, log_config, isolated_factory):
    log_config()
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
    monkeypatch.delenv("AUTOTEST_WORKER_ID", raising=False)

    handler = handlers_mod.HandlerFactory.create_handler("timed", "app.log", logging.INFO, backupCount=1)

    assert Path(handler.baseFilename).name == "app.log"


# ---------------------------------------------------------------------------
# 轮转失败降级
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("handler_type", ["timed", "rotating"])
def test_rotation_failure_warns_to_stderr_without_raising(handler_type, log_config, isolated_factory):
    log_config()
    handler = handlers_mod.HandlerFactory.create_handler(handler_type, "roll-fail.log", logging.INFO, backupCount=1)
    handler.shouldRollover = lambda record: True

    def _raise_permission_error():
        raise PermissionError("locked by another worker")

    handler.doRollover = _raise_permission_error

    stderr = io.StringIO()
    with redirect_stderr(stderr):
        handler.handle(_record("first"))
        handler.handle(_record("second"))

    output = stderr.getvalue()
    assert output.count("[WARN]") == 1  # 同一错误去重，避免刷屏
    assert "locked by another worker" in output

    # 失败后继续记录：下一次成功写入不应留下 warning
    handler.shouldRollover = lambda record: False
    stderr_after = io.StringIO()
    with redirect_stderr(stderr_after):
        handler.handle(_record("after failure"))
    assert stderr_after.getvalue() == ""
    assert "after failure" in Path(handler.baseFilename).read_text(encoding="utf-8")


@pytest.mark.parametrize("handler_type", ["timed", "rotating"])
def test_rotation_failure_reopens_stream_and_keeps_logging(handler_type, log_config, isolated_factory):
    """真实轮转失败会先 close() stream；必须重开，否则之后日志全部静默。"""
    log_config()
    handler = handlers_mod.HandlerFactory.create_handler(handler_type, "roll-reopen.log", logging.INFO, backupCount=1)

    def _close_then_fail():
        # 模拟 stdlib doRollover：先关流，再 rename 失败（文件被占用）
        assert handler.stream is not None
        handler.stream.close()
        raise PermissionError("locked during rename")

    handler.shouldRollover = lambda record: True
    handler.doRollover = _close_then_fail

    stderr = io.StringIO()
    with redirect_stderr(stderr):
        handler.handle(_record("first-after-close"))
        handler.handle(_record("second-after-close"))

    # 两次轮转都失败，但两次记录都应被补写进文件（而不是变成 Logging error）
    content = Path(handler.baseFilename).read_text(encoding="utf-8")
    assert "first-after-close" in content
    assert "second-after-close" in content
    assert "--- Logging error ---" not in stderr.getvalue()
    assert stderr.getvalue().count("[WARN]") == 1  # 同一错误仍去重

    # 后续正常写入正常落盘，并清除去重状态
    handler.shouldRollover = lambda record: False
    handler.handle(_record("normal-after-recovery"))
    assert "normal-after-recovery" in Path(handler.baseFilename).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# HandlerFactory 引用计数
# ---------------------------------------------------------------------------


def test_two_creations_cleanup_once_keeps_handler_usable_then_closes(isolated_factory):
    # 模拟同一个 handler 被创建/注册两次（引用计数 2）
    handler = logging.NullHandler()
    handlers_mod.HandlerFactory._register(handler)
    handlers_mod.HandlerFactory._register(handler)
    key = id(handler)

    handlers_mod.HandlerFactory.cleanup()
    assert key in handlers_mod.HandlerFactory._handlers
    assert handlers_mod.HandlerFactory._refcount[key] == 1
    assert cast(Any, handler)._closed is False

    handlers_mod.HandlerFactory.cleanup()
    assert key not in handlers_mod.HandlerFactory._handlers
    assert cast(Any, handler)._closed is True


def test_cleanup_force_still_closes_everything(isolated_factory):
    handler = logging.NullHandler()
    handlers_mod.HandlerFactory._register(handler)
    handlers_mod.HandlerFactory._register(handler)

    handlers_mod.HandlerFactory.cleanup(force=True)

    assert id(handler) not in handlers_mod.HandlerFactory._handlers
    assert cast(Any, handler)._closed is True


def test_console_stream_avoids_stdout_in_adapter_mode(monkeypatch):
    """分析器模式下 stdout 是 NDJSON 协议通道：控制台日志必须让到 stderr。"""
    monkeypatch.delenv("AUTOTEST_ENGINE", raising=False)
    assert handlers_mod.console_stream() is sys.stdout

    monkeypatch.setenv("AUTOTEST_ENGINE", "1")
    assert handlers_mod.console_stream() is sys.stderr
