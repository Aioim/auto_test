"""End-to-end: Python analyzer v2 → command run → JUnit join → ledger."""

from __future__ import annotations

import sys
from pathlib import Path

from autotest_core.analysis.client import AnalyzerProcess
from autotest_core.analysis.units import validate_analyze_result
from autotest_core.engines.manifest import load_manifest
from autotest_core.execution.pipeline import RunRequest, execute_run
from autotest_core.ledger.store import RunLedger

from tests.helpers import new_temp_dir

ENGINE_DIR = Path(__file__).resolve().parents[3] / "engine" / "analyzer_v2"
ANALYZER = ENGINE_DIR / "analyzer.py"

TEST_FILE = """
def test_add():
    assert 1 + 1 == 2
"""


def test_python_project_runs_and_joins() -> None:
    root = new_temp_dir() / "project"
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "test_users.py").write_text(TEST_FILE, encoding="utf-8")
    manifest = load_manifest(ENGINE_DIR)

    process = AnalyzerProcess([sys.executable, str(ANALYZER)], cwd=ENGINE_DIR)
    try:
        process.start()
        raw = process.analyze(
            analysis_id="an-e2e",
            mode="all",
            roots=[{"id": "cases", "kind": "testCase", "path": "tests"}],
            options={"projectRoot": str(root)},
        )
        result = validate_analyze_result(raw)
        cases = [
            case
            for unit in result["units"]
            for case in unit["payload"]["cases"]
        ]
        assert [case["key"] for case in cases] == ["tests/test_users.py::test_add"]
    finally:
        process.close()

    ledger = RunLedger(new_temp_dir())
    run = execute_run(
        RunRequest(project_root=root, manifest=manifest, cases=cases, label="all"),
        ledger,
    )
    assert run["state"] == "succeeded"
    assert run["counts"]["total"] == 1
    assert run["counts"]["passed"] == 1
    assert run["counts"]["unmatched"] == 0
    assert run["cases"][0]["key"] == "tests/test_users.py::test_add"
    assert ledger.latest("python-ast")["id"] == run["id"]
