"""Git semantic provider: one workspace unit with per-file Git state.

Git is the source of truth; the page never keeps a second copy. The sidecar
recomputes this unit when ``.git`` metadata or any tracked asset changes, and
replaces the whole (small) map atomically.
"""

from __future__ import annotations

import contextlib
import re
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .model import Unit, make_unit

LOG_FIELD = "%H%x1f%h%x1f%an%x1f%aI%x1f%s"
LOG_RECORD = f"{LOG_FIELD}%x1e"
BATCH_LOG_RECORD = f"%x1e{LOG_FIELD}"

DEFAULT_HISTORY_LIMIT = 10

#: A single batched log pass stops here; remaining paths fall back to one
#: ``git log --follow`` each. Only pathological repositories reach the cap.
MAX_BATCH_COMMITS = 20_000
BATCH_CHUNK = 1 << 16


class GitError(RuntimeError):
    """A git command failed; the caller decides whether to degrade."""


@dataclass
class StatusEntry:
    """One ``git status --porcelain=v2`` record."""

    xy: str
    kind: str
    orig_path: str | None = None


@dataclass
class RepoStatus:
    branch: str = ""
    oid: str = ""
    upstream: str | None = None
    ahead: int = 0
    behind: int = 0
    entries: dict[str, StatusEntry] = field(default_factory=dict)


@dataclass
class Commit:
    sha: str
    short: str
    author: str
    at: str
    subject: str

    def as_dict(self) -> dict[str, str]:
        return {
            "sha": self.sha,
            "short": self.short,
            "author": self.author,
            "at": self.at,
            "subject": self.subject,
        }


def _run(repo: Path, args: list[str]) -> subprocess.CompletedProcess[bytes]:
    command = ["git", "-C", str(repo), *args]
    try:
        return subprocess.run(command, capture_output=True, check=False)
    except FileNotFoundError as exc:
        # A machine without Git is a normal desktop case: degrade to an
        # ``available: false`` git unit instead of failing the whole worker.
        return subprocess.CompletedProcess(
            command,
            127,
            b"",
            f"找不到 git 可执行文件：{exc}".encode("utf-8", "replace"),
        )
    except OSError as exc:
        return subprocess.CompletedProcess(
            command,
            127,
            b"",
            f"git 无法执行：{exc}".encode("utf-8", "replace"),
        )


def _text(proc: subprocess.CompletedProcess[bytes]) -> str:
    return proc.stdout.decode("utf-8", "replace")


def _error(proc: subprocess.CompletedProcess[bytes]) -> str:
    message = proc.stderr.decode("utf-8", "replace").strip()
    return message or f"git 退出码 {proc.returncode}"


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _sanitize_url(url: str) -> str:
    return re.sub(r"://[^/@]+@", "://", url.strip())


def _repo_root(repo: Path) -> Path:
    proc = _run(repo, ["rev-parse", "--show-toplevel"])
    if proc.returncode != 0:
        raise GitError(_error(proc))
    return Path(_text(proc).strip()).resolve()


def _asset_files(repo: Path, case_root: Path, data_root: Path) -> list[str]:
    files: set[Path] = set()
    if case_root.exists():
        files.update(path for path in case_root.rglob("test_*.py") if path.is_file())
    if data_root.exists():
        files.update(path for path in data_root.rglob("*.yaml") if path.is_file())

    relative: list[str] = []
    for path in files:
        try:
            relative.append(path.resolve().relative_to(repo).as_posix())
        except (OSError, ValueError):
            continue
    return sorted(relative)


def _rel_dir(repo: Path, path: Path) -> str | None:
    try:
        return path.resolve().relative_to(repo).as_posix()
    except (OSError, ValueError):
        return None


def _pathspecs(repo: Path, paths: list[Path]) -> list[str]:
    specs = [spec for spec in (_rel_dir(repo, path) for path in paths) if spec]
    return specs or ["."]


