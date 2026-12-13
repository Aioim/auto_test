"""Pytest projects open without an engine package or manifest.

The product supports pytest only, so the bundled engine is app code: a
directory that looks like a pytest project must open fully usable without the
user writing ``autotest.engine.yaml`` or registering anything. These tests pin
that behaviour and the boundary around it (a plain Python directory must still
open read-only).
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from autotest_core.engines.builtin import BUILTIN_PYTEST_ID
from autotest_core.engines.registry import builtin_root
from autotest_core.methods import build_registry
from autotest_core.services.project import open_project
from autotest_core.services.scan import detect_pytest, scan_tree

from tests.helpers import ENGINE_FILE, make_context, new_temp_dir, write_script

requires_bundled = pytest.mark.skipif(
    builtin_root() is None, reason="bundled pytest engine not found in this checkout"
)


def pytest_project(tmp: Path, *, config: bool = True) -> Path:
    root = tmp / "proj"
    if config:
        write_script(root, "pytest.ini", "[pytest]\naddopts = -q\n")
    write_script(
        root,
        "tests/test_user.py",
        "def test_create_user():\n    assert True\n",
    )
    write_script(root, "test_data/cases/login.yaml", "user: admin\n")
    return root


def test_detection_prefers_a_pytest_config_marker() -> None:
    root = pytest_project(new_temp_dir())

    result = scan_tree(root)

    detected = result["pytest"]
    assert detected["detected"] is True
    assert detected["confidence"] == "high"
    assert "pytest.ini" in detected["evidence"]
    assert "tests" in detected["testDirs"]


def test_detection_falls_back_to_test_files() -> None:
    root = pytest_project(new_temp_dir(), config=False)

    result = detect_pytest(
        root,
        [
            {
                "path": "tests",
                "testFiles": 1,
                "testMarkers": [],
                "markers": [],
                "files": 1,
            }
        ],
    )

    assert result["detected"] is True
    assert result["confidence"] == "medium"


def test_detection_ignores_a_plain_python_directory() -> None:
    root = new_temp_dir() / "plain"
    write_script(root, "main.py", "print('hi')\n")
    write_script(root, "tests/.keep", "")

    assert scan_tree(root)["pytest"]["detected"] is False


@requires_bundled
def test_open_pytest_project_without_manifest_binds_builtin() -> None:
    root = pytest_project(new_temp_dir())
    context = make_context(new_temp_dir())
    try:
        project = open_project(context, str(root))

        assert project.engine is not None
        assert project.engine["id"] == BUILTIN_PYTEST_ID
        assert project.v2 is not None
        assert project.v2.engine_id == BUILTIN_PYTEST_ID
        assert [
            (rule.id, rule.kind, rule.relative) for rule in project.roots
        ] == [
            ("tests", "testCase", "tests"),
            ("cases", "testData", "test_data/cases"),
        ]
        assert not (root / ENGINE_FILE).exists()
        descriptor = root / ".autotest" / "autotest.project.yaml"
        assert descriptor.is_file()
        assert f'engine: {{ id: "{BUILTIN_PYTEST_ID}" }}' in descriptor.read_text(
            encoding="utf-8"
        )
        assert any("已按 pytest 项目使用内置引擎" in item for item in project.warnings)

        opened = build_registry().invoke("workspace.open", context, {})
        assert opened["available"] == {
            "cases": True,
            "data": True,
            "run": True,
            "edit": True,
        }
    finally:
        context.close()


@requires_bundled
def test_plain_directory_still_opens_read_only() -> None:
    root = new_temp_dir() / "plain"
    write_script(root, "main.py", "print('hi')\n")
    write_script(root, "tests/.keep", "")
    context = make_context(new_temp_dir())
    try:
        project = open_project(context, str(root))

        assert project.engine is None
        assert project.v2 is None
        assert not (root / ".autotest" / "autotest.project.yaml").exists()
        opened = build_registry().invoke("workspace.open", context, {})
        assert opened["available"] == {
            "cases": False,
            "data": False,
            "run": False,
            "edit": False,
        }
    finally:
        context.close()


@requires_bundled
def test_explicit_engine_choice_wins_over_autodetection() -> None:
    root = pytest_project(new_temp_dir(), config=False)
    write_script(
        root,
        ENGINE_FILE,
        """schemaVersion: 2
