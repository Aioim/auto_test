"""JUnit XML parsing to the normalized v2 result entry."""

from __future__ import annotations

import pytest
from autotest_core.results.parsers.junit import (
    ResultsError,
    count_statuses,
    parse_junit,
)

from tests.helpers import new_temp_dir

XML = """<?xml version="1.0" encoding="UTF-8"?>
<testsuites>
  <testsuite name="pkg/user" tests="4" failures="1" errors="1" skipped="1">
    <testcase classname="pkg/user" name="TestCreateUser" time="1.25" file="./pkg/user_test.go">
      <system-out>created user 42</system-out>
    </testcase>
    <testcase classname="pkg/user" name="TestListUsers" time="0.5">
      <failure message="boom">stack trace</failure>
    </testcase>
    <testcase classname="pkg/user" name="TestBroken" time="0.1">
      <error message="panic">goroutine</error>
    </testcase>
    <testcase classname="pkg/user" name="TestSkipped">
      <skipped message="not today"/>
    </testcase>
  </testsuite>
</testsuites>
"""


def write_report(name: str = "junit.xml", text: str = XML) -> tuple:
    root = new_temp_dir()
    results = root / "results"
    results.mkdir()
    path = results / name
    path.write_text(text, encoding="utf-8")
    return root, results, path


def test_parse_file() -> None:
    _, _, path = write_report()
    entries = parse_junit(path)
    assert len(entries) == 4
    first = entries[0]
    assert first["resultKeys"] == ["junit:pkg/user#TestCreateUser"]
    assert first["title"] == "TestCreateUser"
    assert first["classname"] == "pkg/user"
    assert first["file"] == "pkg/user_test.go"
    assert first["status"] == "passed"
    assert first["durationMs"] == 1250
    assert first["stdout"] == "created user 42"
    assert entries[1]["status"] == "failed"
    assert entries[1]["message"] == "boom"
    assert entries[1]["details"] == "stack trace"
    assert entries[2]["status"] == "error"
    assert entries[3]["status"] == "skipped"
    assert entries[3]["message"] == "not today"


def test_parse_directory_and_counts() -> None:
    root, results, _ = write_report()
    nested = results / "nested"
    nested.mkdir()
    (nested / "second.xml").write_text(
        '<testsuite><testcase classname="pkg/order" name="TestOrder"/>'
        "</testsuite>",
        encoding="utf-8",
    )
    entries = parse_junit(root / "results")
    assert len(entries) == 5
    counts = count_statuses(entries)
    assert counts["total"] == 5
    assert counts["passed"] == 2
    assert counts["failed"] == 1
    assert counts["error"] == 1
    assert counts["skipped"] == 1
    assert counts["unmatched"] == 0


def test_missing_classname_still_has_key() -> None:
    _, _, path = write_report(
        text='<testsuite><testcase name="Standalone"/></testsuite>'
    )
    entry = parse_junit(path)[0]
    assert entry["resultKeys"] == ["junit:#Standalone"]


def test_malformed_xml_raises() -> None:
    _, _, path = write_report(text="<testsuite><testcase></testsuite>")
    with pytest.raises(ResultsError):
        parse_junit(path)


def test_missing_path_raises() -> None:
    with pytest.raises(ResultsError):
        parse_junit(new_temp_dir() / "missing")
