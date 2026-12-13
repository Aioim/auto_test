"""Git invocation hardening.

A project is user data: its ``.git/config`` can name programs to run
(``core.fsmonitor``, hooks) and its environment must not carry shell secrets.
The service disables both before every read-only query.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from autotest_core.services import git as git_service

from .helpers import new_temp_dir


class _FakeProcess:
    pid = 4242
    returncode = 0

    def wait(self, timeout: float | None = None) -> int:  # noqa: ARG002
        return 0

    def kill(self) -> None:
        return None


class GitHardeningTests(unittest.TestCase):
    def test_git_disables_repo_hooks_and_filters(self) -> None:
        captured: dict[str, object] = {}

        def fake_popen(command, **kwargs):  # noqa: ANN001, ANN003
            captured["command"] = list(command)
            captured["env"] = dict(kwargs.get("env") or {})
            return _FakeProcess()

        with mock.patch.object(git_service.subprocess, "Popen", side_effect=fake_popen):
            code, _out, _err = git_service._git(Path("C:/repo"), ["status"])

        self.assertEqual(code, 0)
        command = captured["command"]
        self.assertIn("core.fsmonitor=false", command)
        self.assertIn("core.hooksPath=", command)
        env = captured["env"]
        self.assertNotIn("GITHUB_TOKEN", env)
        self.assertIn("PATH", env)

    def test_truncation_keeps_tracked_changes(self) -> None:
        """The file cap must not be eaten by a generated untracked store."""
        raw = "\0".join(
            [
                "? .pnpm-store/00",
                "? .pnpm-store/01",
                "1 .M N... 100644 100644 100644 aaaaaaa bbbbbbb tests/a.py",
                "? .pnpm-store/02",
                "! ignored/result.xml",
            ]
        )
        with mock.patch.object(git_service, "MAX_FILES", 2):
            files, truncated = git_service._parse_porcelain_v2(raw)
        self.assertTrue(truncated)
        self.assertEqual(len(files), 2)
        # Tracked modifications rank before untracked, which rank before ignored.
        self.assertEqual(files[0]["path"], "tests/a.py")
        self.assertEqual(files[0]["status"], "modified")
        self.assertEqual(files[1]["status"], "untracked")

    def test_repo_fsmonitor_program_is_not_executed(self) -> None:
        if shutil.which("git") is None:
            self.skipTest("git 不可用")
        tmp = new_temp_dir()
        repo = tmp / "repo"
        repo.mkdir()
        marker = tmp / "fsmonitor-ran.txt"
        script = tmp / "fsmon.bat"
        script.write_text(f'@echo off\r\necho ran > "{marker}"\r\n', encoding="utf-8")
        env = dict(os.environ)
        env["GIT_TERMINAL_PROMPT"] = "0"
        for args in (
            ["init", "-q"],
            ["config", "user.name", "Test"],
            ["config", "user.email", "test@example.com"],
            ["config", "core.fsmonitor", script.as_posix()],
        ):
            subprocess.run(
                ["git", "-C", str(repo), *args],
                env=env,
                capture_output=True,
                check=False,
            )
        (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(repo), "add", "a.py"],
            env=env,
            capture_output=True,
            check=False,
        )

        # Prove the hook would run without the hardening flags (if this git
        # build supports a program-valued fsmonitor).
        subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain"],
            env=env,
            capture_output=True,
            check=False,
        )
        triggered = marker.exists()
        if marker.exists():
            marker.unlink()

        status = git_service.status(repo)

        self.assertTrue(status.get("available"), status)
        if triggered:
            self.assertFalse(
                marker.exists(), "core.fsmonitor program must not run for read-only queries"
            )
