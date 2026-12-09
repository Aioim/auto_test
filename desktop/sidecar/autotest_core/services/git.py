"""Read-only Git facts for a project.

This is intentionally a small subset of `git status`: the client already gets
a generated Git snapshot for the bundled view, and the sidecar only needs to
answer "what changed since that snapshot?" without a full porcelain parser.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..log import get_logger

logger = get_logger("git")

_CREATE_NO_WINDOW = 0x0800_0000
MAX_FILES = 5000


def _git(root: Path, args: list[str], *, timeout: float = 10.0) -> tuple[int, str, str]:
    """Run one read-only git command.

    Two Windows hazards are avoided deliberately:

    * ``stdin`` is ``DEVNULL``. The sidecar's own stdin is the JSON-RPC pipe and
      the server loop parks in ``readline`` on it; a git child that inherits
      that pipe blocks until the host closes it (Git for Windows waits on the
      inherited stdin handle), which stalls ``project.open`` forever.
    * stdout/stderr go to temporary files, not pipes. ``git`` is a shim that
      spawns a grandchild, and ``subprocess.run`` only kills the direct child on
      timeout; the surviving grandchild keeps a pipe's write end open, so
      ``communicate`` waits for EOF forever. Files have no such join.
    """
    kwargs: dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = _CREATE_NO_WINDOW
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat"}
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        try:
            process = subprocess.Popen(
                ["git", "-C", str(root), *args],
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
                env=env,
                **kwargs,
            )
        except OSError as exc:
            return 127, "", str(exc)
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(process)
            return 124, "", f"git {args[0] if args else ''} 超时（> {timeout:g}s）"
        stdout.seek(0)
        stderr.seek(0)
        return (
            process.returncode,
            stdout.read().decode("utf-8", errors="replace"),
            stderr.read().decode("utf-8", errors="replace"),
        )


def _kill_tree(process: subprocess.Popen[bytes]) -> None:
    """Stop git and its shim children; a plain ``kill`` can leave them behind."""
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        process.kill()


def _first_line(text: str) -> str:
    return text.strip().splitlines()[0] if text.strip() else ""


def _parse_porcelain(raw: str) -> tuple[list[dict[str, Any]], bool]:
    """Parse ``git status --porcelain=v1 -z``.

    With ``-z`` a rename is emitted as ``XY new\\0old\\0``; consuming the extra
    token is what keeps every following entry aligned.
    """
    tokens = raw.split("\0")
    files: list[dict[str, Any]] = []
    index = 0
    truncated = False
    while index < len(tokens):
        entry = tokens[index]
        index += 1
        if len(entry) < 4:
            continue
        code = entry[:2]
        path = entry[3:]
        record: dict[str, Any] = {
            "path": path.replace("\\", "/"),
            "index": code[0],
            "worktree": code[1],
            "status": _status_label(code),
        }
        if code[0] in ("R", "C") and index < len(tokens):
            record["origPath"] = tokens[index].replace("\\", "/")
            index += 1
        files.append(record)
        if len(files) >= MAX_FILES:
            truncated = True
            break
    return files, truncated


def _status_label(code: str) -> str:
    if code == "??":
        return "untracked"
    if "U" in code or code in ("AA", "DD"):
        return "conflicted"
    if code[0] not in (" ", "?"):
        return "staged"
    return "modified"


def _counts(files: list[dict[str, Any]]) -> dict[str, int]:
    counts = {"staged": 0, "modified": 0, "untracked": 0, "conflicted": 0}
    for file in files:
        label = file["status"]
        if label in counts:
            counts[label] += 1
    return counts


def status(root: Path) -> dict[str, Any]:
    """Collect branch, HEAD, ahead/behind and working-tree entries."""
    code, out, err = _git(root, ["rev-parse", "--show-toplevel"])
    if code != 0:
        return {
            "available": False,
            "root": None,
            "reason": _first_line(err) or "不是 Git 仓库",
            "generatedAt": _now(),
        }
    repo_root = Path(_first_line(out)).resolve()

    branch_code, branch_out, _ = _git(repo_root, ["rev-parse", "--abbrev-ref", "HEAD"])
    branch = _first_line(branch_out) if branch_code == 0 else "HEAD"
    head_code, head_out, _ = _git(repo_root, ["rev-parse", "HEAD"])
    head = _first_line(head_out) if head_code == 0 else ""
    short_code, short_out, _ = _git(repo_root, ["rev-parse", "--short", "HEAD"])
    short = _first_line(short_out) if short_code == 0 else head[:7]

    upstream_code, upstream_out, _ = _git(
        repo_root, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"]
    )
    upstream = _first_line(upstream_out) if upstream_code == 0 else ""
    ahead = behind = 0
    if upstream:
        count_code, count_out, _ = _git(repo_root, ["rev-list", "--left-right", "--count", f"HEAD...{upstream}"])
        if count_code == 0:
            parts = _first_line(count_out).split()
            if len(parts) == 2:
                ahead, behind = int(parts[0]), int(parts[1])

    status_code, status_out, status_err = _git(repo_root, ["status", "--porcelain=v1", "-z"])
    if status_code != 0:
        return {
            "available": False,
            "root": str(repo_root),
            "reason": _first_line(status_err) or "git status 失败",
            "generatedAt": _now(),
        }
    files, truncated = _parse_porcelain(status_out)
    result = {
        "available": True,
        "root": str(repo_root),
        "branch": branch,
        "head": head,
        "headShort": short,
        "upstream": upstream or None,
        "ahead": ahead,
        "behind": behind,
        "dirty": bool(files),
        "files": files,
        "truncated": truncated,
        "counts": _counts(files),
        "generatedAt": _now(),
    }
    logger.info(
        "git status collected",
        extra={"root": str(repo_root), "files": len(files), "branch": branch},
    )
    return result


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def is_repo(path: Path) -> bool:
    code, _, _ = _git(path, ["rev-parse", "--is-inside-work-tree"])
    return code == 0
