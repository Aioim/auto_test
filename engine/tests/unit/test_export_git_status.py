"""export_git_status.py 的解析、状态判定与临时仓库集成测试。"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts import export_git_status as egs


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env.update(
        GIT_AUTHOR_NAME="Test",
        GIT_AUTHOR_EMAIL="test@example.com",
        GIT_COMMITTER_NAME="Test",
        GIT_COMMITTER_EMAIL="test@example.com",
    )
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env=env,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    if shutil.which("git") is None:
        pytest.skip("git 不可用")

    root = tmp_path / "repo"
    root.mkdir()
    assert _git(root, "init", "-q").returncode == 0
    assert _git(root, "config", "user.name", "Test").returncode == 0
    assert _git(root, "config", "user.email", "test@example.com").returncode == 0
    (root / "engine/tests").mkdir(parents=True)
    (root / "engine/test_data/test_cases/login").mkdir(parents=True)
    (root / "engine/tests/test_a.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")
    (root / "engine/tests/conftest.py").write_text("", encoding="utf-8")
    (root / "engine/test_data/test_cases/a.yaml").write_text("group:\n  - id: one\n", encoding="utf-8")
    (root / "engine/test_data/test_cases/login/b.yaml").write_text("group:\n  - id: two\n", encoding="utf-8")
    return root


def _collect(repo: Path) -> dict:
    return egs.collect(
        repo,
        repo / "engine/tests",
        repo / "engine/test_data/test_cases",
    )


def test_parse_status_v2() -> None:
    raw = (
        b"# branch.oid abc123\0"
        b"# branch.head main\0"
        b"# branch.upstream origin/main\0"
        b"# branch.ab +2 -1\0"
        b"1 .M N... 100644 100644 100644 aaa bbb engine/tests/test_a.py\0"
        b"2 R. N... 100644 100644 100644 aaa bbb R100 engine/tests/test_new.py\0"
        b"engine/tests/test_old.py\0"
        b"? engine/tests/test_b.py\0"
        b"! engine/test_data/test_cases/ignored.yaml\0"
        b"u UU N... 100644 100644 100644 100644 aaa bbb ccc engine/tests/test_conflict.py\0"
    )
    status = egs._parse_status(raw)

    assert status.branch == "main"
    assert status.oid == "abc123"
    assert status.upstream == "origin/main"
    assert (status.ahead, status.behind) == (2, 1)
    assert status.entries["engine/tests/test_a.py"].xy == ".M"
    assert status.entries["engine/tests/test_new.py"].kind == "2"
    assert status.entries["engine/tests/test_new.py"].orig_path == "engine/tests/test_old.py"
    assert status.entries["engine/tests/test_b.py"].kind == "?"
    assert status.entries["engine/test_data/test_cases/ignored.yaml"].kind == "!"
    assert status.entries["engine/tests/test_conflict.py"].kind == "u"


def _lifecycle(
    *,
    tracked: bool = True,
    head_exists: bool = True,
    exists: bool = True,
    ignored: bool = False,
    conflict: bool = False,
    xy: str = "..",
    merged: bool = False,
    available: bool = True,
) -> str:
    return egs.derive_lifecycle(
        available=available,
        tracked=tracked,
        head_exists=head_exists,
        exists=exists,
        ignored=ignored,
        conflict=conflict,
        xy=xy,
        merged=merged,
    )


def test_derive_lifecycle_table() -> None:
    assert _lifecycle(available=False) == "unavailable"
    assert _lifecycle(conflict=True) == "conflict"
    assert _lifecycle(ignored=True) == "ignored"
    assert _lifecycle(exists=False) == "deleted"
    assert _lifecycle(tracked=False) == "untracked"
    assert _lifecycle(xy="A.") == "staged"
    assert _lifecycle(xy=".M") == "modified"
    assert _lifecycle(merged=True) == "merged"
    assert _lifecycle() == "committed"
    # merged 是独立事实：改了工作区仍然算已合入，但主状态是 modified。
    assert _lifecycle(xy=".M", merged=True) == "modified"


def test_collect_untracked_staged_modified_committed(repo: Path) -> None:
    index = _collect(repo)
    assert index["repo"]["available"] is True
    assert set(index["files"]) == {
        "engine/test_data/test_cases/a.yaml",
        "engine/test_data/test_cases/login/b.yaml",
        "engine/tests/test_a.py",
    }
    # conftest.py 不是 test_*.py，不进入用例资产；但仍会被 git status 看到。
    assert index["files"]["engine/tests/test_a.py"]["lifecycle"] == "untracked"
    assert index["files"]["engine/tests/test_a.py"]["merged"] is False
    assert index["files"]["engine/tests/test_a.py"]["head"] is None

    assert _git(repo, "add", ".").returncode == 0
    staged = _collect(repo)
    assert staged["files"]["engine/tests/test_a.py"]["lifecycle"] == "staged"
    assert staged["files"]["engine/tests/test_a.py"]["staged"] is True

    assert _git(repo, "commit", "-qm", "add assets").returncode == 0
    committed = _collect(repo)
    assert committed["files"]["engine/tests/test_a.py"]["lifecycle"] == "committed"
    assert committed["files"]["engine/tests/test_a.py"]["merged"] is False
    assert committed["files"]["engine/tests/test_a.py"]["head"]["subject"] == "add assets"

    # 没有远端时不能把本地 main 当已合入。
    assert committed["repo"]["remoteRef"] is None


def test_collect_merged_and_modified(repo: Path) -> None:
    assert _git(repo, "add", ".").returncode == 0
    assert _git(repo, "commit", "-qm", "add assets").returncode == 0
    assert _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD").returncode == 0
    assert (
        _git(
            repo,
            "symbolic-ref",
            "refs/remotes/origin/HEAD",
            "refs/remotes/origin/main",
        ).returncode
        == 0
    )

    merged = _collect(repo)
    assert merged["repo"]["remoteRef"] == "refs/remotes/origin/main"
    assert merged["repo"]["remoteBranch"] == "main"
    assert merged["repo"]["headMerged"] is True
    assert merged["files"]["engine/tests/test_a.py"]["merged"] is True
    assert merged["files"]["engine/tests/test_a.py"]["lifecycle"] == "merged"

    (repo / "engine/tests/test_a.py").write_text("def test_a():\n    assert False\n", encoding="utf-8")
    modified = _collect(repo)
    state = modified["files"]["engine/tests/test_a.py"]
    assert state["lifecycle"] == "modified"
    assert state["merged"] is True
    assert state["dirty"] is True

    assert _git(repo, "add", ".").returncode == 0
    assert _git(repo, "commit", "-qm", "change a").returncode == 0
    ahead = _collect(repo)
    state = ahead["files"]["engine/tests/test_a.py"]
    assert state["lifecycle"] == "committed"
    assert state["merged"] is False

    assert _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD").returncode == 0
    merged_again = _collect(repo)
    assert merged_again["files"]["engine/tests/test_a.py"]["merged"] is True


def test_collect_deleted_and_ignored(repo: Path) -> None:
    assert _git(repo, "add", ".").returncode == 0
    assert _git(repo, "commit", "-qm", "add assets").returncode == 0

    assert _git(repo, "rm", "-q", "engine/tests/test_a.py").returncode == 0
    deleted = _collect(repo)
    assert deleted["files"]["engine/tests/test_a.py"]["lifecycle"] == "deleted"
    assert deleted["files"]["engine/tests/test_a.py"]["merged"] is False

    (repo / ".gitignore").write_text("engine/test_data/test_cases/ignored.yaml\n", encoding="utf-8")
    ignored_file = repo / "engine/test_data/test_cases/ignored.yaml"
    ignored_file.write_text("group:\n  - id: ignored\n", encoding="utf-8")
    ignored = _collect(repo)
    assert ignored["files"]["engine/test_data/test_cases/ignored.yaml"]["lifecycle"] == "ignored"


def test_collect_unavailable(tmp_path: Path) -> None:
    index = egs.collect(
        tmp_path / "missing",
        tmp_path / "missing/engine/tests",
        tmp_path / "missing/engine/test_data/test_cases",
    )
    assert index["repo"]["available"] is False
    assert index["repo"]["error"]
    assert index["files"] == {}


def test_render_contains_generated_header_and_files(repo: Path) -> None:
    index = _collect(repo)
    rendered = egs._render(index)
    assert "export const GIT_INDEX: GitIndex" in rendered
    assert "请勿手改" in rendered
    assert "engine/tests/test_a.py" in rendered
