"""Case semantic provider: AST facts, bindings and junit keys."""

from __future__ import annotations

from pathlib import Path

from scripts.semantic import cases as semantic_cases
from scripts.semantic import junit as semantic_junit

SAMPLE = """\
import pytest


@pytest.mark.yaml_data(file="demo.yaml", group="g")
@pytest.mark.parametrize("value", [1, 2])
def test_param(
    value,
):
    assert value


def test_plain():
    assert True


@pytest.mark.yaml_data(file="demo.yaml", group="class_g")
class TestGroup:
    def test_one(self):
        pass

    def test_two(self, request):
        pass
"""


def test_source_head_finds_def_after_decorators() -> None:
    lines = SAMPLE.splitlines()
    # 位置 3 是 @pytest.mark.yaml_data，pytest 的 location 指向第一个装饰器。
    start_line = 3
    line, decorators, block = semantic_cases._source_head(lines, start_line)

    assert line == 6
    assert decorators == [
        '@pytest.mark.yaml_data(file="demo.yaml", group="g")',
        '@pytest.mark.parametrize("value", [1, 2])',
    ]
    assert block[0] == "def test_param("
    assert block[-1] == "):"


def test_source_head_returns_fallback_for_missing_def() -> None:
    line, decorators, block = semantic_cases._source_head(["x = 1"], 0)
    assert line == 1
    assert decorators == []
    assert block == []


def test_definition_ranges_include_decorators_and_class_methods() -> None:
    ranges = semantic_cases.definition_ranges("tests/unit/test_sample.py", SAMPLE)

    assert ranges["tests/unit/test_sample.py::::test_param"][0] == 4
    assert ranges["tests/unit/test_sample.py::::test_plain"][0] == 12
    assert ranges["tests/unit/test_sample.py::TestGroup::test_one"][0] == 18
    assert all(end >= start for start, end in ranges.values())


def test_definition_ranges_tolerates_syntax_error() -> None:
    assert semantic_cases.definition_ranges("x.py", "def broken(") == {}


def test_bindings_of_file_seeds_function_and_class() -> None:
    seeds = semantic_cases.bindings_of_file(Path("engine"), "tests/unit/test_sample.py", SAMPLE)

    by_name = {seed["testName"]: seed for seed in seeds}
    assert by_name["test_param"]["signature"] == ["value"]
    assert by_name["test_param"]["markerLine"] == 4
    assert by_name["test_one"]["className"] == "TestGroup"
    assert by_name["test_one"]["signature"] == []
    assert by_name["test_two"]["signature"] == []
    assert by_name["test_one"]["testFile"] == "tests/unit/test_sample.py"


def test_junit_keys_include_class_variants() -> None:
    plain = semantic_cases._junit_keys(
        {"file": "tests/unit/test_a.py", "func": "test_plain", "param": None, "className": None}
    )
    assert plain == ["tests.unit.test_a::test_plain"]

    method = semantic_cases._junit_keys(
        {
            "file": "tests/unit/test_a.py",
            "func": "test_one",
            "param": "id-1",
            "className": "TestGroup",
        }
    )
    assert method == [
        "tests.unit.test_a.TestGroup::test_one[id-1]",
        "tests.unit.test_a::TestGroup.test_one[id-1]",
        "tests.unit.test_a::test_one[id-1]",
    ]


def test_parse_junit_maps_states_and_messages(tmp_path: Path) -> None:
    path = tmp_path / "junit.xml"
    path.write_text(
        """<?xml version="1.0"?>
<testsuites>
  <testsuite>
    <testcase classname="tests.unit.test_a" name="test_ok" time="0.25" />
    <testcase classname="tests.unit.test_a" name="test_skip" time="0">
      <skipped message="not ready" />
    </testcase>
    <testcase classname="tests.unit.test_a.TestGroup" name="test_fail" time="1.5">
      <failure message="boom" />
    </testcase>
    <testcase classname="tests.unit.test_a" name="test_err" time="0">
      <error message="kaboom" />
    </testcase>
  </testsuite>
</testsuites>
""",
        encoding="utf-8",
    )

    results, warnings = semantic_junit.parse(path)

    assert warnings == []
    assert results["tests.unit.test_a::test_ok"] == {
        "state": "passed",
        "durationMs": 250,
        "message": None,
    }
    assert results["tests.unit.test_a::test_skip"]["state"] == "skipped"
    assert results["tests.unit.test_a::test_skip"]["message"] == "not ready"
    assert results["tests.unit.test_a.TestGroup::test_fail"]["state"] == "failed"
    assert results["tests.unit.test_a::test_err"]["state"] == "error"


def test_parse_junit_broken_file_is_a_warning(tmp_path: Path) -> None:
    path = tmp_path / "junit.xml"
    path.write_text("<not-xml", encoding="utf-8")
    results, warnings = semantic_junit.parse(path)
    assert results == {}
    assert warnings[0]["code"] == "junit-parse"
