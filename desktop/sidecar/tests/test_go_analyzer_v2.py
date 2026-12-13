"""Reference Go analyzer v2: static test extraction and JUnit keys."""

from __future__ import annotations

import sys
from pathlib import Path

from autotest_core.analysis.client import AnalyzerProcess
from autotest_core.analysis.units import validate_analyze_result, validate_diagnostic
from autotest_core.engines.manifest import load_manifest

from tests.helpers import new_temp_dir

ENGINE_DIR = Path(__file__).resolve().parents[3] / "engine" / "analyzer_v2_go"
ANALYZER = ENGINE_DIR / "analyzer.py"

TEST_FILE = """package user

import "testing"

func TestCreateUser(t *testing.T) {
    t.Run("valid", func(t *testing.T) {
        // ...
    })
    t.Run("duplicate", func(t *testing.T) {
        // ...
    })
}

func TestList(t *testing.T) {
    // ...
}
"""


def make_project() -> Path:
    root = new_temp_dir() / "project"
    (root / "pkg").mkdir(parents=True)
    (root / "go.mod").write_text("module example.com/demo\n\ngo 1.22\n", encoding="utf-8")
    (root / "pkg" / "user_test.go").write_text(TEST_FILE, encoding="utf-8")
    return root


def analyze_all(process: AnalyzerProcess, root: Path):
    raw = process.analyze(
        analysis_id="an-go",
        mode="all",
        roots=[{"id": "cases", "kind": "testCase", "path": "pkg"}],
        options={"projectRoot": str(root)},
    )
    return validate_analyze_result(raw)


def test_manifest_is_v2_and_capable() -> None:
    manifest = load_manifest(ENGINE_DIR)
    assert manifest.id == "go-junit"
    assert manifest.available["cases"] is True
    assert manifest.available["validate"] is True
    assert manifest.execution.targets is not None
    assert manifest.execution.targets.mode == "file"
    assert manifest.execution.results is not None
    assert manifest.execution.results.format == "junit"


def test_analyzer_extracts_tests_and_subtests() -> None:
    root = make_project()
    process = AnalyzerProcess([sys.executable, str(ANALYZER)], cwd=ENGINE_DIR)
    try:
        process.start()
        result = analyze_all(process, root)
        cases = [
            case
            for unit in result["units"]
            for case in unit["payload"]["cases"]
        ]
        by_key = {case["key"]: case for case in cases}
        assert set(by_key) == {
            "pkg/user_test.go::TestCreateUser",
            "pkg/user_test.go::TestCreateUser/valid",
            "pkg/user_test.go::TestCreateUser/duplicate",
            "pkg/user_test.go::TestList",
        }
        parent = by_key["pkg/user_test.go::TestCreateUser"]
        assert parent["resultKeys"] == ["junit:example.com/demo/pkg#TestCreateUser"]
        assert parent["runTarget"] == "pkg/user_test.go::TestCreateUser"
        assert parent["locator"]["line"] >= 1
        assert parent["locator"]["endLine"] >= parent["locator"]["line"]
        assert parent["traits"]["framework"] == "go-test"
        child = by_key["pkg/user_test.go::TestCreateUser/valid"]
        assert child["resultKeys"] == [
            "junit:example.com/demo/pkg#TestCreateUser/valid"
        ]
        assert child["title"] == "TestCreateUser/valid"
    finally:
        process.close()


def test_files_mode_and_stale() -> None:
    root = make_project()
    process = AnalyzerProcess([sys.executable, str(ANALYZER)], cwd=ENGINE_DIR)
    try:
        process.start()
        raw = process.analyze(
            analysis_id="an-go-files",
            mode="files",
            files=["pkg/user_test.go", "pkg/missing_test.go", "pkg/data.txt"],
            options={"projectRoot": str(root)},
        )
        result = validate_analyze_result(raw)
        assert len(result["units"]) == 1
        assert result["stale"] == ["pkg/missing_test.go", "pkg/data.txt"]
    finally:
        process.close()


def test_validate_reports_go_syntax() -> None:
    process = AnalyzerProcess([sys.executable, str(ANALYZER)], cwd=ENGINE_DIR)
    try:
        process.start()
        raw = process.validate(
            [
                {"uri": "pkg/bad_test.go", "text": "package x\nfunc TestA(t *testing.T) {\n"},
                {"uri": "pkg/good_test.go", "text": "package x\nfunc TestA(t *testing.T) {}\n"},
            ]
        )
        diagnostics = raw["diagnostics"]
        assert len(diagnostics) == 1
        diagnostic = validate_diagnostic(diagnostics[0], "diagnostic")
        assert diagnostic["code"] == "GO_SYNTAX"
        assert diagnostic["line"] == 2
    finally:
        process.close()
