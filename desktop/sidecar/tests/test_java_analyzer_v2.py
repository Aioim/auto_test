"""Reference Java analyzer v2: JUnit 5 annotations, Surefire keys."""

from __future__ import annotations

import sys
from pathlib import Path

from autotest_core.analysis.client import AnalyzerProcess
from autotest_core.analysis.units import validate_analyze_result, validate_diagnostic
from autotest_core.engines.manifest import load_manifest

from tests.helpers import new_temp_dir

ENGINE_DIR = Path(__file__).resolve().parents[3] / "engine" / "analyzer_v2_java"
ANALYZER = ENGINE_DIR / "analyzer.py"

TEST_FILE = """package com.acme;

import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;

class UserTest {
    @Test
    void testCreate() {
        // ...
    }

    @Tag("smoke")
    @Test
    void testList() {
        // ...
    }
}
"""


def make_project() -> Path:
    root = new_temp_dir() / "project"
    target = root / "src" / "test" / "java" / "com" / "acme" / "UserTest.java"
    target.parent.mkdir(parents=True)
    target.write_text(TEST_FILE, encoding="utf-8")
    return root


def test_manifest_is_v2_and_case_targets() -> None:
    manifest = load_manifest(ENGINE_DIR)
    assert manifest.id == "java-junit5"
    assert manifest.available["cases"] is True
    assert manifest.available["validate"] is True
    assert manifest.execution.targets is not None
    assert manifest.execution.targets.mode == "case"
    assert manifest.execution.targets.join == ","
    assert manifest.execution.results is not None
    assert manifest.execution.results.dir == "target/surefire-reports"


def test_analyzer_extracts_annotated_methods() -> None:
    root = make_project()
    process = AnalyzerProcess([sys.executable, str(ANALYZER)], cwd=ENGINE_DIR)
    try:
        process.start()
        raw = process.analyze(
            analysis_id="an-java",
            mode="all",
            roots=[{"id": "cases", "kind": "testCase", "path": "src/test/java"}],
            options={"projectRoot": str(root)},
        )
        result = validate_analyze_result(raw)
        cases = [
            case
            for unit in result["units"]
            for case in unit["payload"]["cases"]
        ]
        by_key = {case["key"]: case for case in cases}
        assert set(by_key) == {
            "src/test/java/com/acme/UserTest.java::UserTest.testCreate",
            "src/test/java/com/acme/UserTest.java::UserTest.testList",
        }
        create = by_key["src/test/java/com/acme/UserTest.java::UserTest.testCreate"]
        assert create["resultKeys"] == [
            "junit:com.acme.UserTest#testCreate",
            "allure:com.acme.UserTest.testCreate",
        ]
        assert create["runTarget"] == "com.acme.UserTest#testCreate"
        assert create["traits"]["framework"] == "junit5"
        assert create["traits"]["suite"] == ["com.acme"]
        listing = by_key["src/test/java/com/acme/UserTest.java::UserTest.testList"]
        assert listing["traits"]["tags"] == ["smoke"]
        assert listing["locator"]["line"] > 1
    finally:
        process.close()


def test_files_mode_and_stale() -> None:
    root = make_project()
    process = AnalyzerProcess([sys.executable, str(ANALYZER)], cwd=ENGINE_DIR)
    try:
        process.start()
        raw = process.analyze(
            analysis_id="an-java-files",
            mode="files",
            files=[
                "src/test/java/com/acme/UserTest.java",
                "src/test/java/com/acme/MissingTest.java",
            ],
            options={"projectRoot": str(root)},
        )
        result = validate_analyze_result(raw)
        assert len(result["units"]) == 1
        assert result["stale"] == ["src/test/java/com/acme/MissingTest.java"]
    finally:
        process.close()


def test_validate_reports_java_syntax() -> None:
    process = AnalyzerProcess([sys.executable, str(ANALYZER)], cwd=ENGINE_DIR)
    try:
        process.start()
        raw = process.validate(
            [
                {"uri": "Broken.java", "text": "package x;\nclass Broken {\n"},
                {"uri": "Good.java", "text": "package x;\nclass Good {}\n"},
            ]
        )
        diagnostics = raw["diagnostics"]
        assert len(diagnostics) == 1
        diagnostic = validate_diagnostic(diagnostics[0], "diagnostic")
        assert diagnostic["code"] == "JAVA_SYNTAX"
        assert diagnostic["line"] == 2
    finally:
        process.close()
