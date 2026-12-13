"""Reference Python analyzer v2: AST cases, resultKeys, validate."""

from __future__ import annotations

import sys
from pathlib import Path

from autotest_core.analysis.client import AnalyzerProcess
from autotest_core.analysis.units import validate_analyze_result, validate_diagnostic
from autotest_core.engines.manifest import load_manifest

from tests.helpers import new_temp_dir

ENGINE_DIR = Path(__file__).resolve().parents[3] / "engine" / "analyzer_v2"
ANALYZER = ENGINE_DIR / "analyzer.py"

TEST_FILE = """
def test_add():
    assert 1 + 1 == 2


class TestUsers:
    def test_create(self):
        assert True

    def test_list(self):
        assert True


def helper():
    return 1
"""


def make_project() -> Path:
    root = new_temp_dir() / "project"
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "test_users.py").write_text(TEST_FILE, encoding="utf-8")
    return root


def analyze_all(process: AnalyzerProcess, root: Path):
    raw = process.analyze(
        analysis_id="an-py",
        mode="all",
        roots=[{"id": "cases", "kind": "testCase", "path": "tests"}],
        options={"projectRoot": str(root)},
    )
    return validate_analyze_result(raw)


def test_manifest_is_v2_and_capable() -> None:
    manifest = load_manifest(ENGINE_DIR)
    assert manifest.id == "python-ast"
    assert manifest.protocol.major == 2
    assert manifest.available["cases"] is True
    assert manifest.available["validate"] is True
    assert manifest.analysis is not None
    assert manifest.analysis.adapter is not None
    assert manifest.analysis.adapter.command == ("python", "analyzer.py")


def test_analyzer_collects_module_and_class_cases() -> None:
    root = make_project()
    process = AnalyzerProcess([sys.executable, str(ANALYZER)], cwd=ENGINE_DIR)
    try:
        hello = process.start()
        assert "analyze" in hello.capabilities
        assert "validate" in hello.capabilities
        result = analyze_all(process, root)
        cases = [
            case
            for unit in result["units"]
            for case in unit["payload"]["cases"]
        ]
        by_key = {case["key"]: case for case in cases}
        assert set(by_key) == {
            "tests/test_users.py::test_add",
            "tests/test_users.py::TestUsers.test_create",
            "tests/test_users.py::TestUsers.test_list",
        }
        assert by_key["tests/test_users.py::test_add"]["resultKeys"] == [
            "junit:tests.test_users#test_add"
        ]
        assert by_key["tests/test_users.py::TestUsers.test_create"]["resultKeys"] == [
            "junit:tests.test_users.TestUsers#test_create"
        ]
        assert by_key["tests/test_users.py::TestUsers.test_create"]["runTarget"] == (
            "tests/test_users.py::TestUsers.test_create"
        )
        case = by_key["tests/test_users.py::TestUsers.test_list"]
        assert case["locator"]["line"] > 0
        assert case["locator"]["endLine"] >= case["locator"]["line"]
        assert case["traits"]["framework"] == "pytest"
    finally:
        process.close()


def test_files_mode_and_stale() -> None:
    root = make_project()
    process = AnalyzerProcess([sys.executable, str(ANALYZER)], cwd=ENGINE_DIR)
    try:
        process.start()
        raw = process.analyze(
            analysis_id="an-files",
            mode="files",
            files=["tests/test_users.py", "tests/missing.py"],
            roots=[{"id": "cases", "kind": "testCase", "path": "tests"}],
            options={"projectRoot": str(root)},
        )
        result = validate_analyze_result(raw)
        assert len(result["units"]) == 1
        assert result["stale"] == ["tests/missing.py"]
    finally:
        process.close()


def test_validate_reports_syntax_errors() -> None:
    process = AnalyzerProcess([sys.executable, str(ANALYZER)], cwd=ENGINE_DIR)
    try:
        process.start()
        raw = process.validate(
            [
                {"uri": "tests/bad.py", "text": "def broken(:\n    pass\n"},
                {"uri": "tests/good.py", "text": "def test_ok():\n    pass\n"},
            ]
        )
        diagnostics = raw["diagnostics"]
        assert len(diagnostics) == 1
        diagnostic = validate_diagnostic(diagnostics[0], "diagnostic")
        assert diagnostic["code"] == "PY_SYNTAX"
        assert diagnostic["line"] >= 1
    finally:
        process.close()
