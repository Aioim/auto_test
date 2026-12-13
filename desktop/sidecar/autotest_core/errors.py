"""JSON-RPC 2.0 errors and the application error catalogue.

Two layers are intentionally kept apart:

* the numeric ``code`` belongs to JSON-RPC (``-32700`` … ``-32603`` are
  reserved by the spec, ``-32000`` … ``-32099`` are implementation defined);
* ``data.code`` is a stable ``E_*`` token used by the frontend. It mirrors the
  ``ReloadFailure.code`` values already used by the Tauri snapshot command, so
  a caller can switch on one error vocabulary regardless of transport.

The public message for application errors is the uppercase token from the
design doc (``PROJECT_NOT_FOUND``); the human readable sentence lives in
``data.message``.
"""

from __future__ import annotations

from typing import Any

# ---------------------------------------------------------------------------
# JSON-RPC 2.0 reserved codes
# ---------------------------------------------------------------------------
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

# ---------------------------------------------------------------------------
# Implementation-defined codes (-32000 … -32099)
# ---------------------------------------------------------------------------
PROJECT_NOT_FOUND = -32001
PROJECT_INVALID = -32002
ENGINE_NOT_FOUND = -32003
WORKSPACE_FAILED = -32004
GIT_FAILED = -32005
RUN_NOT_FOUND = -32006
RUN_BUSY = -32007
UNSUPPORTED = -32008
TIMEOUT = -32009
CANCELED = -32010
FS_FAILED = -32011
ENGINE_UNTRUSTED = -32012
ENGINE_TOOLCHAIN = -32013
ENGINE_SCHEMA = -32014
EDIT_FAILED = -32015
CONFLICT = -32016
ENGINE_PROTOCOL = -32017
ENGINE_RESULTS = -32018
UNSUPPORTED_FILTER = -32019
ENGINE_CRASH = -32020

#: Stable frontend-facing tokens shared with
#: ``desktop/src/features/workspace/types.ts`` and `docs/sidecar-protocol.md`.
#: ``tests/test_error_catalogue.py`` pins "every emitted literal is listed".
ERROR_CODES = frozenset(
    {
        "E_NO_PROVIDER",
        "E_IO",
        "E_PARSE",
        "E_SCHEMA",
        "E_TIMEOUT",
        "E_BUSY",
        "E_UNKNOWN",
        "E_NOT_FOUND",
        "E_NOT_DIR",
        "E_OUTSIDE_ROOT",
        "E_TOO_LARGE",
        "E_BINARY",
        "E_INVALID_PATH",
        "E_UNSUPPORTED",
        "E_UNSUPPORTED_FILTER",
        "E_RESULTS",
        "E_WORKSPACE_CLOSED",
        "E_PROJECT_NOT_FOUND",
        "E_PROJECT_INVALID",
        "E_SCHEMA_V2_REQUIRED",
        "E_ENGINE_NOT_FOUND",
        "E_GIT_FAILED",
        "E_RUN_NOT_FOUND",
        "E_RUN_BUSY",
        "E_CANCELED",
        "E_STALE",
        # Engine boundary (manifest / trust / runtime / protocol).
        "E_ENGINE_SCHEMA",
        "E_ENGINE_EXISTS",
        "E_ENGINE_PATH",
        "E_ENGINE_PROTOCOL",
        "E_ENGINE_UNAVAILABLE",
        "E_ENGINE_TIMEOUT",
        "E_ENGINE_CRASH",
        "E_UNTRUSTED",
        "E_TOOLCHAIN",
        "E_VALIDATION",
        "E_READONLY",
        "E_NOT_AUTHORABLE",
        "E_CONFLICT",
        "E_NOT_IMPLEMENTED",
        "E_INTERNAL",
    }
)


class RpcError(Exception):
    """An error that can be serialized into a JSON-RPC error object."""

    def __init__(
        self,
        code: int,
        message: str,
        data: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data

    def to_error(self) -> dict[str, Any]:
        error: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.data is not None:
            error["data"] = self.data
        return error


def invalid_params(method: str, field: str, detail: str) -> RpcError:
    """Build a spec-compliant ``-32602`` for a bad parameter."""
    return RpcError(
        INVALID_PARAMS,
        "INVALID_PARAMS",
        {"method": method, "field": field, "detail": detail},
    )


def app_error(
    code: str,
    message: str,
    *,
    stage: str = "resolve",
    detail: str | None = None,
    rpc_code: int = INTERNAL_ERROR,
) -> RpcError:
    """Build an application error with both numeric and stable codes."""
    return RpcError(
        rpc_code,
        code.upper(),
        {"code": code, "stage": stage, "message": message, "detail": detail},
    )


def fs_failure(error: Any) -> RpcError:
    """Map a ``FileService`` failure to ``FS_FAILED``."""
    return RpcError(
        FS_FAILED,
        "FS_FAILED",
        {
            "code": getattr(error, "code", "E_IO"),
            "stage": getattr(error, "stage", "read"),
            "message": str(error) or "文件操作失败",
            "detail": getattr(error, "detail", None),
        },
    )


def not_found(kind: str, value: str) -> RpcError:
    """Project/run lookup failures share one shape."""
    if kind == "project":
        return RpcError(
            PROJECT_NOT_FOUND,
            "PROJECT_NOT_FOUND",
            {"code": "E_PROJECT_NOT_FOUND", "path": value},
        )
    return RpcError(
        RUN_NOT_FOUND,
        "RUN_NOT_FOUND",
        {"code": "E_RUN_NOT_FOUND", "id": value},
    )
