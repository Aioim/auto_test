"""Analysis unit validation (design doc 4.2 / 4.3 / 6.4)."""

from __future__ import annotations

import pytest
from autotest_core.analysis.units import (
    UnitError,
    parse_uri,
    validate_analyze_result,
    validate_batch,
    validate_case_unit,
    validate_data_unit,
    validate_diagnostic,
    validate_unit,
)


def case_unit() -> dict:
    return {
        "kind": "case",
        "uri": "file:pkg/user_test.go",
        "version": "v1",
        "inputs": ["pkg/user_test.go"],
        "payload": {
            "cases": [
                {
                    "key": "pkg/user.TestCreateUser",
                    "title": "TestCreateUser",
                    "locator": {"uri": "pkg/user_test.go", "line": 10},
                    "resultKeys": ["junit:pkg/user#TestCreateUser"],
                    "runTarget": "pkg/user.TestCreateUser",
                    "traits": {"suite": ["pkg/user"]},
                }
            ]
        },
    }


def data_unit() -> dict:
    return {
        "kind": "data",
        "uri": "file:testdata/users.csv",
        "version": "v1",
        "payload": {
            "groups": [
                {
                    "id": "testdata/users.csv#create",
                    "name": "create",
                    "source": {
                        "uri": "file:testdata/users.csv",
                        "format": "csv",
                        "ranges": [{"startLine": 1, "endLine": 4}],
                    },
                    "columns": [{"name": "role", "type": "string", "secret": False}],
                    "rowCount": 3,
                    "labels": {"env": "beta"},
                    "issues": [
                        {"code": "E_DUPLICATE_KEY", "level": "warn", "message": "重复"}
                    ],
                }
            ]
        },
    }


def test_parse_uri() -> None:
    assert parse_uri("file:testdata/users.csv", "u") == ("file", "testdata/users.csv")
    assert parse_uri("virtual:db#users", "u") == ("virtual", "db#users")
    for bad in ("file:../etc/passwd", "file:/abs/path", "testdata/x.csv", "virtual:a/../b"):
        with pytest.raises(UnitError):
            parse_uri(bad, "u")


def test_case_unit_normalized() -> None:
    unit = validate_case_unit(case_unit())
    case = unit["payload"]["cases"][0]
    assert case["key"] == "pkg/user.TestCreateUser"
    assert case["resultKeys"] == ["junit:pkg/user#TestCreateUser"]
    assert case["runTarget"] == "pkg/user.TestCreateUser"
    assert unit["inputs"] == ["pkg/user_test.go"]


def test_data_unit_normalized() -> None:
    unit = validate_data_unit(data_unit())
    group = unit["payload"]["groups"][0]
    assert group["id"] == "testdata/users.csv#create"
    assert group["source"]["ranges"] == [{"startLine": 1, "endLine": 4}]
    assert group["columns"][0]["secret"] is False
    assert group["issues"][0]["level"] == "warn"
    # No bindings supplied → empty list (the UI shows "no test references",
    # which is now a fact rather than "the engine did not provide the field").
    assert group["bindings"] == []


def test_data_group_bindings_are_normalized() -> None:
    unit = data_unit()
    unit["payload"]["groups"][0]["bindings"] = [
        {
            "testFile": "tests/api/test_user.py",
            "className": "TestUser",
            "testName": "test_create",
            "markerLine": 12,
            "params": ["role"],
            "fixtures": ["client"],
        }
    ]
    group = validate_data_unit(unit)["payload"]["groups"][0]
    assert group["bindings"][0]["testFile"] == "tests/api/test_user.py"
    assert group["bindings"][0]["className"] == "TestUser"
    assert group["bindings"][0]["params"] == ["role"]
    assert group["bindings"][0]["fixtures"] == ["client"]


def test_data_group_binding_requires_a_relative_test_file() -> None:
    unit = data_unit()
    unit["payload"]["groups"][0]["bindings"] = [
        {"testFile": "C:/abs/test_user.py", "testName": "test_create"}
    ]
    with pytest.raises(UnitError):
        validate_data_unit(unit)


def test_data_group_binding_list_is_capped() -> None:
    unit = data_unit()
    unit["payload"]["groups"][0]["bindings"] = [
        {"testFile": "tests/a.py", "testName": f"test_{index}"}
        for index in range(2001)
    ]
    with pytest.raises(UnitError):
        validate_data_unit(unit)