id: "custom-engine"
kind: "installed"
protocol: "2.1"
language: { id: "python", extensions: [".py"] }
runtime: { kind: "python" }
""",
    )
    context = make_context(new_temp_dir())
    try:
        project = open_project(context, str(root), engine_id="custom-engine")

        assert project.engine is not None
        assert project.engine["id"] == "custom-engine"
        assert not (root / ".autotest" / "autotest.project.yaml").exists()
    finally:
        context.close()


@requires_bundled
def test_config_set_accepts_the_builtin_id_without_registration() -> None:
    root = pytest_project(new_temp_dir())
    context = make_context(new_temp_dir())
    try:
        saved = build_registry().invoke(
            "project.config.set",
            context,
            {
                "path": str(root),
                "engineId": BUILTIN_PYTEST_ID,
                "roots": [{"id": "specs", "kind": "testCase", "path": "tests"}],
            },
        )
        assert saved["engineId"] == BUILTIN_PYTEST_ID
        assert context.registry_v2.find(BUILTIN_PYTEST_ID) is not None

        project = open_project(context, str(root))
        assert project.engine is not None
        assert project.engine["id"] == BUILTIN_PYTEST_ID
        assert [rule.id for rule in project.roots] == ["specs"]
    finally:
        context.close()


@requires_bundled
def test_auto_binding_keeps_roots_configured_by_the_user() -> None:
    root = pytest_project(new_temp_dir())
    context = make_context(new_temp_dir())
    try:
        build_registry().invoke(
            "project.config.set",
            context,
            {
                "path": str(root),
                "roots": [{"id": "cases", "kind": "testCase", "path": "tests"}],
            },
        )

        project = open_project(context, str(root))

        assert project.engine is not None
        assert project.engine["id"] == BUILTIN_PYTEST_ID
        assert [rule.id for rule in project.roots] == ["cases"]
    finally:
        context.close()


@requires_bundled
def test_disabled_builtin_engine_means_no_engine() -> None:
    root = pytest_project(new_temp_dir())
    context = make_context(new_temp_dir())
    try:
        open_project(context, str(root))
        build_registry().invoke(
            "engine.enable",
            context,
            {"engineId": BUILTIN_PYTEST_ID, "enabled": False},
        )

        reopened = open_project(context, str(root))

        assert reopened.engine is None
        assert any("已被禁用" in item for item in reopened.warnings)
    finally:
        context.close()


@requires_bundled
def test_auto_binding_covers_every_disjoint_test_root() -> None:
    root = new_temp_dir() / "proj"
    write_script(root, "pytest.ini", "[pytest]\n")
    write_script(root, "tests/api/test_a.py", "def test_a():\n    assert True\n")
    write_script(root, "tests/e2e/test_b.py", "def test_b():\n    assert True\n")
    write_script(root, "qa/smoke/test_c.py", "def test_c():\n    assert True\n")
    write_script(root, "test_data/cases/users.yaml", "user: admin\n")
    context = make_context(new_temp_dir())
    try:
        project = open_project(context, str(root))

        roots = {(rule.kind, rule.relative) for rule in project.roots}
        assert ("testCase", "tests") in roots
        assert ("testCase", "qa/smoke") in roots
        assert ("testData", "test_data/cases") in roots
        # 叶子被父目录覆盖，不会重复收集同一批用例。
        assert ("testCase", "tests/api") not in roots
        assert ("testCase", "tests/e2e") not in roots
    finally:
        context.close()


def wait_for_run(
    registry, context, run_id: str, expected: set[str], timeout: float = 30.0
):
    deadline = time.monotonic() + timeout
    status: dict = {}
    while time.monotonic() < deadline:
        status = registry.invoke("run.status", context, {"runId": run_id})
        if status.get("status") in expected or status.get("state") in expected:
            return status
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not reach {expected}: {status}")


@requires_bundled
def test_pytest_project_collects_and_runs_without_a_manifest() -> None:
    """The whole product loop: open a directory -> cases -> run -> ledger."""
    root = pytest_project(new_temp_dir(), config=False)
    context = make_context(new_temp_dir())
    try:
        project = open_project(context, str(root))
        assert project.engine is not None
        assert project.engine["id"] == BUILTIN_PYTEST_ID

        registry = build_registry()
        collected = registry.invoke("workspace.get", context, {"kind": "cases"})
        keys = [
            case["key"]
            for unit in collected["units"]
            for case in unit["payload"]["cases"]
        ]
        assert keys == ["tests/test_user.py::test_create_user"]

        started = registry.invoke("run.start", context, {"label": "all"})
        status = wait_for_run(registry, context, started["runId"], {"passed", "failed"})
        assert status["status"] == "passed"
        assert status["counts"]["total"] == 1
        assert status["counts"]["passed"] == 1
        assert status["counts"]["unmatched"] == 0
    finally:
        context.close()
