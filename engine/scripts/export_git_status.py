#!/usr/bin/env python3
"""导出前端 Git 状态快照：本地 Git → desktop/src/features/git/data/git-index.ts

为什么需要它
------------
用例管理页与测试数据页都需要回答"这条资产提交了吗 / 合入默认分支了吗"。
Git 是唯一事实来源；页面不保存第二份状态，只消费本脚本生成的只读快照。

粒度
----
以**文件**为粒度：同一个文件里的多条用例、多个 YAML group 共享该文件的状态。
"合入"= 文件内容已出现在远端默认分支；PR 评审状态需要 Git Provider API，本脚本不表达。

用法
----
    cd engine
    .venv\\Scripts\\python scripts/export_git_status.py

参数
----
``--repo``            仓库根，默认脚本上两级。
``--out``             输出 TS 文件，默认 desktop/src/features/git/data/git-index.ts。
``--case-root``       用例目录，默认 engine/tests。
``--data-root``       数据目录，默认 engine/test_data/test_cases。
``--history-limit``   每个文件保留的提交数，默认 10。
``--strict``          不是 Git 仓库 / Git 不可用时返回非 0（默认写入兜底快照并返回 0）。

产物
----
``desktop/src/features/git/data/git-index.ts``（生成文件，勿手改）。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
ENGINE_ROOT = REPO_ROOT / "engine"
DEFAULT_OUT = REPO_ROOT / "desktop/src/features/git/data/git-index.ts"
DEFAULT_CASE_ROOT = ENGINE_ROOT / "tests"
DEFAULT_DATA_ROOT = ENGINE_ROOT / "test_data/test_cases"

REGEN_COMMAND = "cd engine && .venv\\Scripts\\python scripts/export_git_status.py"

#: git log 的字段分隔符；%s（subject）里出现 \x1f 的概率可以忽略。
_LOG_FIELD = "%H%x1f%h%x1f%an%x1f%aI%x1f%s"
_LOG_RECORD = f"{_LOG_FIELD}%x1e"


class GitError(RuntimeError):
    """git 命令失败；调用方决定是兜底还是退出。"""


@dataclass
class StatusEntry:
    """`git status --porcelain=v2` 的一条记录。"""

    xy: str
    kind: str
    orig_path: str | None = None


@dataclass
class RepoStatus:
    """`git status --porcelain=v2 --branch` 的解析结果。"""

    branch: str = ""
    oid: str = ""
    upstream: str | None = None
    ahead: int = 0
    behind: int = 0
    entries: dict[str, StatusEntry] = field(default_factory=dict)


@dataclass
class Commit:
    """一个提交的展示字段；不包含邮箱，避免快照里出现不必要的个人信息。"""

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
    """执行 git；返回原始 bytes，路径由调用方按 -z 解析。"""
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=False,
    )


def _text(proc: subprocess.CompletedProcess[bytes]) -> str:
    return proc.stdout.decode("utf-8", "replace")


def _error(proc: subprocess.CompletedProcess[bytes]) -> str:
    message = proc.stderr.decode("utf-8", "replace").strip()
    return message or f"git 退出码 {proc.returncode}"


def _git(repo: Path, args: list[str], *, check: bool = True) -> str:
    proc = _run(repo, args)
    if check and proc.returncode != 0:
        raise GitError(_error(proc))
    return _text(proc)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _sanitize_url(url: str) -> str:
    """去掉 URL 里的 userinfo（token），保留可读的仓库地址。"""
    return re.sub(r"://[^/@]+@", "://", url.strip())


def _repo_root(repo: Path) -> Path:
    proc = _run(repo, ["rev-parse", "--show-toplevel"])
    if proc.returncode != 0:
        raise GitError(_error(proc))
    return Path(_text(proc).strip()).resolve()


def _asset_files(repo: Path, case_root: Path, data_root: Path) -> list[str]:
    """用例文件 + 数据文件；返回仓库相对路径（含 engine/ 前缀）。"""
    files: set[Path] = set()
    if case_root.exists():
        files.update(path for path in case_root.rglob("test_*.py") if path.is_file())
    if data_root.exists():
        files.update(path for path in data_root.rglob("*.yaml") if path.is_file())

    relative: list[str] = []
    for path in files:
        try:
            relative.append(path.resolve().relative_to(repo).as_posix())
        except ValueError:
            # 不在仓库内的文件不进入 Git 快照；页面会显示"未收录"。
            continue
    return sorted(relative)


def _rel_dir(repo: Path, path: Path) -> str | None:
    try:
        return path.resolve().relative_to(repo).as_posix()
    except ValueError:
        return None


def _pathspecs(repo: Path, paths: list[Path]) -> list[str]:
    specs = [spec for spec in (_rel_dir(repo, path) for path in paths) if spec]
    return specs or ["."]


def _tree_asset_paths(
    tree: dict[str, str],
    case_dir: str | None,
    data_dir: str | None,
) -> set[str]:
    """HEAD 里已删除、但仍在版本库中的用例/数据文件也要有状态。"""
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
    """解析 ``git status --porcelain=v2 --branch -z``。"""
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
    """``git ls-tree -r`` → {path: blob_sha}。rev 不存在时返回空。"""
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
    """索引里跟踪的文件（含已暂存的新文件）。"""
    proc = _run(repo, ["ls-files", "-z", "--", *pathspecs])
    if proc.returncode != 0:
        return set()
    return {record.decode("utf-8", "replace") for record in proc.stdout.split(b"\0") if record}


def _remote_ref(repo: Path) -> str | None:
    """远端默认分支；没有远端就返回 None，绝不把本地 main 当已合入。"""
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


def _short_sha(repo: Path, sha: str) -> str:
    if not sha:
        return ""
    proc = _run(repo, ["rev-parse", "--short", sha])
    return _text(proc).strip() if proc.returncode == 0 else sha[:7]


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
        [
            "log",
            f"-n{limit}",
            "--follow",
            f"--format={_LOG_RECORD}",
            rev,
            "--",
            path,
        ],
    )
    if proc.returncode != 0:
        return []
    return _parse_commits(_text(proc))


def _last_commit(repo: Path, rev: str, path: str) -> Commit | None:
    if not rev:
        return None
    proc = _run(
        repo,
        ["log", "-1", f"--format={_LOG_RECORD}", rev, "--", path],
    )
    if proc.returncode != 0:
        return None
    commits = _parse_commits(_text(proc))
    return commits[0] if commits else None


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
    """把 Git 状态映射成页面使用的单一 lifecycle。

    优先级：不可用 > 冲突 > 忽略 > 已删除 > 未跟踪 > 已暂存 > 有改动 >
    已合入 > 待合并。``merged`` 是独立布尔值，不参与这里的互斥判定。
    """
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

    dirty = bool(_git(repo, ["status", "--porcelain"], check=False).strip())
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


def _head_commit(repo: Path) -> Commit | None:
    proc = _run(repo, ["log", "-1", f"--format={_LOG_RECORD}"])
    if proc.returncode != 0:
        return None
    commits = _parse_commits(_text(proc))
    return commits[0] if commits else None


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


def collect(
    repo: Path,
    case_root: Path,
    data_root: Path,
    history_limit: int = 10,
) -> dict[str, Any]:
    """读取 Git 并返回可序列化的 GitIndex。"""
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

    files: dict[str, Any] = {}
    for path in sorted(assets):
        entry = status.entries.get(path)
        xy = entry.xy if entry else ".."
        head_blob = head_tree.get(path)
        remote_blob = remote_tree.get(path)
        head_exists = path in head_tree
        exists = (root / path).exists()
        # 已删除的文件不再算“当前已合入”；它由 deleted 单独表达。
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
        history = _history(root, "HEAD", path, history_limit)
        remote_commit = _last_commit(root, remote_ref, path) if remote_ref and remote_blob else None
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


def _render(index: dict[str, Any]) -> str:
    lines = [
        "// 由 engine/scripts/export_git_status.py 生成，请勿手改。",
        f"// 重新生成：{REGEN_COMMAND}",
        "",
        'import type { GitIndex } from "../types"',
        "",
        "export const GIT_INDEX: GitIndex = {",
        f"  repo: {json.dumps(index['repo'], ensure_ascii=False)},",
        "  files: {",
    ]
    for path, state in index["files"].items():
        lines.append(f"    {json.dumps(path, ensure_ascii=False)}: {json.dumps(state, ensure_ascii=False)},")
    lines.extend(["  },", "}", ""])
    return "\n".join(lines)


def _summary(index: dict[str, Any]) -> str:
    repo = index["repo"]
    files = list(index["files"].values())
    merged = sum(1 for state in files if state["merged"])
    committed = sum(1 for state in files if state["lifecycle"] == "committed")
    unsubmitted = sum(
        1 for state in files if state["lifecycle"] in {"staged", "modified", "untracked", "deleted", "conflict"}
    )
    ignored = sum(1 for state in files if state["lifecycle"] == "ignored")
    return (
        f"repo={repo['name']} branch={repo['branch']} ahead={repo['ahead']} behind={repo['behind']} "
        f"files={len(files)} merged={merged} committed={committed} "
        f"unsubmitted={unsubmitted} ignored={ignored}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导出 Git 状态快照到前端")
    parser.add_argument("--repo", type=Path, default=REPO_ROOT)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--case-root", type=Path, default=DEFAULT_CASE_ROOT)
    parser.add_argument("--data-root", type=Path, default=DEFAULT_DATA_ROOT)
    parser.add_argument("--history-limit", type=int, default=10)
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args(argv)

    index = collect(
        args.repo,
        args.case_root,
        args.data_root,
        history_limit=max(0, args.history_limit),
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(_render(index), encoding="utf-8")
    print(_summary(index))
    print(f"写入 {args.out}")

    if args.strict and not index["repo"]["available"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
