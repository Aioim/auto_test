"""NDJSON framing for the engine (Analyzer) transport.

One line is one JSON-RPC 2.0 message. ``stdout`` carries protocol frames only;
anything on ``stderr`` is a log line and never parsed here.

The reader enforces the 32 MB single-line limit from the design doc *before*
JSON decoding, so a runaway adapter cannot make the host allocate unbounded
memory. Blank lines are skipped (an adapter that prints ``\\n`` is harmless),
but a non-JSON line is a protocol failure.
"""

from __future__ import annotations

import io
import json
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, BinaryIO, TextIO, cast

from ..errors import RpcError
from .version import protocol_error

#: One frame may not exceed this many bytes (design doc 6.1).
MAX_FRAME_BYTES = 32 * 1024 * 1024


class FrameError(RuntimeError):
    """A malformed or oversized NDJSON frame."""

    def __init__(self, message: str, *, detail: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail


@dataclass(frozen=True)
class RpcFailure:
    """A JSON-RPC error object received from an adapter."""

    code: int
    message: str
    data: Any = None


def encode_frame(payload: Any) -> bytes:
    """Serialize one message plus its trailing newline as UTF-8 bytes."""
    try:
        text = json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise FrameError("帧无法序列化为 JSON", detail=str(exc)) from exc
    encoded = text.encode("utf-8")
    if len(encoded) > MAX_FRAME_BYTES:
        raise FrameError(
            "帧超过单行上限",
            detail=f"{len(encoded)} > {MAX_FRAME_BYTES}",
        )
    return encoded + b"\n"


def decode_frame(line: str) -> dict[str, Any]:
    """Decode one already-split line into a JSON object."""
    try:
        payload = json.loads(line)
    except json.JSONDecodeError as exc:
        # 原始行必须进 detail：适配器被第三方库的 print 污染时，只报「Expecting
        # value」等于什么都没说，用户和日志都需要看到到底打出了什么。
        raise FrameError(
            "适配器输出了非 JSON 行",
            detail=f"{exc}；原始行：{line_preview(line)}",
        ) from exc
    if not isinstance(payload, dict):
        raise FrameError(
            "适配器输出必须是 JSON 对象",
            detail=f"实际类型：{type(payload).__name__}；原始行：{line_preview(payload)}",
        )
    return payload


def line_preview(value: Any, limit: int = 200) -> str:
    """单行预览：换行转义、超长截断，保证日志不被一整页输出刷屏。"""
    text = value if isinstance(value, str) else repr(value)
    text = text.replace("\r", "\\r").replace("\n", "\\n")
    return text if len(text) <= limit else f"{text[:limit]}…"


class FrameReader:
    """Read NDJSON frames from a binary stream (one line per message)."""

    def __init__(
        self,
        stream: BinaryIO,
        *,
        max_bytes: int = MAX_FRAME_BYTES,
        on_noise: Callable[[str], None] | None = None,
    ) -> None:
        self._stream = stream
        self._max_bytes = max_bytes
        self._on_noise = on_noise

    def read(self) -> dict[str, Any] | None:
        """Return the next frame, or ``None`` at EOF."""
        while True:
            raw = self._stream.readline(self._max_bytes + 1)
            if not raw:
                return None
            if len(raw) > self._max_bytes:
                self._drain(raw)
                raise FrameError(
                    "适配器输出行超过上限",
                    detail=f"maxBytes={self._max_bytes}",
                )
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise FrameError("适配器输出不是 UTF-8", detail=str(exc)) from exc
            text = text.strip().lstrip("\ufeff")
            if not text:
                continue
            # 适配器的 stdio 是协议通道，但用户项目里的 conftest/插件可能把日志
            # 直接写到 fd 1（sys.stdout 被重定向了，fd 没有）。这类行永远不可能
            # 是帧，跳过并交给上层记录——一个 stray 的 DEBUG 不该让整个工作区
            # 变成「引擎协议错误」。合法的 JSON（哪怕不是对象）和以 `{` 开头的
            # 坏行仍然按协议错误处理：那可能是被截断的帧。
            try:
                return decode_frame(text)
            except FrameError:
                if text.startswith("{") or _is_json(text):
                    raise
                if self._on_noise is not None:
                    self._on_noise(text)

    def __iter__(self) -> Iterator[dict[str, Any]]:
        while True:
            frame = self.read()
            if frame is None:
                return
            yield frame

    def _drain(self, raw: bytes) -> None:
        """Discard the rest of an oversized line so the next frame starts clean."""
        while raw and not raw.endswith(b"\n"):
            raw = self._stream.readline(self._max_bytes)


def _is_json(text: str) -> bool:
    try:
        json.loads(text)
    except json.JSONDecodeError:
        return False
    return True


class FrameWriter:
    """Thread-safe NDJSON writer."""

    def __init__(self, stream: BinaryIO | TextIO) -> None:
        self._stream = stream
        self._lock = threading.Lock()

    def write(self, payload: Any) -> None:
        data = encode_frame(payload)
        with self._lock:
            stream = self._stream
            if isinstance(stream, io.TextIOBase):
                stream.write(data.decode("utf-8"))
            else:
                # The union is not narrowed by the isinstance check above
                # because ``TextIOBase`` is a runtime class, not ``TextIO``.
                cast(BinaryIO, stream).write(data)
            stream.flush()


# ---------------------------------------------------------------------------
# JSON-RPC 2.0 message constructors
# ---------------------------------------------------------------------------


def request_frame(request_id: Any, method: str, params: Any = None) -> dict[str, Any]:
    frame: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        frame["params"] = params
    return frame


def notification_frame(method: str, params: Any = None) -> dict[str, Any]:
    frame: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        frame["params"] = params
    return frame


def result_frame(request_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def error_frame(request_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def is_response(frame: dict[str, Any]) -> bool:
    return "id" in frame and ("result" in frame or "error" in frame)


def is_notification(frame: dict[str, Any]) -> bool:
    return "method" in frame and "id" not in frame


def response_result(frame: dict[str, Any], request_id: Any) -> Any:
    """Return the ``result`` of a matching response or raise.

    A mismatched id or a missing ``result`` is ``E_ENGINE_PROTOCOL``: the
    adapter is not speaking the protocol, regardless of how valid its JSON is.
    """
    if frame.get("jsonrpc") != "2.0":
        raise protocol_error("适配器响应缺少 jsonrpc:2.0")
    if frame.get("id") != request_id:
        raise protocol_error(
            "适配器响应 id 不匹配",
            detail=f"期望 {request_id!r}，实际 {frame.get('id')!r}",
        )
    if "error" in frame:
        error = frame.get("error")
        raise protocol_error(
            "适配器返回错误",
            detail=_error_detail(error),
            adapterError=error if isinstance(error, dict) else None,
        )
    if "result" not in frame:
        raise protocol_error("适配器响应缺少 result")
    return frame["result"]


def _error_detail(error: Any) -> str:
    if isinstance(error, dict):
        return f"{error.get('code')} {error.get('message')}"
    return str(error)


def rpc_error_data(error: RpcError) -> dict[str, Any]:
    """Expose the host error as ``data`` for debugging (not sent to adapters)."""
    return {"code": error.data.get("code") if isinstance(error.data, dict) else None}
