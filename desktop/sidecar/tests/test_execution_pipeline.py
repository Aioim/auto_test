"""End-to-end L0/L1: run a command, parse JUnit, join, append to the ledger."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from autotest_core.engines.manifest import parse_manifest
from autotest_core.execution.command import CommandError
from autotest_core.execution.pipeline import (
    RunRequest,
    clean_results_dir,
    execute_run,
    import_results,
)
from autotest_core.ledger.store import LedgerError, RunLedger
from autotest_core.results.parsers.junit import ResultsError

from tests.helpers import new_temp_dir

REPORT = """import pathlib, sys
print("run output")
out = pathlib.Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
(out / "junit.xml").write_text('''<testsuite>
  <testcase classname="pkg/user" name="TestCreateUser" time="0.5" file="pkg/user_test.go">
    <system-out>hello from test</system-out>
  </testcase>
  <testcase classname="pkg/user" name="TestListUsers" time="0.25" file="pkg/user_test.go"/>
</testsuite>''', encoding="utf-8")
"""

CASES = [
    {
        "key": "pkg/user.TestCreateUser",
        "title": "TestCreateUser",
        "locator": {"uri": "pkg/user_test.go"},
        "resultKeys": ["junit:pkg/user#TestCreateUser"],
    },
    {
        "key": "pkg/user.TestListUsers",
        "title": "TestListUsers",
        "locator": {"uri": "pkg/user_test.go"},
        "resultKeys": ["junit:pkg/user#TestListUsers"],
    },
]


def make_project(*, exit_code: int = 0, extra_xml: str = "") -> tuple[Path, Path]:
    root = new_temp_dir() / "project"
    root.mkdir()
    script = root / "report.py"
    body = REPORT
    if exit_code:
        body += f"\nraise SystemExit({exit_code})\n"
    script.write_text(body, encoding="utf-8")
    return root, script


def make_manifest(root: Path, script: Path, *, clean: bool = True, artifacts: str = "copy"):
    return parse_manifest(
        {
            "schemaVersion": 2,
            "id": "junit-engine",
            "kind": "project",
            "protocol": "2.1",
            "language": {"id": "python", "extensions": [".py"]},
            "runtime": {"kind": "python"},
            "execution": {
                "mode": "command",
                "argv": [sys.executable, str(script), "{resultsDir}"],
                "results": {
                    "format": "junit",
                    "dir": "out/junit",
                    "clean": "run" if clean else "none",
                    "artifacts": artifacts,
                },
            },
        }
    )


def test_run_joins_results_and_writes_ledger() -> None:
    root, script = make_project()
    manifest = make_manifest(root, script)
    ledger = RunLedger(new_temp_dir())
    stale = root / "out" / "junit" / "stale.xml"
    stale.parent.mkdir(parents=True)
    stale.write_text("<testsuite/>", encoding="utf-8")

    run = execute_run(
        RunRequest(project_root=root, manifest=manifest, cases=CASES, label="all"),
        ledger,
    )

    assert run["state"] == "succeeded"
    assert run["exitCode"] == 0
    assert run["counts"] == {
        "total": 2,
        "passed": 2,
        "failed": 0,
        "skipped": 0,
        "broken": 0,
        "error": 0,
        "unknown": 0,
        "unmatched": 0,
    }
    assert run["catalogCount"] == 2
    assert [case["key"] for case in run["cases"]] == [
        "pkg/user.TestCreateUser",
        "pkg/user.TestListUsers",
    ]
    assert all(case["matchedBy"] == "alias" for case in run["cases"])
    assert run["cases"][0]["stdout"] == "hello from test"
    assert run["log"].endswith("/run.log")
    assert "run output" in (ledger.read_log("junit-engine", run["id"]) or "")
    assert run["artifacts"]["mode"] == "copy"
    assert run["artifacts"]["files"] >= 1
    copied = ledger.read_artifact("junit-engine", run["id"], "results/junit.xml")
    assert b"<testsuite" in copied
    assert run["results"] == {"format": "junit", "dir": "out/junit"}
    assert run["mode"] == "command"
    assert run["source"] == "live"
    assert not stale.exists()
    assert ledger.latest("junit-engine")["id"] == run["id"]


def test_unmatched_results_are_visible_and_not_counted_passed() -> None:
    root, script = make_project(extra_xml="")
    manifest = make_manifest(root, script)
    ledger = RunLedger(new_temp_dir())
    # Rewrite the report to contain one extra case that the catalog lacks.
    script.write_text(
        REPORT.replace(
            "</testsuite>",
            '<testcase classname="pkg/user" name="Ghost" time="0.1"/></testsuite>',
        ),
        encoding="utf-8",
    )
    run = execute_run(
        RunRequest(project_root=root, manifest=manifest, cases=CASES), ledger
    )
    assert run["counts"]["total"] == 3
    assert run["counts"]["passed"] == 2
    assert run["counts"]["unmatched"] == 1
    assert run["unmatched"][0]["title"] == "Ghost"
    assert len(run["cases"]) == 2


def test_non_zero_exit_still_imports_results() -> None:
    root, script = make_project(exit_code=2)
    manifest = make_manifest(root, script)
    ledger = RunLedger(new_temp_dir())
    run = execute_run(
        RunRequest(project_root=root, manifest=manifest, cases=CASES), ledger
    )
    assert run["state"] == "failed"
    assert run["exitCode"] == 2
    assert run["counts"]["total"] == 2


def test_import_without_running() -> None:
    root, script = make_project()
    manifest = make_manifest(root, script)
    (root / "out" / "junit").mkdir(parents=True)
    (root / "out" / "junit" / "junit.xml").write_text(
        '<testsuite><testcase classname="pkg/user" name="TestCreateUser"/></testsuite>',
        encoding="utf-8",
    )
    ledger = RunLedger(new_temp_dir())
    run = import_results(manifest, root, cases=CASES, ledger=ledger)
    assert run["source"] == "import"
    assert run["command"] == []
    assert run["counts"]["total"] == 1
    assert run["cases"][0]["key"] == "pkg/user.TestCreateUser"
    assert run["importedFrom"] == "out/junit"
    assert run["importFormat"] == "junit"
    assert run["mode"] == "import"
    assert run["artifacts"]["mode"] == "copy"
    assert ledger.read_artifact(
        "junit-engine", run["id"], "results/junit.xml"
    )


def test_command_without_results_is_a_manual_run() -> None:
    root, _script = make_project()
    manifest = parse_manifest(
        {
            "schemaVersion": 2,
            "id": "manual-engine",
            "kind": "project",
            "protocol": "2.1",
            "language": {"id": "python"},
            "runtime": {"kind": "python"},
            "execution": {
                "mode": "command",
                "argv": [sys.executable, "-c", "print('hello')"],
            },
        }
    )
    ledger = RunLedger(new_temp_dir())
    run = execute_run(
        RunRequest(
            project_root=root,
            manifest=manifest,
            source="manual",
            label="manual",
        ),
        ledger,
    )
    assert run["source"] == "manual"
    assert run["counts"]["total"] == 0
    assert run["cases"] == []
    assert run["state"] == "succeeded"


def test_reference_artifacts_do_not_copy() -> None:
    root, script = make_project()
    manifest = make_manifest(root, script, artifacts="reference")
    ledger = RunLedger(new_temp_dir())
    run = execute_run(
        RunRequest(project_root=root, manifest=manifest, cases=CASES), ledger
    )
    info = run["artifacts"]
    assert info["mode"] == "reference"
    assert Path(info["dir"]) == root / "out" / "junit"
    assert info["entries"][0]["name"] == "junit.xml"
    with pytest.raises(LedgerError):
        ledger.read_artifact("junit-engine", run["id"], "results/junit.xml")


def test_missing_results_after_run_is_empty_not_error() -> None:
    root, _ = make_project()
    script = root / "noop.py"
    script.write_text("pass", encoding="utf-8")
    manifest = make_manifest(root, script)
    ledger = RunLedger(new_temp_dir())
    run = execute_run(
        RunRequest(project_root=root, manifest=manifest, cases=CASES), ledger
    )
    assert run["state"] == "succeeded"
    assert run["counts"]["total"] == 0
    assert run["unmatched"] == []


def test_clean_refuses_project_root() -> None:
    root, _script = make_project()
    with pytest.raises(CommandError):
        clean_results_dir(root, root)


def test_results_parse_error_is_reported() -> None:
    root, script = make_project()
    manifest = make_manifest(root, script)
    ledger = RunLedger(new_temp_dir())
    script.write_text(
        "import pathlib, sys\n"
        "out = pathlib.Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)\n"
        "(out / 'junit.xml').write_text('<testsuite><testcase>', encoding='utf-8')\n",
        encoding="utf-8",
    )
    with pytest.raises(ResultsError):
        execute_run(
            RunRequest(project_root=root, manifest=manifest, cases=CASES), ledger
        )
