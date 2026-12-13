"""Analysis client and unit validation (v2 engine boundary)."""

from __future__ import annotations

from .client import (
    AnalyzerCrash,
    AnalyzerError,
    AnalyzerProcess,
    AnalyzerProtocolError,
    AnalyzerTimeout,
    HelloInfo,
)
from .lifecycle import AnalyzerLifecycle
from .units import (
    DATA_FORMATS,
    DIAGNOSTIC_SEVERITIES,
    ISSUE_LEVELS,
    UnitError,
    parse_uri,
    validate_analyze_result,
    validate_batch,
    validate_case_unit,
    validate_data_unit,
    validate_diagnostic,
    validate_unit,
)

__all__ = [
    "DATA_FORMATS",
    "DIAGNOSTIC_SEVERITIES",
    "ISSUE_LEVELS",
    "AnalyzerCrash",
    "AnalyzerError",
    "AnalyzerLifecycle",
    "AnalyzerProcess",
    "AnalyzerProtocolError",
    "AnalyzerTimeout",
    "HelloInfo",
    "UnitError",
    "parse_uri",
    "validate_analyze_result",
    "validate_batch",
    "validate_case_unit",
    "validate_data_unit",
    "validate_diagnostic",
    "validate_unit",
]
