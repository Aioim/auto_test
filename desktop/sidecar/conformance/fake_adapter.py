#!/usr/bin/env python3
"""Conformance fake analyzer (standard library only).

This is the reference *fixture* adapter used by the v2 contract tests. It is
deliberately small and deterministic: no project files are read, so a test can
assert exact unit counts and case keys.

It implements ``hello``, ``analyze`` (all/files, streaming), ``rows``,
``validate``, ``doctor`` and ``shutdown``, plus failure scenarios that a real
adapter must never trigger but the host must handle:

``normal`` (default)
    A valid analyzer with cases and one data group.
``bad-major``
    Declares protocol 1.0; the host must refuse to negotiate.
``bad-unit``
    Returns a duplicate case key; the host must reject the whole batch.
``crash``
    Exits non-zero on ``analyze``.
``non-json``
    Writes a plain text line to stdout instead of a JSON-RPC frame.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any

PROTOCOL = {"major": 2, "minor": 1}
ENGINE = {"id": "fake-conformance", "version": "1.0.0"}
FEATURES = ["stream-analyze"]
CAPABILITIES = ["analyze", "rows", "validate"]
LIMITS = {"maxAnalyzeMs": 10_000}

CASES = [
    {
        "kind": "case",
        "uri": "file:pkg/user_test.go",
        "version": "v1",
        "payload": {
            "cases": [
                {
                    "key": "pkg/user.TestCreateUser",
                    "title": "TestCreateUser",
                    "locator": {"uri": "pkg/user_test.go", "line": 10, "endLine": 24},
                    "resultKeys": [
                        "junit:pkg/user#TestCreateUser",
                        "junit:pkg/user.TestCreateUser",
                    ],
                    "runTarget": "pkg/user.TestCreateUser",
                    "traits": {"framework": "go-test", "suite": ["pkg/user"]},
                },
                {
                    "key": "pkg/user.TestListUsers",
                    "title": "TestListUsers",
                    "locator": {"uri": "pkg/user_test.go", "line": 30},
                    "resultKeys": ["junit:pkg/user#TestListUsers"],
                    "traits": {"framework": "go-test", "suite": ["pkg/user"]},
                },
            ]
        },
    },
    {
        "kind": "case",
        "uri": "file:pkg/order_test.go",
        "version": "v1",
        "payload": {
            "cases": [
                {
                    "key": "pkg/order.TestCreateOrder",
                    "title": "TestCreateOrder",
                    "locator": {"uri": "pkg/order_test.go", "line": 12},
                    "resultKeys": ["junit:pkg/order#TestCreateOrder"],
                    "traits": {"framework": "go-test", "suite": ["pkg/order"]},
                }
            ]
        },
    },
    {
        "kind": "data",
        "uri": "file:testdata/users.csv",
        "version": "v1",
        "payload": {
            "groups": [
                {
                    "id": "testdata/users.csv#create",
                    "name": "create",
                    "source": {
                        "uri": "file:testdata/users.csv",
                        "format": "csv",
                        "ranges": [{"startLine": 1, "endLine": 4}],
                    },
                    "columns": [
                        {"name": "role", "type": "string", "secret": False},
                        {"name": "token", "type": "string", "secret": True},
                    ],
                    "rowCount": 3,
                    "labels": {"env": "beta"},
                    "issues": [],
                }
            ]
        },
    },
]

ROWS = {
    "testdata/users.csv#create": [["admin", "***"], ["viewer", "***"], ["guest", "***"]]
}


def _write(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _result(request_id: Any, result: Any) -> None:
    _write({"jsonrpc": "2.0", "id": request_id, "result": result})


def _error(request_id: Any, code: int, message: str, data: Any = None) -> None:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    _write({"jsonrpc": "2.0", "id": request_id, "error": error})


def _notice(method: str, params: Any) -> None:
    _write({"jsonrpc": "2.0", "method": method, "params": params})


def _hello() -> dict[str, Any]:
    return {
        "protocol": PROTOCOL,
        "engine": ENGINE,
        "capabilities": CAPABILITIES,
        "limits": LIMITS,
        "features": FEATURES,
    }


def _select_units(mode: str, files: list[str]) -> tuple[list[dict[str, Any]], list[str]]:
    if mode == "files":
        wanted = set(files)
        selected = [unit for unit in CASES if unit["uri"][len("file:") :] in wanted]
        known = {unit["uri"][len("file:") :] for unit in CASES}
        stale = sorted(path for path in wanted if path not in known)
        return selected, stale
    return [dict(unit) for unit in CASES], []


def _analyze(
    request_id: Any,
    params: dict[str, Any],
    scenario: str,
) -> None:
    analysis_id = params.get("analysisId", "an-0")
    mode = params.get("mode", "all")
    files = params.get("files") or []
    stream = bool(params.get("stream"))
    units, stale = _select_units(mode, [str(item) for item in files])

    if scenario == "bad-unit":
        bad = json.loads(json.dumps(units[0]))
        bad["payload"]["cases"][0]["key"] = "pkg/user.TestListUsers"
        units = [bad]

    if stream:
        _result(request_id, {"analysisId": analysis_id})
        for seq, unit in enumerate(units, start=1):
            _notice(
                "analyze.batch",
                {
                    "analysisId": analysis_id,
                    "seq": seq,
                    "units": [unit],
                    "diagnostics": [],
                },
            )
        _result(
            request_id,
            {
                "analysisId": analysis_id,
                "done": True,
                "count": len(units),
                "stale": stale,
            },
        )
        return

    _result(
        request_id,
        {
            "units": units,
            "diagnostics": [],
            "stale": stale,
            "meta": {"generator": "fake-conformance", "scenario": scenario},
        },
    )


def _rows(params: dict[str, Any]) -> dict[str, Any]:
    groups: dict[str, Any] = {}
    for request in params.get("groups", []):
        group_id = request.get("id")
        offset = int(request.get("offset", 0))
        limit = int(request.get("limit", 200))
        rows = ROWS.get(group_id, [])
        groups[group_id] = {
            "columns": (
                CASES[2]["payload"]["groups"][0]["columns"]
                if group_id in ROWS
                else []
            ),
            "rows": rows[offset : offset + limit],
            "total": len(rows),
        }
    return {"groups": groups}


def _validate(params: dict[str, Any]) -> dict[str, Any]:
    diagnostics = []
    for item in params.get("files", []):
        text = item.get("text") or ""
        if "SYNTAX_ERROR" in text:
            diagnostics.append(
                {
                    "uri": item.get("uri"),
                    "line": 1,
                    "column": 1,
                    "severity": "error",
                    "code": "FAKE_SYNTAX",
                    "message": "fake syntax error",
                }
            )
    return {"diagnostics": diagnostics}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AutoTest conformance fake analyzer")
    parser.add_argument(
        "--scenario",
        default="normal",
        choices=["normal", "bad-major", "bad-unit", "crash", "non-json", "noise", "slow"],
    )
    args = parser.parse_args(argv)
    scenario = args.scenario

    for raw in iter(sys.stdin.buffer.readline, b""):
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            continue
        request_id = request.get("id")
        method = request.get("method")
        params = request.get("params") or {}

        if method == "hello":
            payload = _hello()
            if scenario == "bad-major":
                payload["protocol"] = {"major": 1, "minor": 0}
            _result(request_id, payload)
        elif method == "analyze":
            if scenario == "crash":
                sys.exit(3)
            if scenario == "non-json":
                # 以 `{` 开头但 JSON 不完整：这才是「帧损坏」，必须报协议错误。
                sys.stdout.write('{"broken": \n')
                sys.stdout.flush()
                continue
            if scenario == "noise":
                # 用户项目的 conftest 往 fd 1 打日志：宿主应跳过并继续等真正的帧。
                sys.stdout.write("2026-01-01 DEBUG Loading YAML file: demo.yaml\n")
                sys.stdout.flush()
            if scenario == "slow":
                time.sleep(30)
            _analyze(request_id, params, scenario)
        elif method == "rows":
            _result(request_id, _rows(params))
        elif method == "validate":
            _result(request_id, _validate(params))
        elif method == "run.start":
            run_id = str(params.get("runId") or "run-0")
            _result(request_id, {"runId": run_id, "startedAt": "2026-01-01T00:00:00Z"})
            _notice("run.log", {"runId": run_id, "line": "adapter log"})
            _notice(
                "run.finished",
                {
                    "runId": run_id,
                    "state": "passed",
                    "exitCode": 0,
                    "durationMs": 12,
                    "command": ["fake-runner", "--adapter"],
                    "attachments": [{"name": "note.txt", "path": "note.txt"}],
                    "counts": {
                        "total": 1,
                        "passed": 1,
                        "failed": 0,
                        "skipped": 0,
                        "broken": 0,
                        "error": 0,
                        "unknown": 0,
                        "unmatched": 0,
                    },
                    "cases": [
                        {
                            "key": "pkg/user.TestCreateUser",
                            "title": "TestCreateUser",
                            "status": "passed",
                            "durationMs": 12,
                            "attachments": [
                                {"name": "case.txt", "path": "note.txt"}
                            ],
                            "steps": [
                                {
                                    "name": "call",
                                    "status": "passed",
                                    "durationMs": 3,
                                    "startedAt": "2026-01-01T00:00:00Z",
                                    "parameters": [
                                        {"name": "url", "value": "/users"},
                                        {"name": "method", "value": "POST"},
                                    ],
                                    "attachments": [
                                        {"name": "body.json", "path": "note.txt"}
                                    ],
                                    "steps": [
                                        {
                                            "name": "post",
                                            "status": "passed",
                                            "durationMs": 1,
                                        }
                                    ],
                                }
                            ],
                        }
                    ],
                    "unmatched": [],
                },
            )
        elif method == "run.cancel":
            _result(request_id, {"ok": True})
        elif method == "doctor":
            _result(request_id, {"checks": [{"name": "fake", "ok": True}]})
        elif method == "shutdown":
            _result(request_id, {"ok": True})
            return 0
        else:
            _error(request_id, -32601, f"Method not found: {method}")
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised as a subprocess
    raise SystemExit(main())
