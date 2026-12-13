"""Read-only Git facts for a project.

This is intentionally a small subset of `git status`: the client already gets
a generated Git snapshot for the bundled view, and the sidecar only needs to
answer "what changed since that snapshot?" without a full porcelain parser.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..log import get_logger
from .engine import worker_env

logger = get_logger("git")

_CREATE_NO_WINDOW = 0x0800_0000
MAX_FILES = 5000
#: Repository config can run programs (fsmonitor/hooks); a project is user data,
#: so read-only queries disable both.
_GIT_CONFIG = ("-c", "core.fsmonitor=false", "-c", "core.hooksPath=", "-c", "core.pager=cat")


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
    env = worker_env()
    env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_PAGER": "cat",
            "GIT_OPTIONAL_LOCKS": "0",
        }
    )
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        try:
            process = subprocess.Popen(
                ["git", "-C", str(root), *_GIT_CONFIG, *args],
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


#: Priority when the host cap cuts the list: a tracked modification matters more
#: than a generated/untracked file, which matters more than an ignored one.
_STATUS_PRIORITY = {
    "conflicted": 0,
    "staged": 0,
    "modified": 0,
    "untracked": 1,
    "ignored": 2,
}


def _parse_porcelain_v2(raw: str) -> tuple[list[dict[str, Any]], bool]:
    """Parse ``git status --porcelain=v2 --branch -z``.

    One record per token; rename/copy entries (``2``) carry the original path in
    the following token. Branch/ahead/behind headers arrive in the same output,
    so one git process replaces the previous seven.

    When the ``MAX_FILES`` cap cuts the list, tracked changes are kept first:
    a pnpm/npm store with thousands of untracked files used to consume the whole
    budget and hide every real modification.
    """
    tokens = raw.split("\0")
    files: list[dict[str, Any]] = []
    index = 0
    while index < len(tokens):
        entry = tokens[index]
        index += 1
        if not entry:
            continue
        if entry.startswith("# "):
            continue
        if entry.startswith("1 "):
            parts = entry.split(" ", 8)
            if len(parts) != 9:
                continue
            code, path = parts[1], parts[8]
        elif entry.startswith("2 "):
            parts = entry.split(" ", 9)
            if len(parts) != 10:
                continue
            code, path = parts[1], parts[9]
            index += 1  # original path token
        elif entry.startswith("u "):
            parts = entry.split(" ", 10)
            if len(parts) != 11:
                continue
            code, path = parts[1], parts[10]
        elif entry.startswith("? "):
            code, path = "??", entry[2:]
        elif entry.startswith("! "):
            code, path = "!!", entry[2:]
        else:
            continue
        files.append(
            {
                "path": path.replace("\\", "/"),
                "index": code[0],
                "worktree": code[1],
                "status": _status_label(code),
            }
        )
    truncated = len(files) > MAX_FILES
    if truncated:
        files = sorted(
            files,
            key=lambda item: _STATUS_PRIORITY.get(str(item["status"]), 1),
        )[:MAX_FILES]
    return files, truncated


def _status_headers(raw: str) -> dict[str, str]:
    headers: dict[str, str] = {}
    for token in raw.split("\0"):
        if not token.startswith("# "):
            continue
        parts = token[2:].split(" ", 1)
        if len(parts) == 2:
            headers[parts[0]] = parts[1].strip()
    return headers


def _status_label(code: str) -> str:
    # porcelain=v2 uses "." for "unchanged" (v1 used a space).
    if code == "??":
        return "untracked"
    if code == "!!":
        return "ignored"
    if "U" in code or code in ("AA", "DD"):
        return "conflicted"
    if code[0] not in (".", " ", "?"):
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
    """Collect branch, HEAD, ahead/behind and working-tree entries.

    One ``git status --porcelain=v2 --branch -z`` call covers everything: the
    previous implementation spawned seven git processes per open (100-300ms on
    Windows) just to read a branch name and an ahead/behind count.
    """
    code, out, err = _git(root, ["rev-parse", "--show-toplevel"])
    if code != 0:
        return {
            "available": False,
            "root": None,
            "reason": _first_line(err) or "不是 Git 仓库",
            "generatedAt": _now(),
        }
    repo_root = Path(_first_line(out)).resolve()

    status_code, status_out, status_err = _git(
        repo_root,
        [
            "status",
            "--porcelain=v2",
            "--branch",
            "-z",
            "--untracked-files=all",
            "--ignored=matching",
        ],
    )
    if status_code != 0:
        return {
            "available": False,
            "root": str(repo_root),
            "reason": _first_line(status_err) or "git status 失败",
            "generatedAt": _now(),
        }

    headers = _status_headers(status_out)
    head = headers.get("branch.oid", "")
    if head in ("(initial)", "(unknown)"):
        head = ""
    branch = headers.get("branch.head", "")
    if branch in ("(detached)", "(unknown)"):
        branch = "HEAD"
    upstream = headers.get("branch.upstream", "")
    ahead = behind = 0
    ab = headers.get("branch.ab", "")
    match = re.match(r"\+(\d+) -(\d+)", ab)
    if match:
        ahead, behind = int(match.group(1)), int(match.group(2))

    files, truncated = _parse_porcelain_v2(status_out)
    result = {
        "available": True,
        "root": str(repo_root),
        "branch": branch or "unknown",
        "head": head,
        "headShort": head[:7] if head else "",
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


def diff(root: Path, path: str | None = None, *, max_bytes: int = 512 * 1024) -> dict[str, Any]:
    """Unified diff of the working tree, optionally limited to one path.

    ``path`` is repo-root relative (the caller resolves project paths). An empty
    patch for an untracked file is reported honestly via ``tracked: false``
    instead of pretending there is no change.
    """
    status = status_of(root)
    if not status.get("available"):
        return {"available": False, "reason": status.get("reason"), "patch": "", "truncated": False}
    repo_root = Path(str(status.get("root"))).resolve()
    args = ["diff", "--no-color", "--no-ext-diff", "--no-textconv", "--unified=3", "--"]
    if path:
        args.append(path)
    code, out, err = _git(repo_root, args)
    if code not in (0, 1):
        return {
            "available": False,
            "reason": _first_line(err) or "git diff 失败",
            "patch": "",
            "truncated": False,
        }
    patch = out
    truncated = len(patch.encode("utf-8", errors="replace")) > max_bytes
    if truncated:
        patch = patch.encode("utf-8", errors="replace")[:max_bytes].decode("utf-8", errors="replace")
    tracked = bool(patch) or _is_tracked(repo_root, path)
    return {
        "available": True,
        "root": str(repo_root),
        "path": path,
        "patch": patch,
        "tracked": tracked,
        "truncated": truncated,
    }


def status_of(root: Path) -> dict[str, Any]:
    """Alias kept for callers that only need availability/root facts."""
    return status(root)


def _is_tracked(repo_root: Path, path: str | None) -> bool:
    if not path:
        return True
    code, out, _ = _git(repo_root, ["ls-files", "--error-unmatch", "--", path])
    return code == 0 and bool(out.strip())


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def is_repo(path: Path) -> bool:
    code, _, _ = _git(path, ["rev-parse", "--is-inside-work-tree"])
    return code == 0
