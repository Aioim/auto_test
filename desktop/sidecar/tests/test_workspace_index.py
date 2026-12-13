"""Workspace unit index: versions, slim projections, per-file updates."""

from __future__ import annotations

import pytest
from autotest_core.workspace.index import UnitRecord, WorkspaceIndex


def case_unit(uri: str = "pkg/user_test.go", key: str = "pkg/user.TestA") -> UnitRecord:
    return UnitRecord(
        kind="cases",
        uri=uri,
        version="v1",
        inputs=(uri,),
        payload={
            "cases": [
                {
                    "key": key,
                    "title": "TestA",
                    "locator": {"uri": uri, "line": 3},
                    "resultKeys": ["junit:pkg/user#TestA"],
                    "runTarget": "pkg/user.TestA",
                    "traits": {"suite": ["pkg/user"]},
                }
            ]
        },
    )


def data_unit() -> UnitRecord:
    return UnitRecord(
        kind="data",
        uri="file:testdata/users.csv",
        version="v1",
        inputs=("testdata/users.csv",),
        payload={
            "groups": [
                {
                    "id": "testdata/users.csv#create",
                    "name": "create",
                    "source": {"uri": "file:testdata/users.csv", "format": "csv"},
                    "columns": [{"name": "role", "type": "string", "secret": False}],
                    "rowCount": 3,
                    "labels": {"env": "beta"},
                    "issues": [],
                }
            ]
        },
    )


def test_versions_and_unchanged() -> None:
    index = WorkspaceIndex()
    assert index.version("cases") == "v0"
    before = index.projection("cases")
    assert before["unchanged"] is False
    index.replace_all("cases", [case_unit()])
    version = index.version("cases")
    assert version == "v1"
    after = index.projection("cases", since=version)
    assert after["unchanged"] is True
    assert after["units"] == []


def test_case_projection_is_slim() -> None:
    index = WorkspaceIndex()
    index.replace_all("cases", [case_unit()])
    payload = index.projection("cases")
    unit = payload["units"][0]
    assert unit["uri"] == "pkg/user_test.go"
    case = unit["payload"]["cases"][0]
    assert case["key"] == "pkg/user.TestA"
    assert "resultKeys" not in case
    assert "runTarget" not in case
    full = index.unit("pkg/user_test.go")
    assert full is not None
    assert full.describe(slim=False)["payload"]["cases"][0]["resultKeys"] == [
        "junit:pkg/user#TestA"
    ]


def test_data_projection_has_no_rows() -> None:
    index = WorkspaceIndex()
    index.replace_all("data", [data_unit()])
    group = index.projection("data")["units"][0]["payload"]["groups"][0]
    assert group["id"] == "testdata/users.csv#create"
    assert "rows" not in group
    assert group["rowCount"] == 3


def test_per_file_apply_replaces_only_named_uri() -> None:
    index = WorkspaceIndex()
    index.replace_all(
        "cases",
        [case_unit("a.go", "A"), case_unit("b.go", "B")],
    )
    index.apply("cases", [case_unit("a.go", "A2")])
    units = index.projection("cases")["units"]
    by_uri = {unit["uri"]: unit["payload"]["cases"][0]["key"] for unit in units}
    assert by_uri == {"a.go": "A2", "b.go": "B"}
    assert index.version("cases") == "v2"


def test_remove_and_clear() -> None:
    index = WorkspaceIndex()
    index.replace_all("cases", [case_unit("a.go", "A"), case_unit("b.go", "B")])
    index.remove("cases", ["a.go"])
    assert index.counts()["cases"] == 1
    index.clear("cases")
    assert index.counts()["cases"] == 0
    assert index.unit("b.go") is None


def test_unknown_kind_rejected_by_service_not_index() -> None:
    index = WorkspaceIndex()
    with pytest.raises(KeyError):
        index.version("other")
