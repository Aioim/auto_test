"""Engine discovery and script execution.

The sidecar is a thin process wrapper: all pytest/YAML/Git logic stays in
``engine/scripts/*.py``. This module only answers three questions:

* where is the engine root for a project?
* which Python should run it?
* how do we run one script safely, with a timeout and without leaking process
  trees on Windows?
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..errors import ScriptFailure
from ..log import get_logger

logger = get_logger("engine")

SEMANTIC_WORKER = "scripts/semantic_worker.py"

#: Avoid a console window flashing in a packaged Tauri app.
_CREATE_NO_WINDOW = 0x0800_0000


@dataclass(frozen=True)
class EngineLayout:
    project_root: Path
    engine_root: Path
    python: str

    @property
    def scripts_dir(self) -> Path:
        return self.engine_root / "scripts"

    def script(self, relative: str) -> Path:
        return self.engine_root / relative

    def has_script(self, relative: str) -> bool:
        return self.script(relative).is_file()

    def info(self) -> dict[str, Any]:
        return {
            "projectRoot": str(self.project_root),
            "engineRoot": str(self.engine_root),
            "python": self.python,
            "scripts": {
                "semanticWorker": self.has_script(SEMANTIC_WORKER),
            },
        }


def _is_engine_candidate(path: Path) -> bool:
    if not path.is_dir():
        return False
    if not (path / "pyproject.toml").is_file():
        return False
    return (path / "tests").is_dir() or (path / SEMANTIC_WORKER).is_file()


def detect_layout(
    project_root: Path,
    *,
    explicit_engine: Path | None = None,
    python: str | None = None,
) -> tuple[EngineLayout | None, list[str]]:
    """Find the engine root under/next to ``project_root``.

    Returns ``(layout | None, warnings)``. A missing engine is not fatal: the
    project page should still open, with a clear warning and a disabled run
    action.
    """
    warnings: list[str] = []
    project_root = project_root.resolve()

    candidates: list[Path] = []
    if explicit_engine is not None:
        candidates.append(explicit_engine.expanduser().resolve())
    if env_root := os.environ.get("AUTOTEST_ENGINE_ROOT"):
        candidates.append(Path(env_root).expanduser().resolve())
    candidates.extend([project_root / "engine", project_root])

    seen: set[Path] = set()
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        if _is_engine_candidate(candidate):
            return EngineLayout(project_root, candidate, _resolve_python(candidate, python)), warnings

    warnings.append(f"未在 {project_root} 找到 engine（需要 pyproject.toml + tests/ 或 scripts/）")
    return None, warnings


def _resolve_python(engine_root: Path, explicit: str | None) -> str:
    if explicit:
        return explicit
    if env := os.environ.get("AUTOTEST_PYTHON"):
        if Path(env).expanduser().is_file():
            return str(Path(env).expanduser().resolve())
        # Still honour an explicit command name (e.g. "python3" on PATH).
        return env
    venv = engine_root / ".venv/Scripts/python.exe" if sys.platform == "win32" else engine_root / ".venv/bin/python"
    if venv.is_file():
        return str(venv)
    return sys.executable


def _tail(text: str, limit: int = 4000) -> str:
    text = text.strip()
    return text if len(text) <= limit else "…" + text[-limit:]


def _terminate_tree(process: subprocess.Popen[Any]) -> None:
    """Kill the script and any pytest/playwright children it started."""
    if sys.platform == "win32":
        with contextlib.suppress(OSError):
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=_CREATE_NO_WINDOW,
                check=False,
            )
    elif os.name == "posix":
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(os.getpgid(process.pid), 15)
    with contextlib.suppress(OSError):
        process.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=5)


#: Environment variables a project-owned process may inherit. The desktop app
#: can be launched from a shell holding GITHUB_TOKEN/AWS_* credentials; pytest
#: collection and engine scripts do not need them. Everything AUTOTEST_*,
#: PYTHON* and GIT_* is still forwarded because those configure the runtime.
_SAFE_ENV_NAMES = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "SHELL",
        "LANG",
        "LANGUAGE",
        "TZ",
        "TERM",
        "TMP",
        "TEMP",
        "TMPDIR",
        "VIRTUAL_ENV",
        "CONDA_PREFIX",
        # Windows process/runtime basics.
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "COMMONPROGRAMFILES",
        "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE",
        "OS",
        "USERNAME",
        "USERDOMAIN",
        "CI",
        # Test-runtime configuration (proxies, browser binaries, Allure).
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "ALL_PROXY",
        "REQUESTS_CA_BUNDLE",
        "CURL_CA_BUNDLE",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
    }
)
_SAFE_ENV_PREFIXES = (
    "AUTOTEST_",
    "PYTHON",
    "GIT_",
    "PLAYWRIGHT_",
    "ALLURE_",
    "LC_",
)


def worker_env() -> dict[str, str]:
    """Build the environment for pytest/engine subprocesses.

    This is intentionally a whitelist, not ``os.environ.copy()``: opening a
    project must not hand every shell secret to that project's code.
    """
    env: dict[str, str] = {}
    for key, value in os.environ.items():
        upper = key.upper()
        if upper in _SAFE_ENV_NAMES or upper.startswith(_SAFE_ENV_PREFIXES):
            env[key] = value
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def _temp_output(layout: EngineLayout) -> Path:
    """Create the script output file, preferring the engine's ignored .tmp."""
    prefs = [layout.engine_root / ".tmp", None]
    for directory in prefs:
        try:
            if directory is not None:
                directory.mkdir(parents=True, exist_ok=True)
            fd, raw_path = tempfile.mkstemp(
                prefix="autotest-sidecar-",
                suffix=".json",
                dir=str(directory) if directory is not None else None,
            )
        except OSError:
            continue
        os.close(fd)
        return Path(raw_path)
    # Both candidates failed; let mkstemp raise the real error.
    fd, raw_path = tempfile.mkstemp(prefix="autotest-sidecar-", suffix=".json")
    os.close(fd)
    return Path(raw_path)


