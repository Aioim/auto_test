"""Cross-platform process helpers for the command runner."""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
from typing import Any

__all__ = ["popen_group_kwargs", "terminate_tree"]


def popen_group_kwargs() -> dict[str, Any]:
    """Start the child in its own group so cancel can reap the whole tree."""
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    return {"start_new_session": True}


def terminate_tree(process: subprocess.Popen[Any], *, timeout: float = 3.0) -> None:
    """Terminate a process and its children; never raises."""
    if process.poll() is not None:
        return
    if os.name == "nt":
        _terminate_windows_tree(process, timeout=timeout)
        return
    # ``killpg``/``getpgid`` are POSIX-only; looking them up dynamically keeps
    # this module importable on Windows stubs (where the branch is unreachable).
    killpg = getattr(os, "killpg", None)
    getpgid = getattr(os, "getpgid", None)
    try:
        if killpg is not None and getpgid is not None:
            killpg(getpgid(process.pid), signal.SIGTERM)
        else:
            process.terminate()
    except (OSError, ProcessLookupError):
        # The process may already be gone; the wait below is the real check.
        with contextlib.suppress(OSError):
            process.terminate()
    _wait_or_kill(process, timeout=timeout)


def _terminate_windows_tree(process: subprocess.Popen[Any], *, timeout: float) -> None:
    # ``taskkill`` unavailable or the PID already gone: the wait below handles it.
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(process.pid)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=timeout,
        )
    _wait_or_kill(process, timeout=timeout)


def _wait_or_kill(process: subprocess.Popen[Any], *, timeout: float) -> None:
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=timeout)
        return
    with contextlib.suppress(OSError):
        process.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=timeout)
