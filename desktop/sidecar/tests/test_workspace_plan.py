"""Watcher invalidation plan (design doc 5.8 / 7.2)."""

from __future__ import annotations

from autotest_core.engines.manifest import parse_manifest
from autotest_core.project import ProjectRootV2
from autotest_core.workspace.plan import Change, plan_changes, watch_extensions

ROOTS = [
    ProjectRootV2("cases", "testCase", "pkg"),
    ProjectRootV2("data", "testData", "testdata"),
    ProjectRootV2("src", "code", "src"),
]


def manifest(*, data: bool = False, roots: str = "."):
    provides = ["cases", "data"] if data else ["cases"]
    return parse_manifest(
        {
            "schemaVersion": 2,
            "id": "planner",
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
                "provides": provides,
                "globalInputs": ["go.mod", "cfg/base.yaml"],
                "extensions": [".go"],
            },
            "watch": {"ignore": ["**/vendor/**"]},
        }
    )


def plan(changes, *, data: bool = False, running: bool = False, roots=ROOTS):
    return plan_changes(
        changes,
        manifest(data=data),
        roots,
        project_root=".",
        results_dir="output/junit",
        running=running,
    )


def test_watch_extensions_union() -> None:
    manifest_obj = manifest()
    assert ".go" in watch_extensions(manifest_obj)


def test_global_input_rebuilds_all() -> None:
    tasks = plan([Change("go.mod")])
    assert [(task.kind, task.mode) for task in tasks] == [("cases", "all")]


def test_global_input_under_subdir_matches_starstar() -> None:
    tasks = plan([Change("cfg/base.yaml")])
    assert tasks[0].mode == "all"


def test_test_file_is_file_scoped() -> None:
    tasks = plan([Change("pkg/user_test.go")])
    assert tasks[0].kind == "cases"
    assert tasks[0].mode == "files"
    assert tasks[0].files == ("pkg/user_test.go",)


def test_unknown_file_under_test_root_rebuilds_cases() -> None:
    tasks = plan([Change("pkg/README.md")])
    assert tasks[0].mode == "all"


def test_code_change_rebuilds_cases() -> None:
    tasks = plan([Change("src/app.go")])
    assert tasks[0].mode == "all"


def test_ignored_paths_produce_nothing() -> None:
    assert plan([Change("pkg/vendor/lib.go")]) == []


def test_results_dir_ignored_while_running() -> None:
    roots = [ProjectRootV2("src", "code", ".")]
    assert plan([Change("output/junit/junit.xml")], running=True, roots=roots) == []
    assert plan([Change("output/junit/junit.xml")], running=False, roots=roots)


def test_data_file_is_file_scoped() -> None:
    tasks = plan([Change("testdata/users.csv")], data=True)
    assert tasks[0].kind == "data"
    assert tasks[0].mode == "files"


def test_data_kind_without_manifest_capability_is_ignored() -> None:
    tasks = plan([Change("testdata/users.csv")], data=False)
    assert tasks == []


def test_invalidate_all_short_circuits() -> None:
    tasks = plan_changes(
        [],
        manifest(data=True),
        ROOTS,
        invalidate_all=True,
    )
    assert [(task.kind, task.mode) for task in tasks] == [
        ("cases", "all"),
        ("data", "all"),
    ]


def test_no_manifest_or_no_analysis() -> None:
    assert plan_changes([Change("pkg/user_test.go")], None, ROOTS) == []


def test_batch_is_deduped() -> None:
    tasks = plan([Change("pkg/a_test.go"), Change("pkg/a_test.go")])
    assert tasks == [type(tasks[0])("cases", "files", files=("pkg/a_test.go",), reason="file")]
