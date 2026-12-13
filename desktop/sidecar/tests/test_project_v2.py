"""Project descriptor v2: roots, optional engine, strict schema."""

from __future__ import annotations

import pytest
from autotest_core.project import (
    PROJECT_FILE,
    ProjectFileV2,
    ProjectFileV2Error,
    ProjectRootV2,
    load_project_file_v2,
    parse_project_file_v2,
    project_file_path,
    render_project_file_v2,
    write_project_file_v2,
)

from tests.helpers import new_temp_dir, write_project_file


def parse(text: str) -> ProjectFileV2:
    return parse_project_file_v2(text, new_temp_dir() / PROJECT_FILE)


def test_minimal_project_without_engine() -> None:
    project = parse(
        """
schemaVersion: 2
roots:
  - { id: "cases", kind: "testCase", path: "tests" }
  - { id: "data", kind: "testData", path: "test_data" }
  - { id: "src", kind: "code", path: "src" }
"""
    )
    assert project.engine_id is None
    assert [root.id for root in project.roots] == ["cases", "data", "src"]
    assert project.roots[0].kind == "testCase"
    assert project.describe()["engine"] is None


def test_engine_reference() -> None:
    project = parse('schemaVersion: 2\nengine: { id: "go-junit" }\n')
    assert project.engine_id == "go-junit"
    assert project.roots == ()


def test_v1_is_rejected_with_rebuild_code() -> None:
    with pytest.raises(ProjectFileV2Error) as excinfo:
        parse('schemaVersion: 1\nengine: { id: "builtin-pytest" }\n')
    assert excinfo.value.code == "E_SCHEMA_V2_REQUIRED"


@pytest.mark.parametrize(
    "text",
    [
        "schemaVersion: 3",
        "schemaVersion: 2\nunknown: 1",
        'schemaVersion: 2\nengine: { id: "Bad Id" }',
        'schemaVersion: 2\nengine: { id: "x", manifest: "m.yaml" }',
        'schemaVersion: 2\nroots: [{ id: "a", kind: "other", path: "x" }]',
        'schemaVersion: 2\nroots: [{ id: "a", kind: "code", path: "../x" }]',
        'schemaVersion: 2\nroots: [{ id: "a", kind: "code", path: "C:/x" }]',
        'schemaVersion: 2\nroots: [{ id: "a", kind: "code", path: "x" }, { id: "a", kind: "code", path: "y" }]',
        'schemaVersion: 2\nroots: [{ id: "a", kind: "code", path: "x", extra: 1 }]',
    ],
)
def test_invalid_files(text: str) -> None:
    with pytest.raises(ProjectFileV2Error):
        parse(text)


def test_load_missing_returns_none() -> None:
    assert load_project_file_v2(new_temp_dir()) is None


def test_load_file_from_autotest_dir() -> None:
    root = new_temp_dir()
    write_project_file(
        root, 'schemaVersion: 2\nroots: [{ id: "cases", kind: "testCase", path: "tests" }]\n'
    )
    project = load_project_file_v2(root)
    assert project is not None
    assert project.root == root
    assert project.directory == root / ".autotest"
    assert project.path == root / ".autotest" / PROJECT_FILE
    assert project.roots[0].path == "tests"


def test_root_location_file_is_not_read() -> None:
    """The legacy project-root location must never be picked up."""
    root = new_temp_dir()
    (root / PROJECT_FILE).write_text(
        'schemaVersion: 2\nroots: [{ id: "cases", kind: "testCase", path: "tests" }]\n',
        encoding="utf-8",
    )
    assert load_project_file_v2(root) is None


def test_render_round_trips_and_is_idempotent() -> None:
    roots = [
        ProjectRootV2(id="cases", kind="testCase", path="qa/tests"),
        ProjectRootV2(id="data", kind="testData", path="."),
    ]
    text = render_project_file_v2(roots, engine_id="builtin-pytest")
    assert "自动生成" in text  # 生成物必须自称生成物
    parsed = parse_project_file_v2(text, new_temp_dir() / PROJECT_FILE)
    assert [root.describe() for root in parsed.roots] == [
        {"id": "cases", "kind": "testCase", "path": "qa/tests"},
        {"id": "data", "kind": "testData", "path": "."},
    ]
    assert parsed.engine_id == "builtin-pytest"

    root_dir = new_temp_dir()
    first = write_project_file_v2(root_dir, roots, engine_id="builtin-pytest")
    assert first == project_file_path(root_dir)
    before = first.stat().st_mtime_ns
    # Same configuration -> identical content -> the file is not touched, so a
    # watcher does not see a change on every open.
    write_project_file_v2(root_dir, roots, engine_id="builtin-pytest")
    assert first.stat().st_mtime_ns == before
    assert load_project_file_v2(root_dir).roots[1].path == "."

