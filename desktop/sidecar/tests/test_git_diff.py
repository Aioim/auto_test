"""git.diff: unified diff limited to one project root file."""

from __future__ import annotations

import shutil
import subprocess
import unittest

from autotest_core.methods import build_registry
from autotest_core.services.project import open_project

from .helpers import make_context, make_v2_project, new_temp_dir


def git_available() -> bool:
    return shutil.which("git") is not None


@unittest.skipUnless(git_available(), "git not installed")
class GitDiffTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = new_temp_dir()
        self.root = make_v2_project(self.tmp / "demo")
        self.file = self.root / "tests" / "test_edit.py"
        self.file.write_text("def test_a():\n    assert True\n", encoding="utf-8")
        # The generated descriptor under `.autotest/` is machine-local (the real
        # repository ignores it too); regenerating it must not dirty the tree.
        (self.root / ".gitignore").write_text(".autotest/\n", encoding="utf-8")
        for command in (
            ["git", "init"],
            ["git", "-c", "user.name=T", "-c", "user.email=t@example.com", "add", "."],
            ["git", "-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-m", "init"],
        ):
            subprocess.run(command, cwd=self.root, check=True, capture_output=True)
        self.context = make_context(self.tmp)
        open_project(self.context, str(self.root))
        self.registry = build_registry()

    def tearDown(self) -> None:
        self.context.close()

    def test_clean_tree_has_no_patch(self) -> None:
        result = self.registry.invoke("git.diff", self.context, {})
        self.assertTrue(result["available"])
        self.assertEqual(result["patch"], "")

    def test_modified_file_patch_contains_the_change(self) -> None:
        self.file.write_text("def test_a():\n    assert False\n", encoding="utf-8")
        result = self.registry.invoke("git.diff", self.context, {"path": "tests/test_edit.py"})
        self.assertTrue(result["available"])
        self.assertIn("assert False", result["patch"])
        self.assertTrue(result["tracked"])
        self.assertFalse(result["truncated"])
        self.assertEqual(result["path"], "tests/test_edit.py")

    def test_untracked_file_is_reported_as_untracked(self) -> None:
        (self.root / "tests" / "test_new.py").write_text("def test_new():\n    pass\n", encoding="utf-8")
        result = self.registry.invoke("git.diff", self.context, {"path": "tests/test_new.py"})
        self.assertEqual(result["patch"], "")
        self.assertFalse(result["tracked"])


if __name__ == "__main__":
    unittest.main()
