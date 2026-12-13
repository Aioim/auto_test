"""Case semantic provider: AST facts, bindings and junit keys."""

from __future__ import annotations

from pathlib import Path

import pytest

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
    # The join to data groups needs the marker's own (file, group) arguments.
    assert by_name["test_param"]["file"] == "demo.yaml"
    assert by_name["test_param"]["group"] == "g"
    assert by_name["test_one"]["group"] == "class_g"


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


# ============================================================================
# all 模式的逐文件隔离：一个坏文件不能把整个 cases 索引打空
# ============================================================================
class _FakeItem:
    """够用的 pytest Item 替身（_row_of 需要 location/name/parent/markers）"""

    def __init__(self, nodeid: str, path: Path, line: int = 0) -> None:
        self.nodeid = nodeid
        self.path = str(path)
        self.location = (str(path), line)
        self.name = nodeid.rsplit("::", 1)[-1]
        self.originalname = self.name
        self.parent = None
        self.obj = None
        self.fixturenames: list[str] = []
        self.callspec = None

    def get_closest_marker(self, name: str):
        return None

    def iter_markers(self, name: str | None = None):
        return iter(())


def _setup_engine(tmp_path: Path) -> Path:
    engine = tmp_path / "engine"
    (engine / "tests").mkdir(parents=True)
    (engine / "tests/test_good.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    (engine / "tests/test_bad.py").write_text("def broken(\n", encoding="utf-8")
    return engine


def test_all_mode_falls_back_to_per_file_when_one_file_is_broken(tmp_path: Path, monkeypatch) -> None:
    engine = _setup_engine(tmp_path)

    def fake_collect(engine_root: Path, paths):
        paths = tuple(paths)
        # 批量收集传的是根目录（"tests"），逐文件收集传的是具体 .py
        if len(paths) == 1 and not paths[0].endswith(".py"):
            raise semantic_cases.CollectionError("E_PARSE", "collect", "批量收集失败", "trace")
        rel = paths[0]
        if rel.endswith("test_bad.py"):
            raise semantic_cases.CollectionError("E_PARSE", "collect", "语法错误", "trace")
        return [_FakeItem(f"{rel}::test_ok", engine_root / rel)], "9.0.2"

    monkeypatch.setattr(semantic_cases, "collect_items", fake_collect)

    units, meta, warnings = semantic_cases.compute(engine, cache_root=tmp_path, mode="all", options={"paths": ["tests"]})

    by_uri = {unit.uri: unit for unit in units}
    assert set(by_uri) == {"tests/test_good.py", "tests/test_bad.py"}
    assert meta["pytest"] == "9.0.2"
    # 好文件仍然有行，坏文件只挂自己的 collection-error
    assert by_uri["tests/test_good.py"].payload["rows"]
    assert by_uri["tests/test_bad.py"].payload["rows"] == []
    assert any(w["code"] == "collection-error" for w in by_uri["tests/test_bad.py"].warnings)
    assert any("批量收集失败" in w["message"] for w in warnings)


def test_all_mode_raises_only_when_every_file_fails(tmp_path: Path, monkeypatch) -> None:
    engine = _setup_engine(tmp_path)

    def fake_collect(engine_root: Path, paths):
        raise semantic_cases.CollectionError("E_PARSE", "collect", "全部失败", "trace")

    monkeypatch.setattr(semantic_cases, "collect_items", fake_collect)

    with pytest.raises(semantic_cases.CollectionError) as excinfo:
        semantic_cases.compute(engine, cache_root=tmp_path, mode="all", options={"paths": ["tests"]})

    assert excinfo.value.code == "E_PARSE"
