"""JSON-RPC 2.0 over NDJSON stdio.

The reader loop is deliberately small: parse a line, validate it, hand it to a
worker pool, write one response. Long methods (snapshot scans, pytest runs)
never block the loop, and stdout writes are serialized because job watchers
and request workers both emit frames.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .context import Context, utc_now
from .errors import (
    INTERNAL_ERROR,
    INVALID_REQUEST,
    PARSE_ERROR,
    RpcError,
)
from .log import get_logger
from .protocol import (
    MAX_LINE_BYTES,
    OVERLONG_LINE,
    Request,
    error_response,
    extract_id,
    notification,
    parse_json,
    parse_request,
    result_response,
)
from .registry import Registry

logger = get_logger("server")

ReadLine = Callable[[], str | None]
WriteLine = Callable[[str], None]


class SidecarServer:
    def __init__(
        self,
        registry: Registry,
        context: Context,
        *,
        read_line: ReadLine,
        write_line: WriteLine,
        max_workers: int = 4,
    ) -> None:
        self.registry = registry
        self.context = context
        self._read_line = read_line
        self._write_line = write_line
        self._workers = max(1, max_workers)
        self._executor = ThreadPoolExecutor(
            max_workers=self._workers,
            thread_name_prefix="autotest-rpc",
        )
        self._write_lock = threading.Lock()
        self._stopping = threading.Event()
        context.event_sink = self.emit_event

    # -- lifecycle --------------------------------------------------------
    def serve(self) -> None:
        logger.info(
            "sidecar ready",
            extra={
                "pid": os.getpid(),
                "methods": len(self.registry.names()),
                "workers": self._workers,
            },
        )
        try:
            while not self._stopping.is_set():
                try:
                    line = self._read_line()
                except (OSError, UnicodeError) as exc:
                    logger.error("stdin read failed", extra={"detail": str(exc)})
                    break
                if line is None:
                    break
                line = line.strip().lstrip("\ufeff")
                if not line:
                    continue
                if line == OVERLONG_LINE:
                    self._write(
                        error_response(
                            None,
                            RpcError(
                                INVALID_REQUEST,
                                "INVALID_REQUEST",
                                {
                                    "detail": "请求行超过上限",
                                    "maxBytes": MAX_LINE_BYTES,
                                },
                            ),
                        )
                    )
                    continue

                try:
                    payload = parse_json(line)
                except RpcError as error:
                    self._write(error_response(None, error))
                    continue

                if isinstance(payload, list):
                    if not payload:
                        self._write(
                            error_response(
                                None,
                                RpcError(
                                    INVALID_REQUEST,
                                    "INVALID_REQUEST",
                                    {"detail": "batch 不能为空数组"},
                                ),
                            )
                        )
                    elif any(isinstance(item, dict) and item.get("method") == "shutdown" for item in payload):
                        # Same reasoning as the single-request case: handle on
                        # the reader thread so the batch response is flushed
                        # before the loop stops.
                        self._handle_batch(payload)
                        if self._stopping.is_set():
                            break
                    else:
                        self._executor.submit(self._handle_batch, payload)
                    continue

                # `shutdown` is handled on the reader thread: a worker could
                # set the stop flag while the reader is blocked on stdin, and
                # then the response would never be flushed.
                if isinstance(payload, dict) and payload.get("method") == "shutdown":
                    self._handle_single(payload)
                    if self._stopping.is_set():
                        break
                else:
                    self._executor.submit(self._handle_single, payload)
        except KeyboardInterrupt:
            logger.info("interrupted")
        finally:
            self._shutdown()

    def _shutdown(self) -> None:
        self._stopping.set()
        # Let in-flight work finish so responses are not truncated. A hung
        # scan is bounded by its own timeout, and the host kills the process
        # after its shutdown grace period regardless.
        self._executor.shutdown(wait=True, cancel_futures=False)
        try:
            self.context.close()
        except Exception:  # noqa: BLE001 - shutdown must not raise
            logger.exception("context close failed")
        logger.info("sidecar stopped")

    # -- request handling -------------------------------------------------
    def _handle_single(self, payload: Any) -> None:
        response = self._process_payload(payload)
        if response is not None:
            self._write(response)

    def _handle_batch(self, payload: list[Any]) -> None:
        responses: list[dict[str, Any]] = []
        for item in payload:
            response = self._process_payload(item)
            if response is not None:
                responses.append(response)
        if responses:
            self._write(responses)

    def _process_payload(self, payload: Any) -> dict[str, Any] | None:
        request_id = extract_id(payload)
        try:
            request = parse_request(payload)
        except RpcError as error:
            # A malformed notification has no id and must not receive a reply.
            if isinstance(payload, dict) and "id" not in payload:
                logger.warning(
                    "invalid notification",
                    extra={"code": error.code, "detail": error.data},
                )
                return None
            return error_response(request_id, error)

        if request.is_notification:
            try:
                self._invoke(request)
            except Exception:  # noqa: BLE001 - notifications never reply
                logger.exception("notification failed", extra={"method": request.method})
            finally:
                if self.context.shutdown.is_set():
                    self._stopping.set()
            return None

        try:
            result = self._invoke(request)
        except RpcError as error:
            return error_response(request.id, error)
        except Exception as exc:  # noqa: BLE001 - server boundary
            logger.exception("method failed", extra={"method": request.method})
            return error_response(request.id, _internal_error(exc))
        finally:
            if self.context.shutdown.is_set():
                self._stopping.set()
        return result_response(request.id, result)

    def _invoke(self, request: Request) -> Any:
        started = time.monotonic()
        logger.info(
            "rpc request",
            extra={"method": request.method, "requestId": request.id},
        )
        try:
            result = self.registry.invoke(request.method, self.context, request.params)
        except RpcError as error:
            duration = int((time.monotonic() - started) * 1000)
            logger.warning(
                "rpc error",
                extra={
                    "method": request.method,
                    "requestId": request.id,
                    "durationMs": duration,
                    "code": (
                        error.data.get("code")
                        if isinstance(error.data, dict)
                        else None
                    ),
                },
            )
            raise
        except Exception:
            duration = int((time.monotonic() - started) * 1000)
            logger.exception(
                "rpc exception",
                extra={
                    "method": request.method,
                    "requestId": request.id,
                    "durationMs": duration,
                },
            )
            raise
        duration = int((time.monotonic() - started) * 1000)
        logger.info(
            "rpc response",
            extra={
                "method": request.method,
                "requestId": request.id,
                "durationMs": duration,
            },
        )
        return result

    # -- output -----------------------------------------------------------
    def _write(self, message: Any) -> None:
        try:
            line = json.dumps(
                message,
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            )
        except (TypeError, ValueError) as exc:
            logger.exception("response is not JSON serializable")
            fallback = error_response(
                extract_id(message) if isinstance(message, dict) else None,
                RpcError(
                    INTERNAL_ERROR,
                    "INTERNAL_ERROR",
                    {"detail": f"响应无法序列化：{exc}"},
                ),
            )
            line = json.dumps(fallback, ensure_ascii=False, separators=(",", ":"))
        try:
            with self._write_lock:
                self._write_line(line)
        except (OSError, ValueError) as exc:
            # The host closed stdout (shutdown/crash); stop reading rather
            # than letting every worker log the same broken pipe.
            logger.warning("stdout write failed", extra={"detail": str(exc)})
            self._stopping.set()

    def emit_event(self, event_type: str, payload: dict[str, Any] | None = None) -> None:
        """Send a JSON-RPC notification; safe from any worker thread."""
        body = {"type": event_type, "ts": utc_now(), **(payload or {})}
        self._write(notification("event", body))


def _internal_error(exc: Exception) -> RpcError:
    # Details (exception text, absolute paths, traceback) stay in the log; the
    # client gets one stable token so a bug cannot leak the user's filesystem.
    logger.exception("unhandled rpc exception", exc_info=exc)
    return RpcError(
        INTERNAL_ERROR,
        "INTERNAL_ERROR",
        {
            "code": "E_INTERNAL",
            "stage": "internal",
            "message": "内部错误",
            "detail": None,
        },
    )


def _parse_error(message: str) -> RpcError:
    return RpcError(PARSE_ERROR, "PARSE_ERROR", {"detail": message})
