"""Data semantic provider: YAML parsing, warnings and the shared meta file."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.semantic import cache as semantic_cache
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


def test_full_build_reuses_cached_units(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _engine(tmp_path)
    data_root = engine / "test_data/test_cases"
    (data_root / "a.yaml").write_text("a:\n  - x: 1\n", encoding="utf-8")
    (data_root / "b.yaml").write_text("b:\n  - y: 2\n", encoding="utf-8")
    calls: list[str] = []
    original = semantic_data._unit_for_file

    def spy(engine_root: Path, root: Path, path: Path, **kwargs):
        calls.append(path.name)
        return original(engine_root, root, path, **kwargs)

    monkeypatch.setattr(semantic_data, "_unit_for_file", spy)

    first, _, _ = semantic_data.compute(engine, mode="all")
    assert sorted(calls) == ["a.yaml", "b.yaml"]

    second, _, _ = semantic_data.compute(engine, mode="all")

    assert sorted(calls) == ["a.yaml", "b.yaml"], "a cache hit must not parse the YAML again"
    assert [unit.as_dict() for unit in second] == [unit.as_dict() for unit in first]

    # Editing one file re-parses only that file.
    (data_root / "b.yaml").write_text("b:\n  - y: 3\n", encoding="utf-8")
    semantic_data.compute(engine, mode="all")
    assert calls[-1] == "b.yaml"
    assert sorted(calls) == ["a.yaml", "b.yaml", "b.yaml"]

    # An explicit refresh ("重新扫描") bypasses the cache entirely.
    calls.clear()
    semantic_data.compute(engine, mode="all", force=True)
    assert sorted(calls) == ["a.yaml", "b.yaml"]


def test_touched_file_is_revalidated_by_hash_not_reparsed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A stat change (formatter, git checkout) must not re-parse unchanged bytes."""
    engine = _engine(tmp_path)
    path = engine / "test_data/test_cases/a.yaml"
    path.write_text("a:\n  - x: 1\n", encoding="utf-8")
    first, _, _ = semantic_data.compute(engine, mode="all")

    info = path.stat()
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000))

    calls: list[str] = []
    original = semantic_data._unit_for_file

    def spy(engine_root: Path, root: Path, candidate: Path, **kwargs):
        calls.append(candidate.name)
        return original(engine_root, root, candidate, **kwargs)

    monkeypatch.setattr(semantic_data, "_unit_for_file", spy)
    second, _, _ = semantic_data.compute(engine, mode="all")

    assert calls == [], "same content must be reused even when mtime moved"
    assert [unit.as_dict() for unit in second] == [unit.as_dict() for unit in first]


def test_corrupt_data_cache_is_a_miss(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _engine(tmp_path)
    (engine / "test_data/test_cases/a.yaml").write_text("a:\n  - x: 1\n", encoding="utf-8")
    semantic_data.compute(engine, mode="all")
    semantic_cache.cache_file(engine, "data").write_text("{not json", encoding="utf-8")

    calls: list[str] = []
    original = semantic_data._unit_for_file

    def spy(engine_root: Path, root: Path, path: Path, **kwargs):
        calls.append(path.name)
        return original(engine_root, root, path, **kwargs)

    monkeypatch.setattr(semantic_data, "_unit_for_file", spy)
    units, _, _ = semantic_data.compute(engine, mode="all")

    assert calls == ["a.yaml"]
    assert units[0].payload["groups"][0]["group"] == "a"


def test_meta_unit_is_reused_until_the_file_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _engine(tmp_path)
    path = engine / "test_data/group-meta.yaml"
    path.write_text("demo.yaml#g:\n  desc: 说明\n", encoding="utf-8")

    first, _ = semantic_data.compute_meta(engine)
    assert semantic_cache.cache_file(engine, "dataMeta").is_file()

    calls: list[int] = []
    original = semantic_data._load

    def spy(text: str):
        calls.append(1)
        return original(text)

    monkeypatch.setattr(semantic_data, "_load", spy)
    second, _ = semantic_data.compute_meta(engine)

    assert calls == [], "an unchanged group-meta must not be re-parsed"
    assert second.version == first.version

    path.write_text("demo.yaml#g:\n  desc: 已改\n", encoding="utf-8")
    third, _ = semantic_data.compute_meta(engine)

    assert len(calls) == 1
    assert third.version != first.version
    assert third.payload["meta"]["demo.yaml#g"]["desc"] == "已改"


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


def test_meta_change_with_the_same_stat_is_reparsed(tmp_path: Path) -> None:
    """Windows can reuse an mtime inside one tick: stat alone must not win."""
    engine = _engine(tmp_path)
    path = engine / "test_data/group-meta.yaml"
    path.write_text("demo.yaml#g:\n  desc: 说明\n", encoding="utf-8")
    first, _ = semantic_data.compute_meta(engine)
    info = path.stat()

    # Same byte length and the old mtime restored: exactly what a second write
    # inside the same timestamp tick looks like to ``os.stat``.
    path.write_text("demo.yaml#g:\n  desc: 已改\n", encoding="utf-8")
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))

    third, _ = semantic_data.compute_meta(engine)

    assert third.version != first.version
    assert third.payload["meta"]["demo.yaml#g"]["desc"] == "已改"


def test_data_change_with_the_same_stat_is_reparsed(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    path = engine / "test_data/test_cases/a.yaml"
    path.write_text("a:\n  - x: 1\n", encoding="utf-8")
    first, _, _ = semantic_data.compute(engine, mode="all")
    info = path.stat()

    path.write_text("a:\n  - x: 2\n", encoding="utf-8")
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))

    second, _, _ = semantic_data.compute(engine, mode="all")

    assert second[0].version != first[0].version
    assert second[0].payload["groups"][0]["rows"] == [{"x": 2}]


def test_data_falls_back_to_the_subset_without_pyyaml(tmp_path: Path) -> None:
    """``python -S`` hides site-packages, i.e. a pytest-only project venv."""
    project = tmp_path / "proj"
    (project / "test_data/test_cases").mkdir(parents=True)
    (project / "test_data/test_cases/a.yaml").write_text(
        "g:\n  - id: 1\n    name: \"x\"\n", encoding="utf-8"
    )
    engine_root = Path(__file__).resolve().parents[2]
    script = tmp_path / "probe.py"
    script.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(engine_root)!r})\n"
        "from pathlib import Path\n"
        "from scripts.semantic import data\n"
        f"units, _, warns = data.compute(Path({str(project)!r}), mode='all')\n"
        "print(data.YAML_BACKEND, len(units), len(warns), units[0].payload['groups'][0]['rows'])\n",
        encoding="utf-8",
    )

    completed = subprocess.run(
        [sys.executable, "-S", str(script)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.startswith("subset 1 0 "), completed.stdout
    assert "{'id': 1, 'name': 'x'}" in completed.stdout
