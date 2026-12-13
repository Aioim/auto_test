"""``results.index.build_index``: ledger → run-center document mapping.

This is the single producer behind ``workspace.runs`` / ``run.history``, so the
mapping (counts merge, passRate, suites, artifact entries, empty-history note,
``since`` short-circuit) is pinned here directly, without a running executor.
"""

from __future__ import annotations

from typing import Any

from autotest_core.ledger.store import RunLedger
from autotest_core.results.index import build_index

from tests.helpers import new_temp_dir

ENGINE = "engine-a"

BASE_COUNTS = {
    "total": 0,
    "passed": 0,
    "failed": 0,
    "skipped": 0,
    "broken": 0,
    "error": 0,
    "unknown": 0,
    "unmatched": 0,
}


def make_ledger() -> RunLedger:
    return RunLedger(new_temp_dir())


def make_run(
    run_id: str = "run-1",
    *,
    started_at: str = "2026-01-01T00:00:00.000Z",
    counts: dict[str, int] | None = None,
    cases: list[dict[str, Any]] | None = None,
    state: str = "succeeded",
    **extra: Any,
) -> dict[str, Any]:
    return {
        "id": run_id,
        "source": "live",
        "engine": {"id": ENGINE, "version": "1.0.0"},
        "label": "全量",
        "startedAt": started_at,
        "finishedAt": started_at,
        "durationMs": 1234,
        "state": state,
        "command": ["pytest", "-q"],
        "counts": {**BASE_COUNTS, **(counts or {})},
        "cases": cases or [],
        "unmatched": [],
        **extra,
    }


def test_empty_ledger_has_note_and_version() -> None:
    document = build_index(make_ledger(), ENGINE)

    assert document["version"] == "runs-0-empty"
    assert document["full"] is True
    assert document["warnings"] == []
    index = document["index"]
    assert index["runs"] == []
    assert index["notes"] == ["还没有运行记录；运行一次后这里会持续累积。"]
    assert index["source"]["kind"] == "ledger"
    assert index["source"]["runs"] == 0
    assert index["source"]["maxRuns"] == 50
    assert index["source"]["gapSeconds"] == 600
    assert index["repo"] == {"branch": None, "commit": None, "generatedAt": None}
    assert document["generatedAt"].endswith("Z")


def test_counts_are_merged_and_pass_rate_computed() -> None:
    ledger = make_ledger()
    ledger.append(
        make_run(
            counts={
                "total": 4,
                "passed": 2,
                "failed": 1,
                "error": 1,
                "skipped": 1,
                "broken": 1,
                "unknown": 2,
                "unmatched": 3,
            }
        )
    )

    entry = build_index(ledger, ENGINE)["index"]["runs"][0]
    assert entry["counts"] == {
        "total": 4,
        "passed": 2,
        "failed": 2,  # failed + error
        "skipped": 2,  # skipped + broken
        "unknown": 5,  # unknown + unmatched
    }
    assert entry["passRate"] == 50
    assert entry["status"] == "passed"
    assert entry["label"] == "全量"
    assert entry["command"] == "pytest -q"
    assert entry["index"] == 1
    assert entry["mode"] is None
    assert entry["git"] is None


def test_pass_rate_is_zero_without_total() -> None:
    ledger = make_ledger()
    ledger.append(make_run(counts={}))
    entry = build_index(ledger, ENGINE)["index"]["runs"][0]
    assert entry["passRate"] == 0
    assert entry["counts"]["total"] == 0


def test_suites_aggregate_by_file() -> None:
    ledger = make_ledger()
    ledger.append(
        make_run(
            started_at="2026-01-01T00:00:00.000Z",
            cases=[
                {"key": "tests/b.py::test_one", "status": "passed", "durationMs": 10},
                {"key": "tests/a.py::test_two", "status": "failed", "durationMs": 20},
                {"key": "tests/a.py::test_three", "status": "skipped", "durationMs": 5},
                {"key": "tests/a.py::test_four", "status": "broken", "durationMs": 1},
                {"key": "tests/a.py::test_five", "status": "error", "durationMs": 2},
                {"key": "loose", "status": "passed", "durationMs": 3},
            ],
        )
    )

    entry = build_index(ledger, ENGINE)["index"]["runs"][0]
    assert entry["suites"] == [
        {
            "name": "tests/a.py",
            "total": 4,
            "passed": 0,
            "failed": 3,
            "skipped": 1,
            "durationMs": 28,
            "startedAt": "2026-01-01T00:00:00.000Z",
        },
        {
            "name": "tests/b.py",
            "total": 1,
            "passed": 1,
            "failed": 0,
            "skipped": 0,
            "durationMs": 10,
            "startedAt": "2026-01-01T00:00:00.000Z",
        },
        {
            "name": "未分组",
            "total": 1,
            "passed": 1,
            "failed": 0,
            "skipped": 0,
            "durationMs": 3,
            "startedAt": "2026-01-01T00:00:00.000Z",
        },
    ]


