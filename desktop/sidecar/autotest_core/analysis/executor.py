"""Executor event contract (``run.finished``).

The optional Executor protocol returns counts and per-case results as an event;
the host validates that shape before writing it to the ledger. Unknown fields
are ignored so an adapter can add metadata without breaking the host.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

__all__ = ["ExecutorError", "validate_run_finished"]

_STATES = frozenset({"passed", "failed", "canceled", "error"})
_CASE_STATUSES = frozenset(
    {"passed", "failed", "skipped", "broken", "error", "unknown"}
)
_COUNTERS = (
    "total",
    "passed",
    "failed",
    "skipped",
    "broken",
    "error",
    "unknown",
    "unmatched",
)


class ExecutorError(ValueError):
    code = "E_ENGINE_SCHEMA"

    def __init__(self, message: str, *, field_name: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.field_name = field_name

    def as_data(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "stage": "executor",
            "message": self.message,
            **({"field": self.field_name} if self.field_name else {}),
        }


def _validate_steps(value: Any, field_name: str, depth: int = 0) -> list[dict[str, Any]]:
    if depth > 10:
        raise ExecutorError("steps 嵌套过深", field_name=field_name)
    if not isinstance(value, list):
        raise ExecutorError(f"{field_name} 必须是数组", field_name=field_name)
    steps: list[dict[str, Any]] = []
    for index, item in enumerate(value):
        field = f"{field_name}[{index}]"
        if not isinstance(item, Mapping):
            raise ExecutorError(f"{field} 必须是对象", field_name=field)
        name = item.get("name")
        if not isinstance(name, str) or not name:
            raise ExecutorError(f"{field}.name 非法", field_name=f"{field}.name")
        status = item.get("status", "unknown")
        if status not in _CASE_STATUSES:
            raise ExecutorError(
                f"{field}.status 非法：{status!r}", field_name=f"{field}.status"
            )
        duration = item.get("durationMs", 0)
        if isinstance(duration, bool) or not isinstance(duration, int) or duration < 0:
            raise ExecutorError(
                f"{field}.durationMs 必须是非负整数",
                field_name=f"{field}.durationMs",
            )
        attachments = item.get("attachments") or []
        if not isinstance(attachments, list):
            raise ExecutorError(
                f"{field}.attachments 必须是数组",
                field_name=f"{field}.attachments",
            )
        nested = item.get("steps") or []
        steps.append(
            {
                **dict(item),
                "name": name,
                "status": status,
                "durationMs": duration,
                "attachments": [att for att in attachments if isinstance(att, Mapping)],
                "steps": _validate_steps(nested, f"{field}.steps", depth + 1),
            }
        )
    return steps


def validate_run_finished(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise ExecutorError("run.finished 必须是对象")
    run_id = payload.get("runId")
    if not isinstance(run_id, str) or not run_id:
        raise ExecutorError("run.finished 缺少 runId", field_name="runId")
    state = payload.get("state")
    if state not in _STATES:
        raise ExecutorError(
            f"run.finished.state 非法：{state!r}", field_name="state"
        )
    counts = payload.get("counts")
    if not isinstance(counts, Mapping):
        raise ExecutorError("run.finished 缺少 counts", field_name="counts")
    normalized = {}
    for name in _COUNTERS:
        value = counts.get(name, 0)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ExecutorError(
                f"counts.{name} 必须是非负整数", field_name=f"counts.{name}"
            )
        normalized[name] = value
    cases = payload.get("cases", [])
    if not isinstance(cases, list):
        raise ExecutorError("run.finished.cases 必须是数组", field_name="cases")
    normalized_cases = []
    for index, case in enumerate(cases):
        if not isinstance(case, Mapping) or not isinstance(case.get("key"), str):
            raise ExecutorError(
                f"cases[{index}] 缺少 key", field_name=f"cases[{index}].key"
            )
        status = case.get("status", "unknown")
        if status not in _CASE_STATUSES:
            raise ExecutorError(
                f"cases[{index}].status 非法：{status!r}",
                field_name=f"cases[{index}].status",
            )
        for key in ("steps", "attachments"):
            value = case.get(key)
            if value is not None and not isinstance(value, list):
                raise ExecutorError(
                    f"cases[{index}].{key} 必须是数组",
                    field_name=f"cases[{index}].{key}",
                )
        if case.get("steps") is not None:
            normalized_case = dict(case)
            normalized_case["steps"] = _validate_steps(
                case.get("steps"),
                f"cases[{index}].steps",
            )
            normalized_cases.append(normalized_case)
        else:
            normalized_cases.append(dict(case))
    unmatched = payload.get("unmatched", [])
    if not isinstance(unmatched, list):
        raise ExecutorError(
            "run.finished.unmatched 必须是数组", field_name="unmatched"
        )
    command = payload.get("command", [])
    if command is None:
        command = []
    if not isinstance(command, list) or not all(
        isinstance(item, str) for item in command
    ):
        raise ExecutorError(
            "run.finished.command 必须是字符串数组", field_name="command"
        )
    raw_attachments = payload.get("attachments", [])
    if raw_attachments is None:
        raw_attachments = []
    if not isinstance(raw_attachments, list):
        raise ExecutorError(
            "run.finished.attachments 必须是数组", field_name="attachments"
        )
    attachments = []
    for index, item in enumerate(raw_attachments):
        if not isinstance(item, Mapping):
            raise ExecutorError(
                f"attachments[{index}] 必须是对象",
                field_name=f"attachments[{index}]",
            )
        attachment_name = item.get("name")
        attachment_path = item.get("path")
        if not isinstance(attachment_name, str) or not attachment_name:
            raise ExecutorError(
                f"attachments[{index}].name 非法",
                field_name=f"attachments[{index}].name",
            )
        if not isinstance(attachment_path, str) or not attachment_path:
            raise ExecutorError(
                f"attachments[{index}].path 非法",
                field_name=f"attachments[{index}].path",
            )
        attachments.append(dict(item))
    return {
        **payload,
        "runId": run_id,
        "state": state,
        "counts": normalized,
        "cases": normalized_cases,
        "unmatched": [item for item in unmatched if isinstance(item, Mapping)],
        "command": list(command),
        "attachments": attachments,
    }
