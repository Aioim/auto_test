"""Run ledger: append, read, order and retention."""

from __future__ import annotations

import json

import pytest
from autotest_core.ledger.store import LedgerError, RunLedger, new_run_id

from tests.helpers import new_temp_dir


def make_run(run_id: str = "run-20261211-193000-a1b2", **overrides) -> dict:
    run = {
        "id": run_id,
        "source": "live",
        "engine": {"id": "go-junit", "version": "1.0.0"},
        "label": "all",
        "command": ["gotestsum", "--", "./..."],
        "cwd": ".",
        "startedAt": "2026-12-11T19:30:00Z",
        "finishedAt": "2026-12-11T19:31:12Z",
        "durationMs": 72000,
        "state": "succeeded",
        "exitCode": 0,
        "counts": {
            "total": 2,
            "passed": 1,
            "failed": 1,
            "skipped": 0,
            "broken": 0,
            "error": 0,
            "unknown": 0,
            "unmatched": 0,
        },
        "cases": [
            {"key": "pkg/user.TestCreateUser", "title": "TestCreateUser", "status": "passed"},
            {"key": "pkg/user.TestListUsers", "title": "TestListUsers", "status": "failed"},
        ],
        "unmatched": [],
    }
    run.update(overrides)
    return run


def ledger() -> RunLedger:
    return RunLedger(new_temp_dir())


def test_new_run_id_shape() -> None:
    run_id = new_run_id()
    assert run_id.startswith("run-")
    assert len(run_id) > len("run-20261211-193000-")


def test_append_get_list_latest() -> None:
    store = ledger()
    first = store.append(make_run())
    assert first["engine"]["id"] == "go-junit"
    second = store.append(
        make_run(
            "run-20261211-200000-b2c3",
            startedAt="2026-12-11T20:00:00Z",
            label="selected",
        )
    )
    assert store.get("go-junit", first["id"])["id"] == first["id"]
    runs = store.list("go-junit")
    assert [run["id"] for run in runs] == [second["id"], first["id"]]
    assert store.latest("go-junit")["id"] == second["id"]
    assert store.history()[0]["id"] == second["id"]
    assert store.latest("missing-engine") is None


def test_append_replaces_same_id() -> None:
    store = ledger()
    store.append(make_run())
    store.append(make_run(state="failed", exitCode=1))
    runs = store.list("go-junit")
    assert len(runs) == 1
    assert runs[0]["state"] == "failed"


def test_retention_by_count() -> None:
    store = ledger()
    ids = []
    for index in range(5):
        run_id = f"run-20261211-19300{index}-a1b2"
        ids.append(run_id)
        store.append(make_run(run_id, startedAt=f"2026-12-11T19:30:0{index}Z"))
    removed = store.prune("go-junit", max_runs=2, max_bytes=10**9)
    assert len(removed) == 3
    remaining = store.list("go-junit")
    assert len(remaining) == 2


def test_retention_counts_artifact_bytes() -> None:
    store = ledger()
    first = store.append(make_run("run-20261211-190000-a1b2", startedAt="2026-12-11T19:00:00Z"))
    second = store.append(make_run("run-20261211-200000-b2c3", startedAt="2026-12-11T20:00:00Z"))
    store.write_artifact("go-junit", first["id"], "results/big.bin", b"x" * 4096)
    store.write_artifact("go-junit", second["id"], "results/big.bin", b"x" * 4096)

    removed = store.prune("go-junit", max_runs=10, max_bytes=1)

    assert removed == [first["id"]]
    assert store.find(second["id"]) is not None
    assert not store.artifacts_dir("go-junit", first["id"]).exists()
    assert store.artifacts_dir("go-junit", second["id"]).exists()


def test_stats_include_artifacts() -> None:
    store = ledger()
    run = store.append(make_run())
    store.write_artifact("go-junit", run["id"], "results/a.bin", b"x" * 1024)
    stats = store.stats("go-junit")
    assert stats["runs"] == 1
    assert stats["jsonBytes"] > 0
    assert stats["artifactBytes"] >= 1024
    assert stats["bytes"] == stats["jsonBytes"] + stats["artifactBytes"]
    assert store.stats()["runs"] == 1


def test_corrupt_history_is_skipped() -> None:
    store = ledger()
    good = store.append(make_run())
    corrupt = store.engine_dir("go-junit") / "run-20261211-180000-ffff.json"
    corrupt.write_text("{not json", encoding="utf-8")
    runs = store.list("go-junit")
    assert [run["id"] for run in runs] == [good["id"]]


def test_invalid_engine_id_rejected() -> None:
    store = ledger()
    with pytest.raises(LedgerError):
        store.list("../escape")
    with pytest.raises(LedgerError):
        store.append(make_run(engine={"id": "../escape"}))


@pytest.mark.parametrize(
    "mutate",
    [
        lambda run: run.update(source="other"),
        lambda run: run.update(state="other"),
        lambda run: run.update(counts={"total": -1}),
        lambda run: run.update(command="cmd"),
        lambda run: run["cases"].append({"title": "no key"}),
        lambda run: run.update(startedAt=""),
    ],
)
def test_invalid_run_rejected(mutate) -> None:
    run = make_run()
    mutate(run)
    with pytest.raises(LedgerError):
        ledger().append(run)


def test_missing_run_raises() -> None:
    with pytest.raises(LedgerError) as excinfo:
        ledger().get("go-junit", "run-20261211-193000-ffff")
    assert excinfo.value.code == "E_RUN_NOT_FOUND"


def test_written_file_is_json() -> None:
    store = ledger()
    run = store.append(make_run())
    path = store.run_path("go-junit", run["id"])
    assert json.loads(path.read_text(encoding="utf-8"))["id"] == run["id"]