def test_artifact_entries_dedupe_and_merge_attachments() -> None:
    ledger = make_ledger()
    ledger.append(
        make_run(
            artifacts={
                "mode": "copy",
                "dir": "results",
                "files": 2,
                "bytes": 42,
                "entries": [
                    {"name": "junit.xml", "size": 10},
                    {"name": "junit.xml", "size": 99},
                    {"name": "screen.png", "size": 20},
                ],
            },
            attachments=[
                {"name": "note.txt", "path": "attachments/note.txt", "size": 5},
                {"name": "junit.xml", "path": "junit.xml", "size": 10},
            ],
        )
    )

    entry = build_index(ledger, ENGINE)["index"]["runs"][0]
    assert entry["artifactEntries"] == [
        {"name": "junit.xml", "size": 10},
        {"name": "screen.png", "size": 20},
        {"name": "attachments/note.txt", "size": 5},
    ]
    assert entry["artifacts"] == {"text": 0, "image": 0, "other": 2, "bytes": 42}
    assert entry["source"] == {
        "kind": "ledger",
        "dir": "results",
        "resultFiles": 2,
    }


def test_step_and_attachment_mapping() -> None:
    ledger = make_ledger()
    ledger.append(
        make_run(
            cases=[
                {
                    "key": "pkg/user_test.go::TestCreate",
                    "status": "passed",
                    "durationMs": 7,
                    "steps": [
                        {
                            "name": "call",
                            "status": "passed",
                            "startedAt": "2026-01-01T00:00:00Z",
                            "parameters": [
                                {"name": "url", "value": "/users"},
                                {"name": "", "value": "dropped"},
                                {"name": "flag", "value": None},
                            ],
                            "attachments": [
                                {
                                    "name": "body.json",
                                    "path": "attachments/body.json",
                                    "type": "application/json",
                                    "size": 3,
                                }
                            ],
                            "steps": [{"name": "inner"}],
                        }
                    ],
                }
            ]
        )
    )

    case = build_index(ledger, ENGINE)["index"]["runs"][0]["cases"][0]
    assert case["file"] == "pkg/user_test.go"
    assert case["status"] == "passed"
    step = case["steps"][0]
    assert step["parameters"] == [
        {"name": "url", "value": "/users"},
        {"name": "flag", "value": ""},
    ]
    attachment = step["attachments"][0]
    assert attachment["kind"] == "json"
    assert attachment["type"] == "application/json"
    assert attachment["source"] == "attachments/body.json"
    assert step["steps"][0]["status"] == "unknown"


def test_status_maps_from_ledger_state() -> None:
    ledger = make_ledger()
    expected = {
        "succeeded": "passed",
        "failed": "failed",
        "crashed": "failed",
        "canceled": "canceled",
        "running": "running",
    }
    for position, state in enumerate(expected):
        ledger.append(
            make_run(
                run_id=f"run-{state}",
                started_at=f"2026-01-0{position + 1}T00:00:00.000Z",
                state=state,
            )
        )
    entries = build_index(ledger, ENGINE)["index"]["runs"]
    assert {entry["status"] for entry in entries} == set(expected.values())


def test_version_and_limit_track_the_ledger_read() -> None:
    ledger = make_ledger()
    ledger.append(make_run("run-old", started_at="2026-01-01T00:00:00.000Z"))
    ledger.append(make_run("run-new", started_at="2026-01-02T00:00:00.000Z"))

    document = build_index(ledger, ENGINE)
    assert document["version"] == "runs-2-run-new"
    assert [entry["id"] for entry in document["index"]["runs"]] == [
        "run-new",
        "run-old",
    ]
    # ``index`` is the chronological number: oldest = 1, so the page's
    # “第 N 次运行” reads the same way a user counts runs.
    assert [entry["index"] for entry in document["index"]["runs"]] == [2, 1]

    limited = build_index(ledger, ENGINE, limit=1)
    assert limited["version"] == "runs-1-run-new"
    assert limited["index"]["source"]["maxRuns"] == 1
    assert len(limited["index"]["runs"]) == 1


def test_since_hit_returns_unchanged() -> None:
    ledger = make_ledger()
    ledger.append(make_run())
    first = build_index(ledger, ENGINE)

    second = build_index(ledger, ENGINE, since=first["version"])
    assert second["version"] == first["version"]
    assert second["unchanged"] is True
    assert second["full"] is False
    assert second["warnings"] == []
    assert second["index"]["runs"] == []
    assert second["index"]["notes"] == []
    assert second["index"]["source"] == {
        "kind": "ledger",
        "dir": "",
        "runs": 1,
    }

    stale = build_index(ledger, ENGINE, since="runs-0-empty")
    assert "unchanged" not in stale
    assert stale["full"] is True
    assert len(stale["index"]["runs"]) == 1


def test_engine_scoped_read_ignores_other_engines() -> None:
    ledger = make_ledger()
    ledger.append(make_run("run-a"))
    ledger.append(
        {
            **make_run("run-b"),
            "engine": {"id": "engine-b", "version": "2.0.0"},
        }
    )

    scoped = build_index(ledger, ENGINE)
    assert [entry["id"] for entry in scoped["index"]["runs"]] == ["run-a"]

    every = build_index(ledger, None)
    assert {entry["id"] for entry in every["index"]["runs"]} == {"run-a", "run-b"}
