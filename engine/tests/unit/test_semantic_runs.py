"""Run-center semantic provider: grouping, aggregation and broken results."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.semantic import runs as semantic_runs


def _result(name: str, start: int, stop: int, status: str = "passed") -> dict:
    return {
        "name": name,
        "fullName": f"tests.unit.test_demo#{name}",
        "status": status,
        "start": start,
        "stop": stop,
        "titlePath": ["tests", "unit", "test_demo.py"],
        "labels": [{"name": "suite", "value": "test_demo"}],
        "parameters": [],
        "attachments": [],
        "statusDetails": {},
    }


def test_group_runs_splits_on_time_gap() -> None:
    results = [
        _result("a", 1_000, 1_100),
        _result("b", 2_000, 2_200),
        _result("c", 3_000_000, 3_000_100),
    ]

    groups = semantic_runs.group_runs(results, gap_seconds=600)

    assert [[case["name"] for case in group] for group in groups] == [["a", "b"], ["c"]]


def test_build_index_aggregates_runs_and_notes(tmp_path: Path) -> None:
    results_dir = tmp_path / "output/allure-results"
    results_dir.mkdir(parents=True)
    (results_dir / "run-1-result.json").write_text(
        json.dumps(_result("test_ok", 1_000, 1_100)),
        encoding="utf-8",
    )
    (results_dir / "run-2-result.json").write_text(
        json.dumps(_result("test_fail", 2_000, 2_400, status="failed")),
        encoding="utf-8",
    )
    (results_dir / "broken-result.json").write_text("{not json", encoding="utf-8")
    (results_dir / "environment.properties").write_text("env=beta\n", encoding="utf-8")

    index = semantic_runs.build_index(results_dir, repo_root=tmp_path, gap_seconds=600, max_runs=20)

    assert index["source"]["resultFiles"] == 3
    assert index["source"]["results"] == 2
    assert index["source"]["runs"] == 1
    assert index["source"]["dir"] == "output/allure-results"
    assert len(index["runs"]) == 1
    run = index["runs"][0]
    assert run["status"] == "failed"
    assert run["env"] == "beta"
    assert run["totals"] == {"total": 2, "passed": 1, "failed": 1, "skipped": 0, "unknown": 0}
    assert run["suites"][0]["name"] == "test_demo"
    assert any("无法解析" in note for note in index["notes"])


def test_build_index_without_results(tmp_path: Path) -> None:
    index = semantic_runs.build_index(tmp_path / "missing", repo_root=tmp_path)
    assert index["runs"] == []
    assert index["source"]["resultFiles"] == 0
    assert any("没有找到 Allure 结果" in note for note in index["notes"])


def test_compute_unit_shape(tmp_path: Path) -> None:
    engine = tmp_path / "engine"
    engine.mkdir()
    unit = semantic_runs.compute(engine, tmp_path, max_runs=5)
    assert unit.kind == "runs"
    assert unit.uri == "$runs"
    assert unit.payload["runs"] == []
    assert unit.inputs == ("output/allure-results",)
