"""Command composition: placeholders, targets, filters, Windows wrapping."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from autotest_core.engines.manifest import parse_manifest
from autotest_core.execution.command import (
    CommandError,
    build_command,
    merge_env,
    quote_windows_arg,
)

from tests.helpers import new_temp_dir


def make_manifest(execution: dict | None, **overrides):
    data = {
        "schemaVersion": 2,
        "id": "cmd-engine",
        "kind": "project",
        "protocol": "2.1",
        "language": {"id": "go", "extensions": [".go"]},
        "runtime": {"kind": "shell"},
    }
    if execution is not None:
        data["execution"] = execution
    data.update(overrides)
    return parse_manifest(data)


def project() -> Path:
    root = new_temp_dir() / "project"
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "a.py").write_text("x", encoding="utf-8")
    (root / "tests" / "b.py").write_text("y", encoding="utf-8")
    return root


def test_basic_command() -> None:
    root = project()
    manifest = make_manifest({"mode": "command", "argv": ["fake-runner", "--x"]})
    plan = build_command(manifest, root)
    assert plan.argv[0] == "fake-runner"
    assert plan.argv[1:] == ("--x",)
    assert plan.cwd == root
    assert plan.shell_wrapped is False


def test_results_and_project_root_placeholders() -> None:
    root = project()
    (root / "sub").mkdir()
    manifest = make_manifest(
        {
            "mode": "command",
            "cwd": "sub",
            "argv": [
                "fake-runner",
                "--out",
                "{resultsDir}",
                "--root",
                "{projectRoot}",
            ],
            "results": {"format": "junit", "dir": "out/junit"},
        }
    )
    plan = build_command(manifest, root)
    out = Path(plan.argv[2])
    assert not out.is_absolute()
    assert out == Path(os.path.relpath(root / "out" / "junit", root / "sub"))
    assert Path(plan.argv[4]) == root


def test_results_dir_requires_results_spec() -> None:
    manifest = make_manifest(
        {"mode": "command", "argv": ["fake-runner", "{resultsDir}"]}
    )
    with pytest.raises(CommandError):
        build_command(manifest, project())


def test_file_targets_repeat_group() -> None:
    root = project()
    manifest = make_manifest(
        {
            "mode": "command",
            "argv": ["fake-runner"],
            "targets": {"mode": "file", "argv": ["--test", "{target}"]},
        }
    )
    plan = build_command(manifest, root, targets=["tests/a.py", "tests/b.py"])
    assert plan.argv == (
        "fake-runner",
        "--test",
        os.path.join("tests", "a.py"),
        "--test",
        os.path.join("tests", "b.py"),
    )


def test_file_targets_from_subdirectory() -> None:
    root = project()
    (root / "pkg").mkdir()
    manifest = make_manifest(
        {
            "mode": "command",
            "cwd": "pkg",
            "argv": ["fake-runner"],
            "targets": {"mode": "file", "argv": ["{target}"]},
        }
    )
    plan = build_command(manifest, root, targets=["tests/a.py"])
    assert plan.argv[1] == os.path.join("..", "tests", "a.py")


def test_targets_join_and_default() -> None:
    root = project()
    manifest = make_manifest(
        {
            "mode": "command",
            "argv": ["fake-runner"],
            "targets": {
                "mode": "file",
                "argv": ["--files={targets}"],
                "join": ";",
                "default": ["tests"],
            },
        }
    )
    default_plan = build_command(manifest, root)
    assert default_plan.argv[1] == "--files=" + "tests"
    joined = build_command(manifest, root, targets=["tests/a.py", "tests/b.py"])
    assert joined.argv[1] == "--files=" + ";".join(
        os.path.join("tests", name) for name in ("a.py", "b.py")
    )


def test_case_targets_are_opaque() -> None:
    root = project()
    manifest = make_manifest(
        {
            "mode": "command",
            "argv": ["fake-runner"],
            "targets": {"mode": "case", "argv": ["-Dtest={targets}"], "join": ","},
        }
    )
    plan = build_command(
        manifest,
        root,
        targets=["com.acme.UserTest#testCreate", "com.acme.UserTest#testList"],
    )
    assert plan.argv[1] == (
        "-Dtest=com.acme.UserTest#testCreate,com.acme.UserTest#testList"
    )


def test_targets_without_declaration_rejected() -> None:
    manifest = make_manifest({"mode": "command", "argv": ["fake-runner"]})
    with pytest.raises(CommandError) as excinfo:
        build_command(manifest, project(), targets=["tests/a.py"])
    assert excinfo.value.code == "E_UNSUPPORTED"


def test_filters_and_env() -> None:
    manifest = make_manifest(
        {
            "mode": "command",
            "argv": ["fake-runner"],
            "filters": {"tag": ["-m", "{value}"], "name": ["-k", "{value}"]},
            "env": {"argv": ["--env", "{value}"]},
        }
    )
    plan = build_command(
        manifest,
        project(),
        filters={"tag": ["smoke", "fast"], "name": "create"},
        env="beta",
    )
    assert plan.argv == (
        "fake-runner",
        "-m",
        "smoke",
        "-m",
        "fast",
        "-k",
        "create",
        "--env",
        "beta",
    )


def test_unknown_filter_rejected() -> None:
    manifest = make_manifest(
        {
            "mode": "command",
            "argv": ["fake-runner"],
            "filters": {"tag": ["-m", "{value}"]},
        }
    )
    with pytest.raises(CommandError) as excinfo:
        build_command(manifest, project(), filters={"owner": "me"})
    assert excinfo.value.code == "E_UNSUPPORTED_FILTER"


def test_non_command_mode_rejected() -> None:
    manifest = make_manifest({"mode": "none", "results": {"format": "junit", "dir": "out"}})
    with pytest.raises(CommandError) as excinfo:
        build_command(manifest, project())
    assert excinfo.value.code == "E_UNSUPPORTED"


def test_merge_env_whitelist_and_path_append() -> None:
    merged = merge_env(
        base={
            "PATH": "base",
            "SECRET_TOKEN": "leak",
            "PYTHONPATH": "py",
            "JAVA_HOME": "jdk",
        },
        runtime_env={"PATH": "extra", "FOO": "one", "JAVA_HOME": "jdk2"},
        extra={"FOO": "two", "PATH": "more"},
    )
    assert "SECRET_TOKEN" not in merged
    assert merged["PYTHONPATH"] == "py"
    assert merged["JAVA_HOME"] == "jdk2"
    assert merged["FOO"] == "two"
    assert merged["PATH"].startswith("base" + os.pathsep)
    assert merged["PATH"].endswith("more")


@pytest.mark.skipif(os.name != "nt", reason="Windows 批处理包装")
def test_windows_batch_wrapping() -> None:
    root = project()
    script = root / "run.cmd"
    script.write_text("@echo off\r\n", encoding="utf-8")
    manifest = make_manifest(
        {
            "mode": "command",
            "argv": ["./run.cmd", "--target"],
            "targets": {"mode": "file", "argv": ["{target}"]},
        }
    )
    plan = build_command(manifest, root, targets=["tests/a.py"])
    assert plan.shell_wrapped is True
    assert Path(plan.argv[0]).name.lower() in ("cmd.exe", "cmd")
    assert "run.cmd" in plan.argv[-1]
    assert "--target" in plan.argv[-1]


@pytest.mark.skipif(os.name != "nt", reason="Windows 批处理包装")
def test_windows_metacharacters_rejected() -> None:
    root = project()
    (root / "run.cmd").write_text("@echo off\r\n", encoding="utf-8")
    manifest = make_manifest(
        {
            "mode": "command",
            "argv": ["./run.cmd"],
            "targets": {"mode": "file", "argv": ["{target}"]},
        }
    )
    with pytest.raises(CommandError) as excinfo:
        build_command(manifest, root, targets=["tests/a&b.py"])
    assert excinfo.value.code == "E_SCHEMA"


def test_quote_windows_arg() -> None:
    assert quote_windows_arg("plain") == "plain"
    assert quote_windows_arg("a b") == '"a b"'
    assert quote_windows_arg("a&b") == '"a&b"'


def test_python_executable_is_resolved() -> None:
    manifest = make_manifest(
        {"mode": "command", "argv": [sys.executable, "-c", "print(1)"]}
    )
    plan = build_command(manifest, project())
    assert Path(plan.argv[0]).resolve() == Path(sys.executable).resolve()