def _tree_asset_paths(
    tree: dict[str, str],
    case_dir: str | None,
    data_dir: str | None,
) -> set[str]:
    paths: set[str] = set()
    for path in tree:
        name = path.rsplit("/", 1)[-1]
        if case_dir and path.startswith(f"{case_dir}/"):
            if name.startswith("test_") and name.endswith(".py"):
                paths.add(path)
        elif data_dir and path.startswith(f"{data_dir}/") and name.endswith(".yaml"):
            paths.add(path)
    return paths


def _parse_status(raw: bytes) -> RepoStatus:
    records = [record.decode("utf-8", "replace") for record in raw.split(b"\0") if record]
    status = RepoStatus()
    index = 0
    while index < len(records):
        record = records[index]
        index += 1

        if record.startswith("# branch.oid "):
            status.oid = record[len("# branch.oid ") :]
        elif record.startswith("# branch.head "):
            status.branch = record[len("# branch.head ") :]
        elif record.startswith("# branch.upstream "):
            status.upstream = record[len("# branch.upstream ") :]
        elif record.startswith("# branch.ab "):
            match = re.match(r"\+(\d+) -(\d+)", record[len("# branch.ab ") :])
            if match:
                status.ahead = int(match.group(1))
                status.behind = int(match.group(2))
        elif record.startswith("1 "):
            parts = record.split(" ", 8)
            if len(parts) == 9:
                status.entries[parts[8]] = StatusEntry(xy=parts[1], kind="1")
        elif record.startswith("2 "):
            parts = record.split(" ", 9)
            if len(parts) == 10:
                orig = records[index] if index < len(records) else None
                index += 1
                status.entries[parts[9]] = StatusEntry(xy=parts[1], kind="2", orig_path=orig)
        elif record.startswith("u "):
            parts = record.split(" ", 10)
            if len(parts) == 11:
                status.entries[parts[10]] = StatusEntry(xy=parts[1], kind="u")
        elif record.startswith("? "):
            status.entries[record[2:]] = StatusEntry(xy="??", kind="?")
        elif record.startswith("! "):
            status.entries[record[2:]] = StatusEntry(xy="!!", kind="!")

    return status


def _tree(repo: Path, rev: str, pathspecs: list[str]) -> dict[str, str]:
    if not rev:
        return {}
    proc = _run(repo, ["ls-tree", "-r", "-z", rev, "--", *pathspecs])
    if proc.returncode != 0:
        return {}

    tree: dict[str, str] = {}
    for record in proc.stdout.split(b"\0"):
        if not record:
            continue
        text = record.decode("utf-8", "replace")
        if "\t" not in text:
            continue
        meta, path = text.split("\t", 1)
        fields = meta.split()
        if len(fields) >= 3:
            tree[path] = fields[2]
    return tree


def _tracked(repo: Path, pathspecs: list[str]) -> set[str]:
    proc = _run(repo, ["ls-files", "-z", "--", *pathspecs])
    if proc.returncode != 0:
        return set()
    return {record.decode("utf-8", "replace") for record in proc.stdout.split(b"\0") if record}


def _remote_ref(repo: Path) -> str | None:
    proc = _run(repo, ["symbolic-ref", "-q", "refs/remotes/origin/HEAD"])
    if proc.returncode == 0:
        ref = _text(proc).strip()
        if ref:
            return ref

    for candidate in ("refs/remotes/origin/main", "refs/remotes/origin/master"):
        proc = _run(repo, ["rev-parse", "--verify", "-q", candidate])
        if proc.returncode == 0:
            return candidate

    proc = _run(repo, ["for-each-ref", "--format=%(refname)", "refs/remotes"])
    refs = [line.strip() for line in _text(proc).splitlines() if line.strip()]
    for ref in refs:
        if ref.endswith("/main") or ref.endswith("/master"):
            return ref
    return refs[0] if refs else None


