"""Wire protocol: host JSON-RPC, NDJSON framing, and engine version negotiation.

The host and the engine adapter share the JSON-RPC 2.0 envelope but not the
same lifecycle: the host transport is :mod:`.rpc` (NDJSON over stdio, requests
from the desktop shell), while the engine transport adds version negotiation
(:mod:`.version`) and framing limits (:mod:`.frames`).
"""

from __future__ import annotations

from .rpc import (
    MAX_LINE_BYTES,
    OVERLONG_LINE,
    Request,
    error_response,
    extract_id,
    is_batch,
    notification,
    parse_json,
    parse_request,
    result_response,
)
from .version import (
    HOST_FEATURES,
    LATEST_MINOR,
    SUPPORTED_MAJOR,
    Negotiated,
    ProtocolVersion,
    hello_params,
    negotiate,
    parse_features,
    protocol_error,
    require_supported,
)

__all__ = [
    "HOST_FEATURES",
    "LATEST_MINOR",
    "MAX_LINE_BYTES",
    "OVERLONG_LINE",
    "SUPPORTED_MAJOR",
    "Negotiated",
    "ProtocolVersion",
    "Request",
    "error_response",
    "extract_id",
    "hello_params",
    "is_batch",
    "negotiate",
    "notification",
    "parse_features",
    "parse_json",
    "parse_request",
    "protocol_error",
    "require_supported",
    "result_response",
]
