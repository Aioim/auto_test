"""Host-side JSON-RPC 2.0 message parsing (NDJSON).

The transport is NDJSON: one JSON value per line. A line may contain a single
request/notification or a batch array. Parsing is kept free of IO so the same
functions are used by the live server and by unit tests.

The *engine* transport reuses the same JSON-RPC shape but has its own framing
and version negotiation (:mod:`autotest_core.protocol.frames`,
:mod:`autotest_core.protocol.version`).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any

from ..errors import (
    INVALID_PARAMS,
    INVALID_REQUEST,
    PARSE_ERROR,
    RpcError,
)

#: JSON-RPC ids are strings, numbers, or null. Booleans are *not* numbers here
#: even though Python says ``True == 1``.
JsonId = str | int | float | None

#: Maximum accepted line length. A runaway client should not be able to make
#: the sidecar allocate unbounded memory before the JSON parser runs.
MAX_LINE_BYTES = 32 * 1024 * 1024

#: Sentinel returned by the stdin reader when it dropped an oversized line.
#: The server turns it into one explicit JSON-RPC error instead of trying to
#: parse a truncated JSON fragment.
OVERLONG_LINE = "\x00autotest:line-too-large\x00"


@dataclass(frozen=True)
class Request:
    """A validated JSON-RPC request or notification."""

    id: JsonId
    method: str
    params: Any
    is_notification: bool


def parse_json(line: str) -> Any:
    """Decode one NDJSON frame.

    Empty lines are ignored by the caller, not here: a JSON parse error on a
    non-empty line is a protocol error and must be reported.
    """
    try:
        return json.loads(line)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise RpcError(
            PARSE_ERROR,
            "PARSE_ERROR",
            {"detail": str(exc)},
        ) from exc


def extract_id(payload: Any) -> JsonId:
    """Best-effort id extraction for error responses.

    An invalid request may still carry a usable id. The spec allows ``null``
    when the id cannot be determined; we echo a valid scalar id so clients can
    correlate the failure.
    """
    if not isinstance(payload, dict) or "id" not in payload:
        return None
    value = payload["id"]
    if _is_valid_id(value):
        return value
    return None


def _is_valid_id(value: Any) -> bool:
    if value is None or isinstance(value, str):
        return True
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    return False


def parse_request(payload: Any) -> Request:
    """Validate a single request object.

    Raises :class:`RpcError` with ``-32600`` for structural problems and
    ``-32602`` when only ``params`` has the wrong container type (the method
    and id are still trustworthy in that case).
    """
    if not isinstance(payload, dict):
        raise RpcError(
            INVALID_REQUEST,
            "INVALID_REQUEST",
            {"detail": "request must be a JSON object"},
        )

    if payload.get("jsonrpc") != "2.0":
        raise RpcError(
            INVALID_REQUEST,
            "INVALID_REQUEST",
            {"detail": 'jsonrpc must be "2.0"'},
        )

    method = payload.get("method")
    if not isinstance(method, str) or not method:
        raise RpcError(
            INVALID_REQUEST,
            "INVALID_REQUEST",
            {"detail": "method must be a non-empty string"},
        )

    has_id = "id" in payload
    request_id = payload.get("id")
    if has_id and not _is_valid_id(request_id):
        raise RpcError(
            INVALID_REQUEST,
            "INVALID_REQUEST",
            {"detail": "id must be a string, number, or null"},
        )

    params: Any
    if "params" not in payload:
        params = {}
    else:
        params = payload["params"]
        if not isinstance(params, (dict, list)):
            raise RpcError(
                INVALID_PARAMS,
                "INVALID_PARAMS",
                {
                    "method": method,
                    "field": "params",
                    "detail": "params must be an object or array",
                },
            )

    return Request(
        id=request_id,
        method=method,
        params=params,
        is_notification=not has_id,
    )


def is_batch(payload: Any) -> bool:
    return isinstance(payload, list)


def result_response(request_id: JsonId, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def error_response(request_id: JsonId, error: RpcError) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": error.to_error()}


def notification(method: str, params: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "method": method, "params": params}