def _parse_commits(raw: str) -> list[Commit]:
    commits: list[Commit] = []
    for record in raw.split("\x1e"):
        record = record.strip()
        if not record:
            continue
        parts = record.split("\x1f")
        if len(parts) != 5:
            continue
        sha, short, author, at, subject = parts
        commits.append(
            Commit(
                sha=sha.strip(),
                short=short.strip(),
                author=author.strip(),
                at=at.strip(),
                subject=subject.strip(),
            )
        )
    return commits


def _history(repo: Path, rev: str, path: str, limit: int) -> list[Commit]:
    if not rev:
        return []
    proc = _run(
        repo,
        ["log", f"-n{limit}", "--follow", f"--format={LOG_RECORD}", rev, "--", path],
    )
    if proc.returncode != 0:
        return []
    return _parse_commits(_text(proc))


def _commit_from_header(header: str) -> Commit | None:
    parts = header.lstrip("\x1e").split("\x1f")
    if len(parts) != 5:
        return None
    sha, short, author, at, subject = parts
    return Commit(
        sha=sha.strip(),
        short=short.strip(),
        author=author.strip(),
        at=at.strip(),
        subject=subject.strip(),
    )


def _path_chunks(
    paths: list[str],
    *,
    max_paths: int = 200,
    max_chars: int = 24_000,
) -> Iterable[list[str]]:
    """Split paths so one git command stays below the Windows argv limit."""
    chunk: list[str] = []
    size = 0
    for path in paths:
        cost = len(path) + 1
        if chunk and (len(chunk) >= max_paths or size + cost > max_chars):
            yield chunk
            chunk = []
            size = 0
        chunk.append(path)
        size += cost
    if chunk:
        yield chunk


def _history_index(
    repo: Path,
    rev: str,
    paths: list[str],
    limit: int,
) -> dict[str, list[Commit]]:
    """Collect per-file histories with a few ``git log`` processes.

    ``git log --follow`` only accepts one path, so the previous implementation
    spawned two processes per asset file (thousands for a large suite). A
    streaming ``--name-only`` pass produces the recent-commit list for every
    path in a chunk and stops as soon as each one has ``limit`` entries.
    """
    if not rev or not paths or limit <= 0:
        return {}
    index: dict[str, list[Commit]] = {}
    for chunk in _path_chunks(paths):
        for path, history in _history_batch(repo, rev, chunk, limit).items():
            index[path] = history
    return index


def _history_batch(
    repo: Path,
    rev: str,
    paths: list[str],
    limit: int,
) -> dict[str, list[Commit]]:
    """One streaming log pass over one path chunk."""
    index: dict[str, list[Commit]] = {}
    remaining = set(paths)
    wanted = set(paths)
    command = [
        "git",
        "-C",
        str(repo),
        "log",
        "-z",
        f"--format={BATCH_LOG_RECORD}",
        "--name-only",
        rev,
        "--",
        *paths,
    ]
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        # Git disappeared between ``_repo_root`` and this batch (or the
        # executable is not spawnable); the caller degrades to no history.
        return {}
    assert process.stdout is not None
    current: Commit | None = None
    commits = 0
    buffer = b""
    try:
        while remaining and commits < MAX_BATCH_COMMITS:
            chunk = process.stdout.read(BATCH_CHUNK)
            if not chunk:
                break
            buffer += chunk
            tokens = buffer.split(b"\0")
            buffer = tokens.pop()
            for token in tokens:
                if not token:
                    continue
                if token.startswith(b"\x1e"):
                    current = _commit_from_header(token.decode("utf-8", "replace"))
                    commits += 1
                    continue
                if current is None:
                    continue
                path = token.removeprefix(b"\n").decode("utf-8", "replace")
                if path not in wanted:
                    continue
                history = index.setdefault(path, [])
                if len(history) >= limit:
                    continue
                history.append(current)
                if len(history) >= limit:
                    remaining.discard(path)
    finally:
        if process.poll() is None:
            process.terminate()
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=5)
        if process.stdout is not None:
            process.stdout.close()

    if remaining and commits >= MAX_BATCH_COMMITS:
        # Extremely long history: keep the exact ``--follow`` semantics for the
        # few paths the batch did not resolve.
        for path in remaining:
            history = index.setdefault(path, [])
            if len(history) < limit:
                history.extend(_history(repo, rev, path, limit - len(history)))

    for path, history in index.items():
        index[path] = history[:limit]
    return index