def test_case_requires_file_uri() -> None:
    unit = case_unit()
    unit["uri"] = "virtual:cases"
    with pytest.raises(UnitError):
        validate_unit(unit)


def test_duplicate_case_key_rejected() -> None:
    unit = case_unit()
    duplicate = unit["payload"]["cases"][0]
    unit["payload"]["cases"].append(dict(duplicate, title="Other"))
    with pytest.raises(UnitError) as excinfo:
        validate_unit(unit, seen_keys=set())
    assert "重复" in str(excinfo.value)


def test_duplicate_group_id_rejected() -> None:
    unit = data_unit()
    unit["payload"]["groups"].append(dict(unit["payload"]["groups"][0]))
    with pytest.raises(UnitError):
        validate_unit(unit, seen_group_ids=set())


def test_unknown_extra_fields_are_ignored() -> None:
    unit = case_unit()
    unit["future"] = {"x": 1}
    unit["payload"]["cases"][0]["future"] = True
    normalized = validate_unit(unit)
    assert "future" not in normalized
    assert "future" not in normalized["payload"]["cases"][0]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda unit: unit.update(version=""),
        lambda unit: unit.update(version="x" * 65),
        lambda unit: unit.update(kind="other"),
        lambda unit: unit.update(uri="file:../x.go"),
        lambda unit: unit["payload"]["cases"][0].pop("title"),
        lambda unit: unit["payload"]["cases"][0].update(locator={"uri": "/abs"}),
        lambda unit: unit["payload"]["cases"][0].update(resultKeys=[1]),
        lambda unit: unit["payload"]["cases"][0].update(traits=[]),
    ],
)
def test_case_unit_rejections(mutate) -> None:
    unit = case_unit()
    mutate(unit)
    with pytest.raises(UnitError):
        validate_unit(unit)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda unit: unit["payload"]["groups"][0]["source"].update(format="xml"),
        lambda unit: unit["payload"]["groups"][0]["source"].update(uri="file:../x"),
        lambda unit: unit["payload"]["groups"][0].update(rowCount=-1),
        lambda unit: unit["payload"]["groups"][0]["issues"][0].update(level="fatal"),
        lambda unit: unit["payload"]["groups"][0]["source"].update(
            ranges=[{"startLine": 5, "endLine": 2}]
        ),
        lambda unit: unit["payload"]["groups"][0].update(bindings="x"),
        lambda unit: unit["payload"]["groups"][0].update(
            bindings=[{"testFile": "tests/a.py"}]
        ),
    ],
)
def test_data_unit_rejections(mutate) -> None:
    unit = data_unit()
    mutate(unit)
    with pytest.raises(UnitError):
        validate_unit(unit)


def test_validate_diagnostic() -> None:
    diagnostic = {
        "uri": "pkg/user_test.go",
        "line": 3,
        "column": 1,
        "severity": "error",
        "code": "GO_SYNTAX",
        "message": "expected ';'",
    }
    assert validate_diagnostic(diagnostic, "d")["severity"] == "error"
    with pytest.raises(UnitError):
        validate_diagnostic(dict(diagnostic, severity="fatal"), "d")


def test_validate_analyze_result() -> None:
    raw = {
        "units": [case_unit(), data_unit()],
        "diagnostics": [],
        "stale": ["pkg/broken.go"],
        "meta": {"x": 1},
    }
    result = validate_analyze_result(raw)
    assert len(result["units"]) == 2
    assert result["stale"] == ["pkg/broken.go"]


def test_validate_analyze_result_rejects_bad_units() -> None:
    with pytest.raises(UnitError):
        validate_analyze_result({"units": [case_unit(), case_unit()]})
    with pytest.raises(UnitError):
        validate_analyze_result({"units": "nope"})


def test_validate_batch() -> None:
    seen_keys: set[str] = set()
    batch = {
        "analysisId": "an-1",
        "seq": 1,
        "units": [case_unit()],
        "diagnostics": [],
    }
    normalized = validate_batch(batch, seen_keys=seen_keys)
    assert normalized["seq"] == 1
    assert seen_keys == {"pkg/user.TestCreateUser"}
    duplicate = {
        "analysisId": "an-1",
        "seq": 2,
        "units": [case_unit()],
        "diagnostics": [],
    }
    with pytest.raises(UnitError):
        validate_batch(duplicate, seen_keys=seen_keys)
