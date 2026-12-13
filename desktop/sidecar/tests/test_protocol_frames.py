"""NDJSON framing for the engine transport (design doc 6.1)."""

from __future__ import annotations

import io

import pytest

from autotest_core.errors import RpcError
from autotest_core.protocol.frames import (
    FrameError,
    FrameReader,
    FrameWriter,
    decode_frame,
    encode_frame,
    error_frame,
    line_preview,
    notification_frame,
    request_frame,
    response_result,
)


def test_encode_decode_round_trip() -> None:
    payload = {"jsonrpc": "2.0", "id": 1, "method": "hello", "params": {"x": "中文"}}
    data = encode_frame(payload)
    assert data.endswith(b"\n")
    assert decode_frame(data.decode("utf-8")) == payload


def test_reader_skips_blank_lines() -> None:
    stream = io.BytesIO(b"\n\n" + encode_frame({"id": 1}) + b"\n")
    reader = FrameReader(stream)
    assert reader.read() == {"id": 1}
    assert reader.read() is None


def test_reader_skips_noise_lines_and_reports_them() -> None:
    """用户 conftest 往 fd 1 打日志不应该让整个工作区「引擎协议错误」。"""
    noise: list[str] = []
    stream = io.BytesIO(b"2026-01-01 DEBUG Loading YAML\n" + encode_frame({"id": 1}))
    reader = FrameReader(stream, on_noise=noise.append)
    assert reader.read() == {"id": 1}
    assert len(noise) == 1
    assert "Loading YAML" in noise[0]


def test_reader_rejects_a_malformed_json_object() -> None:
    """以 `{` 开头的坏行仍是协议错误：那可能是被截断的帧，不能静默丢掉。"""
    reader = FrameReader(io.BytesIO(b'{"id": 1,\n'))
    with pytest.raises(FrameError):
        reader.read()


def test_non_json_error_quotes_the_offending_line() -> None:
    """只报「Expecting value」等于没说：原始行必须进 detail，日志才查得下去。"""
    with pytest.raises(FrameError) as raised:
        decode_frame("WARNING: deprecated import")
    assert "WARNING: deprecated import" in (raised.value.detail or "")


def test_non_object_frame_quotes_the_offending_line() -> None:
    with pytest.raises(FrameError) as raised:
        decode_frame("[1, 2]")
    assert "原始行：[1, 2]" in (raised.value.detail or "")


def test_line_preview_escapes_and_truncates() -> None:
    assert line_preview("a\nb") == "a\\nb"
    preview = line_preview("x" * 500)
    assert len(preview) == 201
    assert preview.endswith("…")


def test_reader_rejects_non_object() -> None:
    reader = FrameReader(io.BytesIO(b"[1,2]\n"))
    with pytest.raises(FrameError):
        reader.read()


def test_reader_rejects_oversized_and_drains() -> None:
    oversized = b"{" + b"x" * 64 + b"}\n"
    stream = io.BytesIO(oversized + encode_frame({"id": 2}))
    reader = FrameReader(stream, max_bytes=32)
    with pytest.raises(FrameError):
        reader.read()
    # The oversized line was drained; the next frame still parses.
    assert reader.read() == {"id": 2}


def test_writer_bytes_and_text() -> None:
    binary = io.BytesIO()
    FrameWriter(binary).write({"id": 1})
    assert FrameReader(io.BytesIO(binary.getvalue())).read() == {"id": 1}

    text = io.StringIO()
    FrameWriter(text).write({"id": 2})
    assert FrameReader(io.BytesIO(text.getvalue().encode())).read() == {"id": 2}


def test_response_result_validates_id_and_error() -> None:
    assert response_result({"jsonrpc": "2.0", "id": 3, "result": {"ok": True}}, 3) == {
        "ok": True
    }
    with pytest.raises(RpcError):
        response_result({"jsonrpc": "2.0", "id": 4, "result": {}}, 3)
    with pytest.raises(RpcError):
        response_result(
            {"jsonrpc": "2.0", "id": 3, "error": {"code": -32601, "message": "no"}},
            3,
        )


def test_message_constructors() -> None:
    assert request_frame(1, "x") == {"jsonrpc": "2.0", "id": 1, "method": "x"}
    assert notification_frame("y", {"a": 1})["params"] == {"a": 1}
    assert error_frame(2, -32601, "no")["error"] == {"code": -32601, "message": "no"}
