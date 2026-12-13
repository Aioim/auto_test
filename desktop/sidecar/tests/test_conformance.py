"""Conformance runner + failure scenarios for the fake analyzer."""

from __future__ import annotations

import pytest

from autotest_core.analysis.client import (
    AnalyzerCrash,
    AnalyzerProcess,
    AnalyzerProtocolError,
    AnalyzerTimeout,
)
from autotest_core.analysis.units import UnitError, validate_analyze_result
from conformance.runner import default_command, run_conformance

REQUIRED_CHECKS = {
    "hello",
    "analyze-all",
    "analyze-files",
    "analyze-stream",
    "rows",
    "validate",
    "unknown-method",
    "shutdown",
}


def test_fake_adapter_passes_conformance() -> None:
    report = run_conformance(default_command())
    failed = [check for check in report.checks if not check.ok]
    assert report.ok, [(check.name, check.detail) for check in failed]
    assert {check.name for check in report.checks} >= REQUIRED_CHECKS
    by_name = {check.name: check for check in report.checks}
    assert not by_name["analyze-stream"].skipped
    assert not by_name["rows"].skipped
    assert not by_name["validate"].skipped


def test_report_is_json_serializable() -> None:
    import json

    report = run_conformance(default_command())
    payload = report.to_dict()
    json.dumps(payload, ensure_ascii=False)
    assert payload["ok"] is True
    assert payload["checks"]


def test_bad_major_is_rejected() -> None:
    process = AnalyzerProcess(default_command("bad-major"))
    try:
        with pytest.raises(AnalyzerProtocolError):
            process.start()
    finally:
        process.close(grace=0.2)


def test_bad_unit_is_rejected() -> None:
    process = AnalyzerProcess(default_command("bad-unit"))
    try:
        process.start()
        raw = process.analyze(analysis_id="an-bad", mode="all")
        with pytest.raises(UnitError):
            validate_analyze_result(raw)
    finally:
        process.close(grace=0.2)


def test_crash_is_reported() -> None:
    process = AnalyzerProcess(default_command("crash"))
    try:
        process.start()
        with pytest.raises(AnalyzerCrash):
            process.analyze(analysis_id="an-crash", mode="all", timeout=5)
    finally:
        process.close(grace=0.2)


def test_non_json_stdout_is_protocol_error() -> None:
    process = AnalyzerProcess(default_command("non-json"))
    try:
        process.start()
        with pytest.raises(AnalyzerProtocolError):
            process.analyze(analysis_id="an-bad-json", mode="all", timeout=5)
    finally:
        process.close(grace=0.2)


def test_noise_on_stdout_is_skipped_and_the_result_still_arrives() -> None:
    """用户 conftest/引擎日志往 fd 1 打的行不该让整次分析失败。"""
    process = AnalyzerProcess(default_command("noise"))
    try:
        process.start()
        result = process.analyze(analysis_id="an-noise", mode="all", timeout=5)
        assert result, "跳过的噪声行之后仍然要拿到真正的分析结果"
    finally:
        process.close(grace=0.2)


def test_analyze_timeout() -> None:
    process = AnalyzerProcess(default_command("slow"))
    try:
        process.start()
        with pytest.raises(AnalyzerTimeout):
            process.analyze(analysis_id="an-slow", mode="all", timeout=0.3)
    finally:
        process.close(grace=0.2)
