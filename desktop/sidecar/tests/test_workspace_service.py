"""Workspace service: open without spawning, availability, projections."""

from __future__ import annotations

import pytest
from autotest_core.engines.manifest import parse_manifest
from autotest_core.project import ProjectRootV2
from autotest_core.workspace.service import WorkspaceError, WorkspaceServiceV2

from tests.helpers import new_temp_dir

ROOTS = [
    ProjectRootV2("cases", "testCase", "pkg"),
    ProjectRootV2("src", "code", "src"),
]


def case_manifest(provides=("cases",)):
    return parse_manifest(
        {
            "schemaVersion": 2,
            "id": "ws-engine",
            "kind": "project",
            "protocol": "2.1",
            "language": {"id": "go", "extensions": [".go"]},
            "runtime": {"kind": "go"},
            "execution": {"mode": "command", "argv": ["go", "test"]},
            "analysis": {
                "adapter": {"command": ["analyzer"]},
                "provides": list(provides),
            },
        }
    )


def case_unit() -> dict:
    return {
        "kind": "case",
        "uri": "pkg/user_test.go",
        "version": "v1",
        "inputs": ["pkg/user_test.go"],
        "payload": {
            "cases": [
                {
                    "key": "pkg/user.TestA",
                    "title": "TestA",
                    "locator": {"uri": "pkg/user_test.go", "line": 1},
                    "resultKeys": ["junit:pkg/user#TestA"],
                    "traits": {},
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
                    "source": {"uri": "file:testdata/users.csv", "format": "csv"},
                }
            ]
        },
    }


def test_open_without_engine_has_no_capabilities() -> None:
    service = WorkspaceServiceV2(new_temp_dir(), ROOTS)
    payload = service.open()
    assert payload["available"] == {
        "cases": False,
        "data": False,
        "run": False,
        "edit": False,
    }
    assert payload["engine"] is None
    projection = service.get("cases")
    assert projection["available"] is False
    assert projection["units"] == []
    assert service.get("data")["available"] is False


def test_open_with_analyzer_publishes_cases_only() -> None:
    service = WorkspaceServiceV2(new_temp_dir(), ROOTS, case_manifest())
    payload = service.open()
    assert payload["available"]["cases"] is True
    assert payload["available"]["data"] is False
    assert payload["available"]["run"] is True


def test_apply_and_slim_projection() -> None:
    service = WorkspaceServiceV2(new_temp_dir(), ROOTS, case_manifest())
    service.open()
    result = service.apply([case_unit()])
    assert result["changed"] == {"cases": ["pkg/user_test.go"]}
    projection = service.get("cases")
    assert projection["available"] is True
    case = projection["units"][0]["payload"]["cases"][0]
    assert "resultKeys" not in case
    detail = service.unit("pkg/user_test.go")
    assert detail["payload"]["cases"][0]["resultKeys"] == ["junit:pkg/user#TestA"]
    assert service.get("cases", projection["version"])["unchanged"] is True


def test_unavailable_kind_is_ignored_on_apply() -> None:
    service = WorkspaceServiceV2(new_temp_dir(), ROOTS, case_manifest())
    result = service.apply([data_unit()])
    assert result["changed"] == {}
    assert service.get("data")["units"] == []


def test_unknown_unit_raises() -> None:
    service = WorkspaceServiceV2(new_temp_dir(), ROOTS, case_manifest())
    with pytest.raises(WorkspaceError):
        service.unit("missing.go")


def test_invalidate_and_refresh() -> None:
    service = WorkspaceServiceV2(new_temp_dir(), ROOTS, case_manifest())
    service.apply([case_unit()])
    service.invalidate("cases", uris=["pkg/user_test.go"])
    assert service.get("cases")["units"] == []
    service.apply([case_unit()])
    service.refresh(["cases"])
    assert service.get("cases")["units"] == []


def test_events_are_emitted() -> None:
    events: list[tuple[str, dict]] = []
    service = WorkspaceServiceV2(
        new_temp_dir(), ROOTS, case_manifest(), event_sink=lambda name, payload: events.append((name, payload))
    )
    service.open()
    service.apply([case_unit()])
    service.invalidate("cases")
    names = [name for name, _ in events]
    assert names.count("workspace.changed") == 2
    changed = next(payload for name, payload in events if name == "workspace.changed")
    assert changed["workspaceId"].startswith("v2:")
    assert changed["reason"] == "watch"
    assert changed["changed"] == {"cases": True}
    assert set(changed["versions"]) == {"cases", "data"}
    assert "kinds" not in changed


def test_delta_reports_only_changed_kinds() -> None:
    service = WorkspaceServiceV2(new_temp_dir(), ROOTS, case_manifest())
    first = service.delta()
    assert first["reason"] == "sync"
    assert "changed" in first
    assert first["changed"] == {"cases": True, "data": True}

    since = dict(first["versions"])
    unchanged = service.delta(since)
    assert unchanged["changed"] == {}

    service.apply([case_unit()])
    after = service.delta(since)
    assert after["changed"] == {"cases": True}

    only_data = service.delta(since, kinds=["data"])
    assert only_data["changed"] == {}
    only_cases = service.delta(since, reason="refresh", kinds=["cases"])
    assert only_cases["changed"] == {"cases": True}
    assert only_cases["reason"] == "refresh"
    assert "changed" in service.delta(since, kinds=["git"])


def test_open_publishes_v2_native_manifest() -> None:
    root = new_temp_dir()
    service = WorkspaceServiceV2(root, ROOTS, case_manifest())
    payload = service.open()

    assert payload["schemaVersion"] == 2
    assert payload["workspaceId"] == f"v2:{root.resolve()}"
    assert payload["projectRoot"] == str(root.resolve())
    assert payload["engine"]["id"] == "ws-engine"
    assert payload["engineRoot"] == str(service.manifest.root)
    assert payload["engine"]["root"] == str(service.manifest.root)
    assert payload["roots"] == [
        {"id": "cases", "kind": "testCase", "path": "pkg"},
        {"id": "src", "kind": "code", "path": "src"},
    ]
    assert payload["available"]["cases"] is True
    assert payload["version"] == {"cases": "v0", "data": "v0"}
    assert payload["workspaceVersion"] == "cases:v0-data:v0"
    assert payload["watching"] is False
    assert payload["trust"] is None
    for legacy in ("providers", "built", "complete", "builds", "phase", "generatedAt"):
        assert legacy not in payload



def test_rows_without_analyzer_are_empty() -> None:
    service = WorkspaceServiceV2(new_temp_dir(), ROOTS)
    assert service.rows([{"id": "x"}]) == {
        "groups": {"x": {"columns": [], "rows": [], "total": 0}}
    }
