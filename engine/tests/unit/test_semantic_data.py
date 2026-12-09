"""Data semantic provider: YAML parsing, warnings and the shared meta file."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.semantic import data as semantic_data


def _engine(tmp_path: Path) -> Path:
    engine = tmp_path / "engine"
    (engine / "test_data/test_cases").mkdir(parents=True)
    (engine / "tests").mkdir()
    return engine


def test_rows_of_supports_list_and_mapping() -> None:
    form, rows, dropped = semantic_data._rows_of("g", [{"a": 1}, "bad", {"a": 2}])
    assert form == "list"
    assert rows == [{"a": 1}, {"a": 2}]
    assert dropped == 1

    form, rows, dropped = semantic_data._rows_of("g", {"a": 1})
    assert form == "mapping"
    assert rows == [{"a": 1}]
    assert dropped == 0

    with pytest.raises(semantic_data.TestDataError):
        semantic_data._rows_of("g", "not-a-group")


def test_compute_all_builds_units_and_warnings(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    data_root = engine / "test_data/test_cases"
    (data_root / "demo.yaml").write_text(
        "\ufeffcreate_user:\n  - name: alice\n    value: 1\nget_user:\n  name: bob\n",
        encoding="utf-8",
    )
    (data_root / "broken.yaml").write_text("group: [unclosed\n", encoding="utf-8")
    (data_root / "empty.yaml").write_text("", encoding="utf-8")
    (data_root / "demo - Copy.yaml").write_text("copy:\n  - a: 1\n", encoding="utf-8")
    (data_root / "group-meta.yaml").write_text('"demo.yaml#create_user":\n  desc: x\n', encoding="utf-8")

    units, _, warnings = semantic_data.compute(engine, mode="all")

    assert [unit.uri for unit in units] == ["test_data/test_cases/demo.yaml"]
    payload = units[0].payload
    assert [group["group"] for group in payload["groups"]] == ["create_user", "get_user"]
    create = payload["groups"][0]
    assert create["form"] == "list"
    assert create["fields"] == ["name", "value"]
    assert create["position"] == 1
    get_user = payload["groups"][1]
    assert get_user["form"] == "mapping"
    assert get_user["desc"] == ""

    codes = {w["code"] for w in warnings}
    assert {"yaml-syntax", "empty-group", "skipped-copy"} <= codes
    assert not any("group-meta" in w["message"] for w in warnings)


def test_yaml_dates_are_normalized_before_json(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    (engine / "test_data/test_cases/dated.yaml").write_text(
        "dated:\n  - when: 2024-01-02\n    at: 2024-01-02T03:04:05\n",
        encoding="utf-8",
    )

    units, _, warnings = semantic_data.compute(engine, mode="all")

    assert warnings == []
    row = units[0].payload["groups"][0]["rows"][0]
    assert row["when"] == "2024-01-02"
    assert row["at"].startswith("2024-01-02T03:04:05")
    # The worker writes ``unit.as_dict()`` as JSON; dates used to raise here
    # and take the whole workspace bootstrap down with them.
    json.dumps(units[0].as_dict(), ensure_ascii=False)


def test_invalid_list_rows_are_reported_not_silently_dropped(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    (engine / "test_data/test_cases/mixed.yaml").write_text(
        "mixed:\n  - name: ok\n  - just-a-string\n",
        encoding="utf-8",
    )

    units, _, warnings = semantic_data.compute(engine, mode="all")

    assert units[0].payload["groups"][0]["rows"] == [{"name": "ok"}]
    assert any(item["code"] == "data-row-invalid" for item in warnings)


def test_compute_files_only_reads_requested(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    data_root = engine / "test_data/test_cases"
    (data_root / "a.yaml").write_text("a:\n  - x: 1\n", encoding="utf-8")
    (data_root / "b.yaml").write_text("b:\n  - y: 2\n", encoding="utf-8")

    units, _, _ = semantic_data.compute(
        engine,
        mode="files",
        files=["test_data/test_cases/b.yaml"],
    )

    assert [unit.uri for unit in units] == ["test_data/test_cases/b.yaml"]
    assert units[0].payload["groups"][0]["group"] == "b"
    assert units[0].inputs == ("test_data/test_cases/b.yaml",)


def test_compute_meta_reads_desc_and_sources(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    (engine / "test_data/group-meta.yaml").write_text(
        "demo.yaml#g:\n  desc: 说明\n  sources: [beta, alpha]\n",
        encoding="utf-8",
    )

    unit, warnings = semantic_data.compute_meta(engine)

    assert warnings == []
    assert unit.kind == "dataMeta"
    assert unit.payload["meta"]["demo.yaml#g"]["desc"] == "说明"
    assert unit.payload["meta"]["demo.yaml#g"]["sources"] == ["beta", "alpha"]


def test_compute_meta_missing_is_not_an_error(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    unit, warnings = semantic_data.compute_meta(engine)
    assert warnings == []
    assert unit.payload["meta"] == {}


def test_classify_maps_errors() -> None:
    assert semantic_data.classify(OSError("x")) == ("E_IO", "collect")
    assert semantic_data.classify(semantic_data.TestDataError("E_PARSE", "x")) == (
        "E_PARSE",
        "parse",
    )
