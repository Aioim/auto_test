"""Process helpers shared by the sidecar services.

Engine *discovery* does not live here: an engine is a registered package with a
manifest (see :mod:`autotest_core.engines`). What remains are the questions
every engine subprocess shares:

* what environment may a project-owned process inherit?
* how do we probe a version string?
* how do we kill a whole process tree on Windows without leaking children?
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from .atomic import open_temp_file

#: Avoid a console window flashing in a packaged Tauri app.
_CREATE_NO_WINDOW = 0x0800_0000


def _terminate_tree(process: subprocess.Popen[Any]) -> None:
    """Kill the script and any pytest/playwright children it started."""
    if sys.platform == "win32":
        with contextlib.suppress(OSError):
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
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


def _temp_output(engine_root: Path) -> Path:
    """Create a scratch file, preferring the engine's ignored ``.tmp``.

    Uses the sidecar's bounded temp creation instead of ``tempfile.mkstemp``:
    a denied directory must raise immediately, not spin through ``os.TMP_MAX``
    retries (see :mod:`autotest_core.services.atomic`).
    """
    prefs: list[Path] = [engine_root / ".tmp", Path(tempfile.gettempdir())]
    last: OSError | None = None
    for directory in prefs:
        try:
            directory.mkdir(parents=True, exist_ok=True)
            fd, raw_path = open_temp_file(
                directory, prefix="autotest-sidecar-", suffix=".json"
            )
        except OSError as exc:
            last = exc
            continue
        os.close(fd)
        return raw_path
    assert last is not None
    raise last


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