def run_semantic_worker(
    layout: EngineLayout,
    request: dict[str, Any],
    *,
    timeout: float,
    cancel: threading.Event | None = None,
    on_process: Callable[[subprocess.Popen[bytes] | None], None] | None = None,
) -> dict[str, Any]:
    """Run one semantic request and return the parsed response object.

    The request/response go through temporary JSON files instead of argv: a
    changed-file batch can contain dozens of long paths, and Windows argv has a
    hard size limit. Both files live in the engine's ignored ``.tmp``.
    """
    script = layout.script(SEMANTIC_WORKER)
    if not script.is_file():
        raise ScriptFailure(
            "E_NO_PROVIDER",
            "resolve",
            "engine 缺少语义 worker",
            str(script),
        )

    try:
        out_path = _temp_output(layout)
    except OSError as exc:
        raise ScriptFailure("E_IO", "spawn", "无法创建语义输出文件", str(exc)) from exc
    request_path = out_path.with_suffix(".request.json")
    log_path = out_path.with_suffix(".log")
    started = time.monotonic()

    if cancel is not None and cancel.is_set():
        raise ScriptFailure("E_CANCELLED", "spawn", "语义扫描已取消", None)
    env = worker_env()
    kwargs: dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = _CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True

    try:
        request_path.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
        with log_path.open("wb") as log:
            process = subprocess.Popen(
                [
                    str(layout.python),
                    str(script),
                    "--request",
                    str(request_path),
                    "--out",
                    str(out_path),
                ],
                cwd=str(layout.engine_root),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=env,
                **kwargs,
            )
            if on_process is not None:
                on_process(process)
            try:
                deadline = time.monotonic() + timeout
                cancelled = False
                while True:
                    if cancel is not None and cancel.is_set():
                        cancelled = True
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    try:
                        process.wait(timeout=min(0.2, remaining))
                        break
                    except subprocess.TimeoutExpired:
                        continue
                if cancelled:
                    _terminate_tree(process)
                    raise ScriptFailure("E_CANCELLED", "collect", "语义扫描已取消", None)
                if process.poll() is None:
                    _terminate_tree(process)
                    tail = _tail(log_path.read_text(encoding="utf-8", errors="replace"))
                    raise ScriptFailure(
                        "E_TIMEOUT",
                        "collect",
                        f"语义扫描超时（> {timeout:g}s）",
                        tail or None,
                    ) from None
            finally:
                if on_process is not None:
                    on_process(None)

        try:
            raw = out_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ScriptFailure("E_IO", "parse", "读取语义输出失败", str(exc)) from exc
        if not raw.strip():
            detail = _tail(log_path.read_text(encoding="utf-8", errors="replace")) or None
            raise ScriptFailure(
                "E_IO" if process.returncode else "E_PARSE",
                "collect" if process.returncode else "parse",
                f"语义 worker 没有输出（exit {process.returncode}）",
                detail,
            )
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ScriptFailure("E_PARSE", "parse", "语义输出不是合法 JSON", str(exc)) from exc
        if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
            error = payload["error"]
            raise ScriptFailure(
                str(error.get("code") or "E_IO"),
                str(error.get("stage") or "collect"),
                str(error.get("message") or "语义 worker 失败"),
                error.get("detail") if isinstance(error.get("detail"), str) else None,
            )
        if process.returncode not in (0, None):
            raise ScriptFailure("E_IO", "collect", f"语义 worker 退出码 {process.returncode}", None)
        if not isinstance(payload, dict):
            raise ScriptFailure("E_SCHEMA", "validate", "语义输出应是 JSON 对象", None)
        logger.info(
            "semantic worker finished",
            extra={
                "durationMs": int((time.monotonic() - started) * 1000),
                "units": len(payload.get("units") or []),
            },
        )
        return payload
    finally:
        for path in (request_path, out_path, log_path):
            with contextlib.suppress(OSError):
                path.unlink()


def run_version(command: list[str], *, timeout: float = 5.0) -> tuple[bool, str]:
    """Best-effort version probe used by ``doctor``."""
    kwargs: dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = _CREATE_NO_WINDOW
    try:
        completed = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            **kwargs,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    output = (completed.stdout or "").strip().splitlines()
    return completed.returncode == 0, output[0] if output else ""
