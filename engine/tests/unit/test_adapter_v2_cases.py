"""Adapter v2 case mapping: full definition ranges and UI metadata."""

from __future__ import annotations

import pytest

from scripts import adapter_v2
from scripts.semantic.model import Unit


def case_unit(ranges: dict[str, list[int]] | None = None) -> Unit:
    return Unit(
        kind="cases",
        uri="tests/test_a.py",
        version="v1",
        inputs=("tests/test_a.py",),
        payload={
            "rows": [
                {
                    "id": "tests/test_a.py::TestA::test_x",
                    "file": "tests/test_a.py",
                    "line": 4,
                    "defLine": ["def test_x(", "    value,", "):"],
                    "className": "TestA",
                    "func": "test_x",
                    "param": None,
                    "title": "创建用户",
                    "doc": "创建用户",
                    "markers": ["api", "smoke"],
                    "feature": "登录",
                    "story": "账号",
                    "severity": "critical",
                    "skip": {"reason": "缺少 API 环境", "source": "skipif"},
                    "data": None,
                    "fixtures": ["client", "db"],
                    "decorators": ["@pytest.mark.smoke"],
                    "signature": "(value)",
                    "lastRun": None,
                }
            ],
            "ranges": ranges
            if ranges is not None
            else {"tests/test_a.py::TestA::test_x": [3, 9]},
            "junitKeys": {},
        },
    )


def test_case_unit_projects_metadata_and_full_definition_range() -> None:
    mapped = adapter_v2._case_unit(case_unit())
    assert mapped is not None
    case = mapped["payload"]["cases"][0]
    assert case["locator"] == {
        "uri": "tests/test_a.py",
        "line": 3,
        "endLine": 9,
    }
    traits = case["traits"]
    assert traits["feature"] == "登录"
    assert traits["story"] == "账号"
    assert traits["severity"] == "critical"
    assert traits["doc"] == "创建用户"
    assert traits["skip"] == {"reason": "缺少 API 环境", "source": "skipif"}
    assert traits["fixtures"] == ["client", "db"]
    assert traits["decorators"] == ["@pytest.mark.smoke"]
    assert traits["signature"] == "(value)"
    assert traits["defLine"] == ["def test_x(", "    value,", "):"]


def test_case_unit_falls_back_to_the_signature_block_without_ranges() -> None:
    mapped = adapter_v2._case_unit(case_unit(ranges={}))
    assert mapped is not None
    locator = mapped["payload"]["cases"][0]["locator"]
    assert locator["line"] == 4
    assert locator["endLine"] == 6


def test_validate_makes_unsupported_collect_explicit(monkeypatch: pytest.MonkeyPatch) -> None:
    results: list[dict] = []
    monkeypatch.setattr(adapter_v2, "_result", lambda _id, result: results.append(result))
    adapter_v2._validate(
        1,
        {"files": [{"uri": "tests/test_a.py", "text": "def test_x(:\n"}], "level": "collect"},
    )
    diagnostics = results[-1]["diagnostics"]
    assert diagnostics[0]["code"] == "PY_VALIDATE_UNSUPPORTED"
    assert diagnostics[0]["severity"] == "error"


def test_validate_syntax_reports_a_parse_error(monkeypatch: pytest.MonkeyPatch) -> None:
    results: list[dict] = []
    monkeypatch.setattr(adapter_v2, "_result", lambda _id, result: results.append(result))
    adapter_v2._validate(
        2,
        {"files": [{"uri": "tests/test_a.py", "text": "def test_x(:\n"}], "level": "syntax"},
    )
    diagnostics = results[-1]["diagnostics"]
    assert diagnostics[0]["code"] == "PY_SYNTAX"
    assert diagnostics[0]["severity"] == "error"
