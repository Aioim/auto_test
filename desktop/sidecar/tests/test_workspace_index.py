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
    # The projection keeps what the page renders, not write-side metadata.
    assert group == {
        "name": "create",
        "columns": [{"name": "role"}],
        "rowCount": 3,
        "labels": {"env": "beta"},
        "bindings": [],
    }
    assert "id" not in group
    assert "source" not in group
    assert "issues" not in group
    full = index.unit("file:testdata/users.csv")
    assert full is not None
    full_group = full.describe(slim=False)["payload"]["groups"][0]
    assert full_group["id"] == "testdata/users.csv#create"
    assert full_group["source"] == {
        "uri": "file:testdata/users.csv",
        "format": "csv",
    }


def test_data_projection_compacts_defaults_and_keeps_meaningful_fields() -> None:
    index = WorkspaceIndex()
    index.replace_all(
        "data",
        [
            UnitRecord(
                kind="data",
                uri="file:testdata/users.csv",
                version="v1",
                inputs=("testdata/users.csv",),
                payload={
                    "groups": [
                        {
                            "id": "testdata/users.csv#empty",
                            "name": "empty",
                            "source": {
                                "uri": "file:testdata/users.csv",
                                "format": "csv",
                            },
                            "columns": [
                                {
                                    "name": "role",
                                    "type": "string",
                                    "secret": False,
                                }
                            ],
                            "rowCount": 0,
                            "labels": {},
                            "issues": [],
                            "desc": "",
                            "form": "mapping",
                            "bindings": [],
                        },
                        {
                            "id": "testdata/users.csv#rich",
                            "name": "rich",
                            "source": {
                                "uri": "file:testdata/users.csv",
                                "format": "csv",
                            },
                            "columns": [
                                {"name": "count", "type": "integer"},
                                {"name": "token", "secret": True},
                            ],
                            "rowCount": 2,
                            "labels": {"env": "beta"},
                            "issues": [
                                {
                                    "code": "plaintext-secret",
                                    "level": "warn",
                                    "message": "明文凭据：token",
                                }
                            ],
                            "desc": "创建用户",
                            "form": "list",
                            "bindings": [
                                {
                                    "testFile": "tests/test_user.py",
                                    "className": "",
                                    "testName": "test_plain",
                                    "markerLine": 0,
                                    "params": [],
                                    "fixtures": [],
                                },
                                {
                                    "testFile": "tests/test_user.py",
                                    "className": "TestUser",
                                    "testName": "test_create",
                                    "markerLine": 12,
                                    "params": ["count"],
                                    "fixtures": ["client"],
                                },
                            ],
                        },
                    ]
                },
            )
        ],
    )
    groups = index.projection("data")["units"][0]["payload"]["groups"]
    assert groups[0] == {
        "name": "empty",
        "columns": [{"name": "role"}],
        "bindings": [],
    }
    assert groups[1] == {
        "name": "rich",
        "columns": [
            {"name": "count", "type": "integer"},
            {"name": "token", "secret": True},
        ],
        "rowCount": 2,
        "labels": {"env": "beta"},
        "issues": [
            {
                "code": "plaintext-secret",
                "level": "warn",
                "message": "明文凭据：token",
            }
        ],
        "desc": "创建用户",
        "form": "list",
        "bindings": [
            {"testFile": "tests/test_user.py", "testName": "test_plain"},
            {
                "testFile": "tests/test_user.py",
                "testName": "test_create",
                "className": "TestUser",
                "markerLine": 12,
                "params": ["count"],
                "fixtures": ["client"],
            },
        ],
    }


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
