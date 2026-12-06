"""``logger.helpers`` 的调用点解析与模块名推断（不依赖真实日志 handler）。"""

from __future__ import annotations

import inspect

import logger.helpers as helpers
from logger.core import RequestLogger, log_duration
from logger.helpers import _get_actual_module_name, _get_caller_info, clear_caller_info_cache


def test_get_caller_info_reports_business_frame():
    filename, func_name, lineno = _get_caller_info(skip_frames=1)

    assert filename == "test_logger_helpers.py"
    assert func_name == "test_get_caller_info_reports_business_frame"
    assert lineno > 0


def test_caller_info_cache_limits_and_clears():
    clear_caller_info_cache()
    assert helpers._caller_info_cache == {}

    _get_caller_info(skip_frames=1)
    assert helpers._caller_info_cache

    clear_caller_info_cache()
    assert helpers._caller_info_cache == {}


class _RecordingLogger:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def info(self, message, *args) -> None:
        self.messages.append(message % args if args else message)


def _duration_site_a(log) -> None:
    with log_duration("a", logger_param=log):
        pass


def _duration_site_b(log) -> None:
    with log_duration("b", logger_param=log):
        pass


def test_log_duration_reports_each_business_call_site():
    """contextlib 行号曾被当成缓存键，导致所有 log_duration 指向第一次调用点。"""
    clear_caller_info_cache()
    log = _RecordingLogger()

    _duration_site_a(log)
    _duration_site_b(log)

    starts = [message for message in log.messages if message.startswith("START")]
    assert "_duration_site_a" in starts[0]
    assert "_duration_site_b" in starts[1]


def test_request_logger_skips_framework_frames():
    filename, func_name, _ = RequestLogger()._get_business_caller()

    assert filename == "test_logger_helpers.py"
    assert func_name == "test_request_logger_skips_framework_frames"


def test_actual_module_name_for_regular_function():
    def sample():
        return None

    assert _get_actual_module_name(sample) == __name__


def test_actual_module_name_for_frame_uses_stem():
    frame = inspect.currentframe()
    assert frame is not None

    name = _get_actual_module_name(frame)

    assert name == "test_logger_helpers"


def test_actual_module_name_for_main_falls_back_to_file_stem(monkeypatch):
    def sample():
        return None

    monkeypatch.setattr(sample, "__module__", "__main__")

    assert _get_actual_module_name(sample) == "test_logger_helpers"


def test_actual_module_name_for_broken_object_falls_back_to_script():
    class Broken:
        @property
        def __module__(self):  # type: ignore[override]  # 故意破坏，验证回退路径
            raise RuntimeError("boom")

    assert _get_actual_module_name(Broken()) == "script"