def derive_lifecycle(
    *,
    available: bool = True,
    tracked: bool,
    head_exists: bool,
    exists: bool,
    ignored: bool,
    conflict: bool,
    xy: str,
    merged: bool,
) -> str:
    if not available:
        return "unavailable"
    if conflict:
        return "conflict"
    if ignored:
        return "ignored"
    if head_exists and not exists:
        return "deleted"
    if not tracked:
        return "untracked"
    if xy and len(xy) > 0 and xy[0] not in ".?":
        return "staged"
    if xy and len(xy) > 1 and xy[1] not in ".?":
        return "modified"
    if merged:
        return "merged"
    if head_exists:
        return "committed"
    return "missing"


def _is_conflict(entry: StatusEntry | None) -> bool:
    if entry is None:
        return False
    if entry.kind == "u":
        return True
    return entry.xy in {"DD", "AA"} or "U" in entry.xy


def _head_commit(repo: Path) -> Commit | None:
    proc = _run(repo, ["log", "-1", f"--format={LOG_RECORD}"])
    if proc.returncode != 0:
        return None
    commits = _parse_commits(_text(proc))
    return commits[0] if commits else None


def _repo_meta(
    repo: Path,
    status: RepoStatus,
    remote_ref: str | None,
) -> dict[str, Any]:
    head = _head_commit(repo)
    head_merged = False
    if remote_ref:
        proc = _run(repo, ["merge-base", "--is-ancestor", "HEAD", remote_ref])
        head_merged = proc.returncode == 0

    # Reuse the status pass already scoped to the asset pathspecs. The old
    # full-repository ``git status --porcelain`` was a second worktree scan on
    # every Git recompute; ``dirty`` is now "assets may have uncommitted work",
    # which is what the asset panel shows.
    dirty = any(entry.kind != "!" for entry in status.entries.values())
    url = None
    proc = _run(repo, ["remote", "get-url", "origin"])
    if proc.returncode == 0:
        candidate = _text(proc).strip()
        url = _sanitize_url(candidate) if candidate else None

    version = None
    proc = _run(repo, ["--version"])
    if proc.returncode == 0:
        version = _text(proc).strip().removeprefix("git version ")

    branch = status.branch or "unknown"
    detached = branch == "(detached)"
    return {
        "available": True,
        "error": None,
        "name": repo.name,
        "url": url,
        "branch": "detached" if detached else branch,
        "detached": detached,
        "head": head.as_dict() if head else None,
        "upstream": status.upstream,
        "ahead": status.ahead,
        "behind": status.behind,
        "remoteRef": remote_ref,
        "remoteBranch": remote_ref.split("/")[-1] if remote_ref else None,
        "headMerged": head_merged,
        "dirty": dirty,
        "generatedAt": _now(),
        "gitVersion": version,
    }


def _unavailable(repo: Path, error: str) -> dict[str, Any]:
    return {
        "repo": {
            "available": False,
            "error": error,
            "name": repo.name,
            "url": None,
            "branch": "unknown",
            "detached": False,
            "head": None,
            "upstream": None,
            "ahead": 0,
            "behind": 0,
            "remoteRef": None,
            "remoteBranch": None,
            "headMerged": False,
            "dirty": False,
            "generatedAt": _now(),
            "gitVersion": None,
        },
        "files": {},
    }


