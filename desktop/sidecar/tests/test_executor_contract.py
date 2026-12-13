"""Executor run.finished contract validation."""

from __future__ import annotations

import pytest
from autotest_core.analysis.executor import ExecutorError, validate_run_finished


def payload() -> dict:
    return {
        "runId": "run-1",
        "state": "passed",
        "counts": {"total": 2, "passed": 1, "failed": 1},
        "cases": [
            {"key": "a.TestOne", "title": "TestOne", "status": "passed"},
            {"key": "a.TestTwo", "title": "TestTwo", "status": "failed"},
        ],
        "unmatched": [{"title": "Ghost", "resultKeys": ["junit:a#Ghost"]}],
        "command": ["runner", "--adapter"],
        "extra": "ignored",
    }


def test_valid_payload_is_normalized() -> None:
    result = validate_run_finished(payload())
    assert result["runId"] == "run-1"
    assert result["counts"]["total"] == 2
    assert result["counts"]["broken"] == 0
    assert len(result["cases"]) == 2
    assert len(result["unmatched"]) == 1
    assert result["command"] == ["runner", "--adapter"]


def test_nested_steps_are_normalized() -> None:
    data = payload()
    data["cases"][0]["steps"] = [
        {
            "name": "login",
            "status": "passed",
            "durationMs": 10,
            "steps": [{"name": "post", "status": "passed"}],
        }
    ]
    result = validate_run_finished(data)
    step = result["cases"][0]["steps"][0]
    assert step["name"] == "login"
    assert step["steps"][0]["name"] == "post"
    assert step["steps"][0]["durationMs"] == 0


def test_invalid_nested_step_rejected() -> None:
    data = payload()
    data["cases"][0]["steps"] = [{"name": "login", "status": "running"}]
    with pytest.raises(ExecutorError):
        validate_run_finished(data)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda data: data.pop("runId"),
        lambda data: data.update(state="running"),
        lambda data: data.pop("counts"),
        lambda data: data["counts"].update(total=-1),
        lambda data: data["cases"].append({"title": "no key"}),
        lambda data: data["cases"][0].update(status="running"),
        lambda data: data["cases"][0].update(steps="nope"),
        lambda data: data.update(unmatched="nope"),
    ],
)
def test_invalid_payload_rejected(mutate) -> None:
    data = payload()
    mutate(data)
    with pytest.raises(ExecutorError):
        validate_run_finished(data)
