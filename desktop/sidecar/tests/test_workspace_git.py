"""``workspace.git``: the v2 RPC passes the host Git snapshot through.

The sidecar no longer maps the host snapshot onto a v1 UI shape; the client
consumes ``services.git.status`` field-for-field. These tests pin that contract:
a list of files with ``path``/``status``, and an ``available:false`` payload
that carries only the reason.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from autotest_core.methods import build_registry
from autotest_core.services import git as git_service
from autotest_core.services.project import open_project

from tests.helpers import make_context, new_temp_dir, write_project_file

PROJECT = """schemaVersion: 2
roots:
  - { id: "cases", kind: "testCase", path: "tests" }
"""


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=str(root),
        check=True,
        capture_output=True,
        text=True,
    )


def make_repo() -> Path:
    root = new_temp_dir() / "repo"
    root.mkdir()
    (root / "tests").mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test")
    (root / "tracked.txt").write_text("one", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "init")
    (root / "tracked.txt").write_text("two", encoding="utf-8")
    (root / "new.txt").write_text("new", encoding="utf-8")
    write_project_file(root, PROJECT)
    return root


def make_open_context(root: Path):
    context = make_context(new_temp_dir())
    open_project(context, str(root))
    return context


@pytest.mark.skipif(shutil.which("git") is None, reason="git 不可用")
def test_git_rpc_returns_native_status() -> None:
    root = make_repo()
    context = make_open_context(root)
    registry = build_registry()
    result = registry.invoke("workspace.git", context, {})

    assert result["available"] is True
    assert Path(result["root"]) == root.resolve()
    assert result["branch"]
    assert result["headShort"] == result["head"][:7]
    assert result["dirty"] is True
    assert result["truncated"] is False
    assert result["counts"]["modified"] >= 1
    assert isinstance(result["files"], list)
    by_path = {entry["path"]: entry for entry in result["files"]}
    # The generated descriptor is written after the commit, so it is untracked;
    # it lives under ``.autotest/`` (never a test-data root).
    assert set(by_path) == {
        "tracked.txt",
        "new.txt",
        ".autotest/autotest.project.yaml",
    }
    # Exactly the host shape: no lifecycle/tracked/staged UI projection.
    assert by_path["tracked.txt"] == {
        "path": "tracked.txt",
        "index": ".",
        "worktree": "M",
        "status": "modified",
    }
    assert by_path["new.txt"]["status"] == "untracked"
    assert result["generatedAt"].endswith("Z")
    context.close()


def test_git_rpc_is_a_passthrough(monkeypatch: pytest.MonkeyPatch) -> None:
    root = make_repo()
    context = make_open_context(root)
    sentinel = {
        "available": False,
        "root": None,
        "reason": "不是 Git 仓库",
        "generatedAt": "2026-01-01T00:00:00Z",
    }
    monkeypatch.setattr(git_service, "status", lambda root: sentinel)

    result = build_registry().invoke("workspace.git", context, {})
    assert result == sentinel
    assert set(result) == {"available", "root", "reason", "generatedAt"}
    context.close()


def test_git_status_unavailable_has_only_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        git_service,
        "_git",
        lambda root, args, **kwargs: (128, "", "fatal: not a git repository"),
    )
    result = git_service.status(new_temp_dir())

    assert result["available"] is False
    assert result["root"] is None
    assert result["reason"] == "fatal: not a git repository"
    assert set(result) == {"available", "root", "reason", "generatedAt"}
