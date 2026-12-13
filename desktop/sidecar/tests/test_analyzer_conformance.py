"""Conformance: the three reference analyzers pass the same harness."""

from __future__ import annotations

import sys
from pathlib import Path

from conformance.runner import run_conformance

from tests.helpers import new_temp_dir

ROOT = Path(__file__).resolve().parents[3] / "engine"


def python_analyzer() -> tuple[Path, Path, list[dict[str, str]], dict]:
    engine = ROOT / "analyzer_v2"
    project = new_temp_dir() / "python"
    (project / "tests").mkdir(parents=True)
    (project / "tests" / "test_users.py").write_text(
        "def test_add():\n    assert 1 + 1 == 2\n", encoding="utf-8"
    )
    return (
        engine,
        project,
        [{"id": "cases", "kind": "testCase", "path": "tests"}],
        {
            "invalid": {"uri": "tests/bad.py", "text": "def broken(:\n    pass\n"},
            "valid": {"uri": "tests/good.py", "text": "def test_ok():\n    pass\n"},
            "code": "PY_SYNTAX",
        },
    )


def go_analyzer() -> tuple[Path, Path, list[dict[str, str]], dict]:
    engine = ROOT / "analyzer_v2_go"
    project = new_temp_dir() / "go"
    (project / "pkg").mkdir(parents=True)
    (project / "go.mod").write_text("module example.com/demo\n\ngo 1.22\n", encoding="utf-8")
    (project / "pkg" / "user_test.go").write_text(
        'package user\n\nimport "testing"\n\nfunc TestA(t *testing.T) {}\n',
        encoding="utf-8",
    )
    return (
        engine,
        project,
        [{"id": "cases", "kind": "testCase", "path": "pkg"}],
        {
            "invalid": {
                "uri": "pkg/bad_test.go",
                "text": "package user\nfunc TestA(t *testing.T) {\n",
            },
            "valid": {"uri": "pkg/good_test.go", "text": "package user\nfunc TestA(t *testing.T) {}\n"},
            "code": "GO_SYNTAX",
        },
    )


def java_analyzer() -> tuple[Path, Path, list[dict[str, str]], dict]:
    engine = ROOT / "analyzer_v2_java"
    project = new_temp_dir() / "java"
    target = project / "src" / "test" / "java" / "com" / "acme" / "UserTest.java"
    target.parent.mkdir(parents=True)
    target.write_text(
        "package com.acme;\n\nimport org.junit.jupiter.api.Test;\n\n"
        "class UserTest {\n    @Test\n    void testA() {}\n}\n",
        encoding="utf-8",
    )
    return (
        engine,
        project,
        [{"id": "cases", "kind": "testCase", "path": "src/test/java"}],
        {
            "invalid": {"uri": "Broken.java", "text": "package x;\nclass Broken {\n"},
            "valid": {"uri": "Good.java", "text": "package x;\nclass Good {}\n"},
            "code": "JAVA_SYNTAX",
        },
    )


def check(adapter) -> None:
    engine, project, roots, fixture = adapter()
    report = run_conformance(
        [sys.executable, str(engine / "analyzer.py")],
        cwd=engine,
        project_root=project,
        roots=roots,
        validate_fixture=fixture,
    )
    failed = [item for item in report.checks if not item.ok]
    assert report.ok, [(item.name, item.detail) for item in failed]


def test_python_analyzer_passes_conformance() -> None:
    check(python_analyzer)


def test_go_analyzer_passes_conformance() -> None:
    check(go_analyzer)


def test_java_analyzer_passes_conformance() -> None:
    check(java_analyzer)
