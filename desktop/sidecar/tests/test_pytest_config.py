"""Pytest config reading: the ``--junitxml`` conflict must be visible, not silent."""

from __future__ import annotations

from pathlib import Path

from autotest_core.methods import build_registry
from autotest_core.services.project import open_project
from autotest_core.services.pytest_config import (
    junitxml_conflict,
    read_pytest_config,
)

from tests.helpers import make_context, new_temp_dir, write_script


def write_pytest_project(text: str, *, name: str = "pytest.ini") -> Path:
    root = new_temp_dir() / "project"
    write_script(root, "tests/test_a.py", "def test_a():\n    assert True\n")
    write_script(root, name, text)
    return root


def test_pytest_ini_addopts_junitxml() -> None:
    root = write_pytest_project("[pytest]\naddopts = -q --junitxml=reports/junit.xml\n")

    config = read_pytest_config(root)
    assert config is not None
    assert config.path == root / "pytest.ini"
    assert config.junitxml == "reports/junit.xml"
    assert junitxml_conflict(root) is not None


def test_pyproject_addopts_list() -> None:
    root = write_pytest_project(
        '[tool.pytest.ini_options]\naddopts = ["-q", "--junitxml=build/x.xml"]\n',
        name="pyproject.toml",
    )

    config = read_pytest_config(root)
    assert config is not None
    assert config.junitxml == "build/x.xml"


def test_setup_cfg_and_tox_ini_sections() -> None:
    for name in ("setup.cfg", "tox.ini"):
        root = write_pytest_project(
            "[tool:pytest]\naddopts = --junitxml out.xml\n", name=name
        )
        config = read_pytest_config(root)
        assert config is not None, name
        assert config.junitxml == "out.xml", name


def test_pytest_ini_wins_over_pyproject() -> None:
    root = write_pytest_project("[pytest]\naddopts = --junitxml=a.xml\n")
    write_script(
        root,
        "pyproject.toml",
        '[tool.pytest.ini_options]\naddopts = "--junitxml=b.xml"\n',
    )

    config = read_pytest_config(root)
    assert config is not None
    assert config.junitxml == "a.xml"


def test_no_config_returns_none() -> None:
    root = new_temp_dir()
    write_script(root, "tests/test_a.py", "def test_a():\n    assert True\n")

    assert read_pytest_config(root) is None
    assert junitxml_conflict(root) is None


def test_open_and_validate_surface_the_conflict() -> None:
    root = write_pytest_project("[pytest]\naddopts = -q --junitxml=reports/junit.xml\n")
    context = make_context(new_temp_dir())
    try:
        project = open_project(context, str(root))
        assert any("junitxml" in item for item in project.warnings), project.warnings

        validation = build_registry().invoke("project.validate", context, {})
        checks = {item["name"]: item for item in validation["checks"]}
        assert checks["pytestConfig"]["status"] == "warn"
        assert "junitxml" in checks["pytestConfig"]["message"]
        assert validation["valid"] is True
    finally:
        context.close()


def test_validate_reports_a_clean_pytest_config() -> None:
    root = write_pytest_project("[pytest]\naddopts = -q\n")
    context = make_context(new_temp_dir())
    try:
        open_project(context, str(root))
        validation = build_registry().invoke("project.validate", context, {})
        checks = {item["name"]: item for item in validation["checks"]}
        assert checks["pytestConfig"]["status"] == "ok"
    finally:
        context.close()
