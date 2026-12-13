"""Acceptance checks mirrored from ``docs/engine-extensibility-v2.md`` §11.

These are cross-module checks: each one names the acceptance item it covers so
a gap is visible even when the unit suites are green.
"""

from __future__ import annotations

import json

import pytest
from autotest_core.appdata import ensure_app_data
from autotest_core.engines.manifest import parse_manifest
from autotest_core.errors import RpcError
from autotest_core.project import ProjectRootV2
from autotest_core.protocol.version import ProtocolVersion, negotiate
from autotest_core.results.join import join_results
from autotest_core.workspace.index import UnitRecord, WorkspaceIndex
from autotest_core.workspace.plan import Change, plan_changes
from autotest_core.workspace.service import WorkspaceServiceV2

from tests.helpers import new_temp_dir


def _manifest(**overrides) -> object:
    data = {
        "schemaVersion": 2,
        "id": "acceptance",
        "kind": "project",
        "protocol": "2.1",
        "language": {
            "id": "go",
            "extensions": [".go"],
            "testPatterns": ["**/*_test.go"],
        },
        "runtime": {"kind": "go"},
        "execution": {
            "mode": "command",
            "argv": ["go", "test"],
            "results": {"format": "junit", "dir": "output/junit"},
        },
        "analysis": {
            "adapter": {"command": ["analyzer"]},
            "provides": ["cases"],
            "globalInputs": ["go.mod"],
        },
    }
    data.update(overrides)
    return parse_manifest(data)


def test_01_protocol_minor_and_major() -> None:
    result = negotiate(
        ProtocolVersion(2, 1),
        ProtocolVersion(2, 4),
        host_features=("stream-analyze",),
        adapter_features=("stream-analyze",),
    )
    assert result.version == ProtocolVersion(2, 1)
    with pytest.raises(RpcError):
        negotiate(ProtocolVersion(2, 1), ProtocolVersion(1, 0))


def test_02_new_file_appears_in_projection() -> None:
    index = WorkspaceIndex()
    index.replace_all("cases", [])
    index.apply(
        "cases",
        [
            UnitRecord(
                "cases",
                "file:pkg/new_test.go",
                "v1",
                (),
                {"cases": [{"key": "pkg.TestNew", "title": "TestNew"}]},
            )
        ],
    )
    projection = index.projection("cases")
    assert projection["units"][0]["payload"]["cases"][0]["key"] == "pkg.TestNew"


def test_03_shared_input_rebuilds_all_cases() -> None:
    roots = [ProjectRootV2("cases", "testCase", "pkg")]
    tasks = plan_changes([Change("go.mod")], _manifest(), roots, project_root=".")
    assert [(task.kind, task.mode) for task in tasks] == [("cases", "all")]


@pytest.mark.parametrize(
    ("result", "expected_status", "expected_by"),
    [
        (
            {
                "resultKeys": ["junit:pkg/user#TestCreateUser"],
                "title": "TestCreateUser",
                "status": "passed",
            },
            "passed",
            "alias",
        ),
        (
            {
                "resultKeys": ["junit:com.acme.UserTest#testCreate(int)[1]"],
                "title": "testCreate(int)[1]",
                "file": "src/test/java/com/acme/UserTest.java",
                "status": "failed",
            },
            "failed",
            "heuristic",
        ),
    ],
)
def test_05_06_junit_keys_join(
    result: dict, expected_status: str, expected_by: str
) -> None:
    cases = [
        {
            "key": "pkg/user.TestCreateUser",
            "title": "TestCreateUser",
            "locator": {"uri": "pkg/user_test.go"},
            "resultKeys": ["junit:pkg/user#TestCreateUser"],
        },
        {
            "key": "com.acme.UserTest#testCreate",
            "title": "testCreate",
            "locator": {"uri": "src/test/java/com/acme/UserTest.java"},
            "resultKeys": ["junit:com.acme.UserTest#testCreate"],
        },
    ]
    outcome = join_results(cases, [result])
    assert outcome.matched[0]["status"] == expected_status
    assert outcome.matched[0]["matchedBy"] == expected_by


def test_07_results_dir_is_ignored_while_running() -> None:
    roots = [ProjectRootV2("src", "code", ".")]
    tasks = plan_changes(
        [Change("output/junit/junit.xml")],
        _manifest(),
        roots,
        project_root=".",
        results_dir="output/junit",
        running=True,
    )
    assert tasks == []


def test_08_no_data_capability_is_not_an_error() -> None:
    service = WorkspaceServiceV2(new_temp_dir(), [], _manifest())
    payload = service.get("data")
    assert payload["available"] is False
    assert payload["units"] == []


def test_12_legacy_appdata_is_archived() -> None:
    root = new_temp_dir() / "appdata"
    root.mkdir()
    (root / "format.json").write_text('{"schema": 1}', encoding="utf-8")
    (root / "trust.json").write_text("{}", encoding="utf-8")
    ensure_app_data(root)
    assert json.loads((root / "format.json").read_text(encoding="utf-8"))["schema"] == 2
    backups = list(root.parent.glob("appdata.bak-*"))
    assert backups and (backups[0] / "trust.json").exists()