def _status(repo: Path, pathspecs: list[str]) -> RepoStatus | None:
    proc = _run(
        repo,
        [
            "status",
            "--porcelain=v2",
            "--branch",
            "-z",
            "--untracked-files=all",
            "--ignored=matching",
            "--",
            *pathspecs,
        ],
    )
    if proc.returncode != 0:
        return None
    return _parse_status(proc.stdout)


def collect(
    repo: Path,
    case_root: Path,
    data_root: Path,
    history_limit: int = DEFAULT_HISTORY_LIMIT,
) -> dict[str, Any]:
    """Read Git and return ``{repo, files}`` (the workspace unit payload)."""
    repo = repo.resolve()
    try:
        root = _repo_root(repo)
    except GitError as exc:
        return _unavailable(repo, str(exc))

    pathspecs = _pathspecs(root, [case_root, data_root])
    status = _status(root, pathspecs)
    if status is None:
        return _unavailable(root, "git status 执行失败（不是 Git 仓库或 Git 不可用）")

    case_dir = _rel_dir(root, case_root)
    data_dir = _rel_dir(root, data_root)
    head_tree = _tree(root, "HEAD", pathspecs)
    remote_ref = _remote_ref(root)
    remote_tree = _tree(root, remote_ref, pathspecs) if remote_ref else {}
    tracked = _tracked(root, pathspecs)

    assets = set(_asset_files(root, case_root, data_root))
    assets.update(_tree_asset_paths(head_tree, case_dir, data_dir))
    ordered = sorted(assets)
    # New/untracked files have no history; keeping them in ``remaining`` made
    # the streaming log walk the entire repository history (up to the 20k
    # commit cap) without ever resolving them.
    tracked_or_head = [path for path in ordered if path in head_tree or path in tracked]
    head_index = _history_index(root, "HEAD", tracked_or_head, history_limit)
    remote_paths = [path for path in ordered if remote_tree.get(path)]
    remote_index = _history_index(root, remote_ref or "", remote_paths, 1)

    files: dict[str, Any] = {}
    for path in ordered:
        entry = status.entries.get(path)
        xy = entry.xy if entry else ".."
        head_blob = head_tree.get(path)
        remote_blob = remote_tree.get(path)
        head_exists = path in head_tree
        exists = (root / path).exists()
        merged = bool(exists and head_blob and remote_blob and head_blob == remote_blob)
        ignored = entry is not None and entry.kind == "!"
        conflict = _is_conflict(entry)
        lifecycle = derive_lifecycle(
            tracked=path in tracked or head_exists,
            head_exists=head_exists,
            exists=exists,
            ignored=ignored,
            conflict=conflict,
            xy=xy,
            merged=merged,
        )
        history = head_index.get(path, [])
        remote_history = remote_index.get(path) or []
        remote_commit = remote_history[0] if remote_history else None
        files[path] = {
            "path": path,
            "lifecycle": lifecycle,
            "tracked": path in tracked or head_exists,
            "merged": merged,
            "dirty": lifecycle in {"staged", "modified", "deleted", "conflict"},
            "staged": lifecycle == "staged",
            "status": xy,
            "head": history[0].as_dict() if history else None,
            "remote": remote_commit.as_dict() if remote_commit else None,
            "history": [commit.as_dict() for commit in history],
        }

    return {
        "repo": _repo_meta(root, status, remote_ref),
        "files": dict(sorted(files.items())),
    }


def compute(
    engine_root: Path,
    repo_root: Path,
    *,
    history_limit: int = DEFAULT_HISTORY_LIMIT,
) -> Unit:
    """Build the ``$git`` unit."""
    payload = collect(
        repo_root,
        engine_root / "tests",
        engine_root / "test_data" / "test_cases",
        history_limit=max(0, history_limit),
    )
    inputs = [
        ".git/HEAD",
        ".git/index",
        ".git/packed-refs",
        ".git/refs",
        "engine/tests",
        "engine/test_data/test_cases",
    ]
    return make_unit("git", "$git", payload, inputs=inputs)


__all__ = ["GitError", "collect", "compute", "derive_lifecycle"]
