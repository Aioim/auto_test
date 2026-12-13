"""Client for the analyzer NDJSON protocol.

One :class:`AnalyzerProcess` owns exactly one child process (one
``project × engine`` instance, per design doc 6.1). Requests are serialized by
the caller; the client itself supports concurrent calls, matching responses by
JSON-RPC id, and delivers ``analyze.batch`` notifications to a per-analysis
callback so streaming analysis does not need a second connection.

The client is transport-only: it validates the *handshake* (protocol major,
feature intersection) but leaves unit payload validation to
:mod:`autotest_core.analysis.units`, so a malformed unit is rejected by the
same code path that a future streaming batch uses.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO, cast

from ..errors import RpcError
from ..log import get_logger
from ..protocol.frames import (
    FrameError,
    FrameReader,
    FrameWriter,
    encode_frame,
    line_preview,
    request_frame,
)
from ..protocol.version import (
    HOST_FEATURES,
    Negotiated,
    ProtocolVersion,
    negotiate,
    parse_features,
)

__all__ = [
    "AnalyzerError",
    "AnalyzerProcess",
    "AnalyzerProtocolError",
    "AnalyzerTimeout",
    "HelloInfo",
]

#: Per-method default timeouts (seconds), design doc 6.3.
DEFAULT_TIMEOUTS: Mapping[str, float] = {
    "hello": 20.0,
    "analyze": 120.0,
    "rows": 30.0,
    "validate": 10.0,
    "doctor": 30.0,
    "shutdown": 5.0,
}


class AnalyzerError(RuntimeError):
    """Base class for analyzer transport failures."""

    code = "E_ENGINE_CRASH"

    def __init__(self, message: str, *, detail: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail


class AnalyzerTimeout(AnalyzerError):
    code = "E_ENGINE_TIMEOUT"


class AnalyzerCrash(AnalyzerError):
    code = "E_ENGINE_CRASH"


class AnalyzerProtocolError(AnalyzerError):
    code = "E_ENGINE_PROTOCOL"


@dataclass(frozen=True)
class HelloInfo:
    engine_id: str
    engine_version: str
    capabilities: tuple[str, ...]
    negotiated: Negotiated
    limits: Mapping[str, Any] = field(default_factory=dict)

    @property
    def features(self) -> tuple[str, ...]:
        return self.negotiated.features

    @property
    def version(self) -> ProtocolVersion:
        return self.negotiated.version

    def has(self, capability: str) -> bool:
        return capability in self.capabilities


@dataclass
class _Pending:
    event: threading.Event = field(default_factory=threading.Event)
    result: Any = None
    error: AnalyzerError | None = None
    #: Streaming ``analyze``: the first response is an ack, not the result.
    expect_done: bool = False
    ack: Any = None


class AnalyzerProcess:
    """Spawn, talk to, and stop one analyzer process."""

    def __init__(
        self,
        command: Sequence[str],
        *,
        cwd: str | Path | None = None,
        env: Mapping[str, str] | None = None,
        on_log: Callable[[str], None] | None = None,
        stderr_lines: int = 200,
    ) -> None:
        self.command = tuple(command)
        self.cwd = str(cwd) if cwd is not None else None
        self.env = dict(env) if env is not None else None
        self._on_log = on_log
        self._stderr: deque[str] = deque(maxlen=stderr_lines)
        self._process: subprocess.Popen[bytes] | None = None
        self._stdin: BinaryIO | None = None
        self._writer: FrameWriter | None = None
        self._reader_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._pending: dict[int, _Pending] = {}
        self._pending_lock = threading.Lock()
        self._next_id = 0
        self._closed = threading.Event()
        self._notification_handler: Callable[[str, Any], None] | None = None
        self._batch_handlers: dict[str, Callable[[dict[str, Any]], None]] = {}
        self._hello: HelloInfo | None = None

    # -- lifecycle --------------------------------------------------------
    def start(self) -> HelloInfo:
        """Spawn the adapter and perform ``hello``."""
        if self._process is not None:
            raise RuntimeError("analyzer already started")
        if not self.command:
            raise ValueError("analyzer command is empty")
        kwargs: dict[str, Any] = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "cwd": self.cwd,
            "env": self.env,
            "bufsize": -1,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True
        try:
            process = subprocess.Popen(list(self.command), **kwargs)
        except OSError as error:
            raise AnalyzerCrash(
                f"无法启动 analyzer：{error}",
                detail=str(error),
            ) from error
        self._process = process
        self._stdin = cast(BinaryIO, process.stdin)
        assert process.stdout is not None
        assert process.stderr is not None
        self._writer = FrameWriter(self._stdin)
        self._reader_thread = threading.Thread(
            target=self._read_loop,
            args=(process.stdout,),
            name="analyzer-stdout",
            daemon=True,
        )
        self._stderr_thread = threading.Thread(
            target=self._stderr_loop,
            args=(process.stderr,),
            name="analyzer-stderr",
            daemon=True,
        )
        self._reader_thread.start()
        self._stderr_thread.start()
        try:
            hello = self.hello()
        except Exception:
            self._closed.set()
            self._terminate()
            self._join_threads()
            raise
        self._hello = hello
        return hello

    def hello(self, timeout: float | None = None) -> HelloInfo:
        from ..protocol.version import hello_params

        result = self.request("hello", hello_params(), timeout=timeout)
        return self._parse_hello(result)

    def _parse_hello(self, result: Any) -> HelloInfo:
        if not isinstance(result, Mapping):
            raise AnalyzerProtocolError("hello 响应必须是对象")
        try:
            protocol = ProtocolVersion.from_wire(
                result.get("protocol"), field="hello.protocol"
            )
            negotiated = negotiate(
                ProtocolVersion(2, 1),
                protocol,
                host_features=HOST_FEATURES,
                adapter_features=parse_features(result.get("features", [])),
            )
        except RpcError as error:
            detail = error.data.get("detail") if isinstance(error.data, dict) else None
            raise AnalyzerProtocolError(
                error.message if hasattr(error, "message") else str(error),
                detail=detail,
            ) from error
        engine = result.get("engine")
        if not isinstance(engine, Mapping):
            raise AnalyzerProtocolError("hello.engine 必须是对象")
        engine_id = engine.get("id")
        if not isinstance(engine_id, str) or not engine_id:
            raise AnalyzerProtocolError("hello.engine.id 必须是非空字符串")
        engine_version = engine.get("version", "")
        if engine_version is None:
            engine_version = ""
        if not isinstance(engine_version, str):
            raise AnalyzerProtocolError("hello.engine.version 必须是字符串")
        capabilities = result.get("capabilities", [])
        if not isinstance(capabilities, list) or not all(
            isinstance(item, str) for item in capabilities
        ):
            raise AnalyzerProtocolError("hello.capabilities 必须是字符串数组")
        limits = result.get("limits", {})
        if limits is None:
            limits = {}
        if not isinstance(limits, Mapping):
            raise AnalyzerProtocolError("hello.limits 必须是对象")
        return HelloInfo(
            engine_id=engine_id,
            engine_version=engine_version,
            capabilities=tuple(capabilities),
            negotiated=negotiated,
            limits=dict(limits),
        )

    @property
    def hello_info(self) -> HelloInfo | None:
        return self._hello

    def set_notification_handler(
        self,
        handler: Callable[[str, Any], None] | None,
    ) -> None:
        """Receive non-batch notifications (``run.log`` / ``run.finished``)."""
        self._notification_handler = handler

    @property
    def alive(self) -> bool:
        return self._process is not None and self._process.poll() is None

    @property
    def stderr_tail(self) -> list[str]:
        return list(self._stderr)

    def close(self, *, grace: float = 3.0) -> None:
        """Ask for shutdown, then terminate the process tree."""
        process = self._process
        if process is None:
            return
        if self.alive and self._writer is not None:
            # Shutdown is best effort; the tree is terminated below regardless.
            with contextlib.suppress(Exception):
                self.request("shutdown", {}, timeout=grace)
        self._closed.set()
        self._terminate()
        self._join_threads()
        if self._stdin is not None:
            with contextlib.suppress(OSError, ValueError):
                self._stdin.close()
        # The reader threads are done, so the pipe objects can be released;
        # leaving them open leaked a file handle per analyzer restart.
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                with contextlib.suppress(OSError, ValueError):
                    stream.close()
        self._process = None
        self._stdin = None
        self._writer = None

    def _terminate(self) -> None:
        process = self._process
        if process is None or process.poll() is not None:
            return
        from ..execution.platform import terminate_tree

        terminate_tree(process, timeout=2)

    def _join_threads(self) -> None:
        for thread in (self._reader_thread, self._stderr_thread):
            if thread is not None and thread.is_alive():
                thread.join(timeout=1)
        self._reader_thread = None
        self._stderr_thread = None

    # -- requests ---------------------------------------------------------
    def request(
        self,
        method: str,
        params: Any = None,
        *,
        timeout: float | None = None,
        expect_done: bool = False,
    ) -> Any:
        if self._process is None or self._writer is None:
            raise AnalyzerCrash("analyzer 尚未启动")
        if self._closed.is_set():
            raise AnalyzerCrash("analyzer 已关闭")
        effective = timeout if timeout is not None else DEFAULT_TIMEOUTS.get(method, 30.0)
        with self._pending_lock:
            self._next_id += 1
            request_id = self._next_id
            pending = _Pending(expect_done=expect_done)
            self._pending[request_id] = pending
        try:
            self._writer.write(request_frame(request_id, method, params))
        except FrameError as error:
            self._fail_pending(request_id, AnalyzerProtocolError(error.message, detail=error.detail))
            self._pending.pop(request_id, None)
            raise AnalyzerProtocolError(error.message, detail=error.detail) from error
        except OSError as error:
            self._fail_pending(request_id, AnalyzerCrash("写入 analyzer 失败", detail=str(error)))
            self._pending.pop(request_id, None)
            raise AnalyzerCrash("写入 analyzer 失败", detail=str(error)) from error
        if not pending.event.wait(effective):
            with self._pending_lock:
                self._pending.pop(request_id, None)
            raise AnalyzerTimeout(
                f"analyzer 方法 {method} 超时",
                detail=f"timeout={effective}s",
            )
        if pending.error is not None:
            raise pending.error
        return pending.result

    def notify(
        self,
        method: str,
        params: Any = None,
        *,
        on_notification: Callable[[str, Any], None] | None = None,
    ) -> None:
        """Send a notification; used by tests and (later) cancel."""
        if self._writer is None:
            raise AnalyzerCrash("analyzer 尚未启动")
        from ..protocol.frames import notification_frame

        self._writer.write(notification_frame(method, params))

    # -- analyzer methods -------------------------------------------------
    def analyze(
        self,
        *,
        analysis_id: str,
        mode: str = "all",
        files: Sequence[str] = (),
        hashes: Mapping[str, str] | None = None,
        roots: Sequence[Mapping[str, Any]] = (),
        options: Mapping[str, Any] | None = None,
        stream: bool = False,
        timeout: float | None = None,
        on_batch: Callable[[dict[str, Any]], None] | None = None,
    ) -> Any:
        """Call ``analyze``; with ``stream`` the ack result is returned and
        batch notifications are delivered to ``on_batch`` until the final
        response arrives."""
        if mode not in ("all", "files"):
            raise ValueError(f"unknown analyze mode: {mode}")
        payload: dict[str, Any] = {
            "analysisId": analysis_id,
            "stream": bool(stream),
            "mode": mode,
            "files": list(files),
            "hashes": dict(hashes or {}),
            "roots": [dict(root) for root in roots],
            "options": dict(options or {}),
        }
        if on_batch is not None:
            self._batch_handlers[analysis_id] = on_batch
        try:
            return self.request(
                "analyze",
                payload,
                timeout=timeout
                if timeout is not None
                else self._analyze_timeout(),
                expect_done=stream,
            )
        finally:
            self._batch_handlers.pop(analysis_id, None)

    def _analyze_timeout(self) -> float:
        if self._hello is None:
            return DEFAULT_TIMEOUTS["analyze"]
        value = self._hello.limits.get("maxAnalyzeMs")
        if isinstance(value, (int, float)) and value > 0:
            return float(value) / 1000.0
        return DEFAULT_TIMEOUTS["analyze"]

    def rows(
        self,
        groups: Sequence[Mapping[str, Any]],
        *,
        timeout: float | None = None,
    ) -> Any:
        return self.request(
            "rows",
            {"groups": [dict(group) for group in groups]},
            timeout=timeout,
        )

    def validate(
        self,
        files: Sequence[Mapping[str, str]],
        *,
        level: str = "syntax",
        timeout: float | None = None,
    ) -> Any:
        return self.request(
            "validate",
            {"files": [dict(item) for item in files], "level": level},
            timeout=timeout,
        )

    def doctor(self, *, timeout: float | None = None) -> Any:
        return self.request("doctor", {}, timeout=timeout)

    # -- reader / stderr --------------------------------------------------
    def _read_loop(self, stream: BinaryIO) -> None:
        reader = FrameReader(stream, on_noise=self._log_noise)
        try:
            while not self._closed.is_set():
                frame = reader.read()
                if frame is None:
                    break
                self._dispatch(frame)
        except FrameError as error:
            # 原始行已经写进 detail：没有它，日志里只剩「Expecting value」，
            # 没人能判断是哪个库在往 stdout 打东西。
            get_logger("analysis").error(
                "analyzer 协议错误",
                extra={"detail": error.detail},
            )
            self._fail_all(
                AnalyzerProtocolError(
                    f"analyzer 协议错误：{error.message}",
                    detail=error.detail,
                )
            )
        except Exception as error:  # noqa: BLE001 - reader must not die silently
            self._fail_all(AnalyzerCrash("读取 analyzer 输出失败", detail=str(error)))
        finally:
            if not self._closed.is_set():
                self._fail_all(
                    AnalyzerCrash(
                        "analyzer 提前退出",
                        detail=self._exit_detail(),
                    )
                )

    def _log_noise(self, line: str) -> None:
        """用户代码往 fd 1 打的行：跳过，但必须留证据（它会刷屏，所以截断）。"""
        get_logger("analysis").warning(
            "analyzer stdout 混入非协议行（已跳过）",
            extra={"line": line_preview(line)},
        )

    def _dispatch(self, frame: dict[str, Any]) -> None:
        if "id" in frame and ("result" in frame or "error" in frame):
            self._resolve(frame)
            return
        method = frame.get("method")
        if not isinstance(method, str):
            return
        params = frame.get("params")
        if method == "analyze.batch":
            if isinstance(params, dict):
                analysis_id = params.get("analysisId")
                if isinstance(analysis_id, str):
                    batch_handler = self._batch_handlers.get(analysis_id)
                    if batch_handler is not None:
                        # A bad batch must not kill the reader thread.
                        with contextlib.suppress(Exception):
                            batch_handler(params)
            return
        notification_handler = self._notification_handler
        if notification_handler is not None:
            with contextlib.suppress(Exception):
                notification_handler(method, params)

    def _resolve(self, frame: dict[str, Any]) -> None:
        request_id = frame.get("id")
        if not isinstance(request_id, int):
            return
        with self._pending_lock:
            pending = self._pending.get(request_id)
        if pending is None:
            return
        if "error" in frame:
            with self._pending_lock:
                self._pending.pop(request_id, None)
            error = frame.get("error")
            code = error.get("code") if isinstance(error, dict) else None
            message = error.get("message") if isinstance(error, dict) else str(error)
            data = error.get("data") if isinstance(error, dict) else None
            pending.error = AnalyzerProtocolError(
                f"适配器错误：{message}",
                detail=f"code={code} data={data}" if data is not None else f"code={code}",
            )
            pending.event.set()
            return
        result = frame.get("result")
        if pending.expect_done and isinstance(result, Mapping):
            if result.get("done") is True or "units" in result:
                with self._pending_lock:
                    self._pending.pop(request_id, None)
                pending.result = result
                pending.event.set()
                return
            analysis_id = result.get("analysisId")
            if not isinstance(analysis_id, str) or not analysis_id:
                with self._pending_lock:
                    self._pending.pop(request_id, None)
                pending.error = AnalyzerProtocolError(
                    "流式确认响应缺少 analysisId"
                )
                pending.event.set()
                return
            # Keep the pending request alive: batches follow, then the final
            # response with the same id (design doc 6.4).
            pending.ack = result
            return
        with self._pending_lock:
            self._pending.pop(request_id, None)
        pending.result = result
        pending.event.set()

    def _fail_pending(self, request_id: int, error: AnalyzerError) -> None:
        with self._pending_lock:
            pending = self._pending.pop(request_id, None)
        if pending is not None:
            pending.error = error
            pending.event.set()

    def _fail_all(self, error: AnalyzerError) -> None:
        with self._pending_lock:
            pending = list(self._pending.values())
            self._pending.clear()
        for item in pending:
            item.error = error
            item.event.set()

    def _stderr_loop(self, stream: BinaryIO) -> None:
        try:
            for raw in iter(stream.readline, b""):
                try:
                    line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                except Exception:  # noqa: BLE001, S112
                    continue
                self._stderr.append(line)
                if self._on_log is not None:
                    with contextlib.suppress(Exception):
                        self._on_log(line)
        except (OSError, ValueError):
            return

    def _exit_detail(self) -> str:
        process = self._process
        if process is None:
            return "no process"
        code = process.poll()
        tail = " | ".join(self.stderr_tail[-3:])
        return f"exit={code} stderr={tail}" if tail else f"exit={code}"


def encode_for_test(frame: Any) -> bytes:
    """Small helper used by conformance fixtures/tests."""
    return encode_frame(frame)


def default_python_command(script: str | Path) -> list[str]:
    return [sys.executable, str(script)]


def wait_for(predicate: Callable[[], bool], *, timeout: float = 5.0, interval: float = 0.02) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()
