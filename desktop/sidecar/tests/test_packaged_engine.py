"""Packaged engine integration: pack -> v2 registry -> project binding.

This is the checkpoint-E contract that does not need a Tauri build: the script
produces a directory the v2 host can register, trust, preflight and bind as the
builtin engine of a project.
"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

from autotest_core.app import _seed_builtin_v2
from autotest_core.context import Context
from autotest_core.engines.manifest import load_manifest
from autotest_core.methods import build_registry
from autotest_core.state import StateStore

from .helpers import new_temp_dir
from .test_cross_root import invoke, write_project_v2

REPO_ROOT = Path(__file__).resolve().parents[3]
PACK_SCRIPT = REPO_ROOT / "desktop" / "scripts" / "pack_engine.py"


class PackagedEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = new_temp_dir()
        self.out = self.tmp / "engines"
        completed = subprocess.run(
            [sys.executable, str(PACK_SCRIPT), "--out", str(self.out)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.packaged = self.out / "builtin-pytest"
        self.assertTrue(self.packaged.is_dir())
        self._previous_builtin = os.environ.get("AUTOTEST_BUILTIN_ENGINE")
        self._previous_python = os.environ.get("AUTOTEST_PYTHON")
        os.environ["AUTOTEST_BUILTIN_ENGINE"] = str(self.packaged)
        # The packaged engine has no bundled interpreter; use the one that runs
        # this suite (it has pytest + pyyaml).
        os.environ["AUTOTEST_PYTHON"] = sys.executable
        self.context = Context.create(
            state=StateStore(self.tmp / "state.json"),
            app_data=self.tmp / "appdata",
        )

    def tearDown(self) -> None:
        self.context.close()
        for key, previous in (
            ("AUTOTEST_BUILTIN_ENGINE", self._previous_builtin),
            ("AUTOTEST_PYTHON", self._previous_python),
        ):
            if previous is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = previous

    def test_packaged_engine_registers_trusts_and_binds(self) -> None:
        _seed_builtin_v2(self.context)
        entry = self.context.registry_v2.find("builtin-pytest")
        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertEqual(entry.root, self.packaged.resolve())

        manifest = load_manifest(self.packaged / "autotest.engine.yaml")
        state = self.context.trust_v2.check(manifest, scope="installed")
        self.assertTrue(state.ok, state.reasons)
        self.assertEqual(manifest.root, self.packaged.resolve())

        project_root = write_project_v2(self.tmp / "proj")
        invoke(self.context, "project.open", {"path": str(project_root)})
        workspace = self.context.workspace_v2
        assert workspace is not None
        self.assertEqual(workspace.manifest.id, "builtin-pytest")
        self.assertEqual(workspace.manifest.root, self.packaged.resolve())
        self.assertEqual(workspace.root, project_root.resolve())

        listed = build_registry().invoke("engine.list", self.context, {})
        item = next(entry for entry in listed["engines"] if entry["id"] == "builtin-pytest")
        self.assertEqual(item["state"], "ok")
        self.assertEqual(item["profile"], "full")

    def test_packaged_engine_is_lean(self) -> None:
        self.assertFalse((self.packaged / "tests").exists())
        self.assertFalse((self.packaged / "test_data").exists())
        self.assertTrue((self.packaged / "scripts" / "adapter_v2.py").is_file())
        self.assertTrue((self.packaged / "scripts" / "semantic" / "cases.py").is_file())
        for removed in ("src", "pages", "templates", "pyproject.toml", "requirements.lock"):
            self.assertFalse((self.packaged / removed).exists(), removed)
        manifest = (self.packaged / "autotest.engine.yaml").read_text(encoding="utf-8")
        self.assertNotIn("templates/case.py.tmpl", manifest)

    def test_packaged_engine_serves_an_external_project(self) -> None:
        """Cross-root regression: the packaged engine scans the bound project."""
        project_root = write_project_v2(self.tmp / "external-project")
        (project_root / "tests" / "test_ok.py").write_text(
            "def test_ok():\n    assert True\n", encoding="utf-8"
        )
        (project_root / "test_data" / "test_cases" / "demo.yaml").write_text(
            "demo:\n  - name: alpha\n", encoding="utf-8"
        )

        _seed_builtin_v2(self.context)
        invoke(self.context, "project.open", {"path": str(project_root)})
        workspace = self.context.workspace_v2
        assert workspace is not None
        self.assertNotEqual(workspace.manifest.root, workspace.root)

        cases = invoke(self.context, "workspace.get", {"kind": "cases"})
        self.assertEqual([unit["uri"] for unit in cases["units"]], ["file:tests/test_ok.py"])
        data = invoke(self.context, "workspace.get", {"kind": "data"})
        self.assertEqual(
            [unit["uri"] for unit in data["units"]],
            ["file:test_data/test_cases/demo.yaml"],
        )


if __name__ == "__main__":
    unittest.main()
