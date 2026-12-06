"""日志 filter 指标与 diagnose 清理的回归测试（code review §4.3）。"""

from __future__ import annotations

import logging

import pytest

import logger
import logger.diagnose as diagnose_mod
from logger.filters import SecurityAuditFilter, SensitiveDataFilter
from logger.metrics import LogMetrics


def _record(message: str) -> logging.LogRecord:
    return logging.LogRecord("test", logging.INFO, __file__, 1, message, None, None)


def test_sensitive_filter_does_not_increment_filtered_logs():
    """SensitiveDataFilter 只脱敏、不丢弃记录，filtered_logs 必须保持 0。"""
    LogMetrics.reset()
    filter_ = SensitiveDataFilter()

    assert filter_.filter(_record("login password=hunter2")) is True

    snapshot = LogMetrics.get_snapshot()
    assert snapshot["total_logs"] == 1
    assert snapshot["filtered_logs"] == 0


@pytest.mark.parametrize(
    "message",
    [
        "normal log about keyboard, shipping and passed checks",
        "get_api_key returned a value",
        "monkey business",
    ],
)
def test_audit_filter_ignores_sensitive_words_inside_other_words(message):
    LogMetrics.reset()

    SecurityAuditFilter().filter(_record(message))

    assert LogMetrics.get_snapshot()["password_leak_attempts"] == 0


@pytest.mark.parametrize(
    "message",
    [
        "login password=hunter2",
        "token: abc123",
        "Authorization: Bearer abc",
        "X-Api-Key: k-12345",
    ],
)
def test_audit_filter_still_flags_real_key_value_forms(message):
    LogMetrics.reset()

    SecurityAuditFilter().filter(_record(message))

    assert LogMetrics.get_snapshot()["password_leak_attempts"] == 1


def test_diagnose_has_no_module_level_config_snapshot_or_api_log_check():
    """api.log 从不被写入，检查它的函数已删除；不能再留 LogConfig 快照。"""
    assert not hasattr(diagnose_mod, "LogConfig")
    assert not hasattr(diagnose_mod, "verify_api_logging")
    assert "verify_api_logging" not in logger.__all__

    # 剩下的诊断函数仍可用
    diagnosis = diagnose_mod.diagnose_logger("automation")
    assert diagnosis["name"] == "automation"
