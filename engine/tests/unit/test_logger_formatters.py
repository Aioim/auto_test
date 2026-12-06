"""日志格式化器接线测试：``log.structured`` / ``log.enable_colors``。

此前两个配置项都只有定义没有消费（``JSONFormatter`` / ``ColoredFormatter``
全仓无引用），这里锁定"配置真的改变了 handler 的格式化器"。
"""

from __future__ import annotations

import json
import logging
from types import SimpleNamespace

import logger.formatters as formatters_mod
import logger.handlers as handlers_mod
import logger.lazy as lazy_mod
import logger.live_config as live_config
from logger.formatters import ColoredFormatter, JSONFormatter, SecurityFormatter


def _record(message: str = "hello", level: int = logging.INFO, exc_info=None):
    return logging.LogRecord("test", level, __file__, 1, message, None, exc_info)


def test_json_formatter_outputs_parseable_json_and_masks_secret():
    record = _record('login password="hunter2"')

    payload = json.loads(JSONFormatter().format(record))

    assert payload["level"] == "INFO"
    assert "hunter2" not in payload["message"]


def test_json_formatter_masks_exception_text():
    try:
        raise ValueError("login failed password=hunter2 token=abc123")
    except ValueError:
        import sys

        record = _record("boom", logging.ERROR, sys.exc_info())

    payload = json.loads(JSONFormatter().format(record))

    assert "exception" in payload
    assert "hunter2" not in payload["exception"]
    assert "abc123" not in payload["exception"]


def test_security_formatter_does_not_mutate_shared_record():
    """同一个 record 会经过多个 handler；formatter 不能在原对象上改 msg/module。"""
    record = _record("a\r\nb")
    record.custom_field = "keep"

    SecurityFormatter("%(message)s").format(record)

    assert record.msg == "a\r\nb"
    assert record.custom_field == "keep"


def test_json_formatter_keeps_extra_and_masks_sensitive_values():
    record = _record("hello")
    record.request_id = "req-1"
    record.password = "hunter2"

    payload = json.loads(JSONFormatter().format(record))

    assert payload["extra"]["request_id"] == "req-1"
    assert payload["extra"]["password"] != "hunter2"


def test_colored_formatter_respects_enable_colors(monkeypatch):
    monkeypatch.setattr(
        formatters_mod,
        "LogConfig",
        SimpleNamespace(enable_colors=False, replace_main_with_filename=False),
    )
    plain = ColoredFormatter("%(levelname)s %(message)s").format(_record("hi"))
    assert "\x1b[" not in plain

    monkeypatch.setattr(
        formatters_mod,
        "LogConfig",
        SimpleNamespace(enable_colors=True, replace_main_with_filename=False),
    )
    colored = ColoredFormatter("%(levelname)s %(message)s").format(_record("hi"))
    assert "\x1b[" in colored


def test_handler_factory_selects_formatter_by_structured(monkeypatch):
    monkeypatch.setattr(handlers_mod, "LogConfig", SimpleNamespace(structured=True))
    assert isinstance(handlers_mod.HandlerFactory._build_formatter(), JSONFormatter)

    monkeypatch.setattr(handlers_mod, "LogConfig", SimpleNamespace(structured=False))
    assert isinstance(handlers_mod.HandlerFactory._build_formatter(), SecurityFormatter)


def test_lazy_console_uses_colored_formatter(monkeypatch, tmp_path):
    fake_config = SimpleNamespace(
        enable_colors=True,
        structured=False,
        log_level="INFO",
        replace_main_with_filename=False,
        quiet=True,
        log_dir=tmp_path,
        log_file="test.log",
        max_bytes=1024,
        backup_count=1,
    )
    monkeypatch.setattr(live_config, "LogConfig", fake_config)
    lazy_mod.LazyLogger.cleanup()

    logger = lazy_mod.LazyLogger.get("test_colored_console", log_to_file=False)
    try:
        assert len(logger.handlers) == 1
        assert isinstance(logger.handlers[0].formatter, ColoredFormatter)
    finally:
        lazy_mod.LazyLogger.cleanup()


def test_colored_formatter_still_sanitizes_control_chars(monkeypatch):
    monkeypatch.setattr(
        formatters_mod,
        "LogConfig",
        SimpleNamespace(enable_colors=False, replace_main_with_filename=False),
    )
    output = ColoredFormatter("%(message)s").format(_record("a\r\nb"))

    assert "\r" not in output
    assert "\n" not in output
