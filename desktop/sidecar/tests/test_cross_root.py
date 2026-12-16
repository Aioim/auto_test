"""Cross-root integration: the engine package lives outside the project (v2).

The shipped example keeps ``engine/`` and the project in one directory, which is
why a root mix-up was invisible for so long. This test registers the real engine
package in the v2 registry, binds a *separate* project to it and asserts the v2
workspace collects the project's cases/data through the real adapter.
"""

from __future__ import annotations

import unittest
from pathlib import Path

from autotest_core.context import Context
from autotest_core.engines.manifest import load_manifest
from autotest_core.methods import build_registry
from autotest_core.state import StateStore

from .helpers import new_temp_dir, write_project_file

REPO_ROOT = Path(__file__).resolve().parents[3]
ENGINE_ROOT = REPO_ROOT / "engines" / "builtin-pytest"


def write_project_v2(root: Path, *, engine_id: str = "builtin-pytest") -> Path:
    """A minimal ``schemaVersion: 2`` project bound to an installed engine."""
    root.mkdir(parents=True, exist_ok=True)
    write_project_file(
        root,
        "schemaVersion: 2\n"
        "engine:\n"
        f'  id: "{engine_id}"\n'
        "roots:\n"
        '  - { id: "cases", kind: "testCase", path: "tests" }\n'
        '  - { id: "data", kind: "testData", path: "test_data/test_cases" }\n',
    )
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / "test_data" / "test_cases").mkdir(parents=True, exist_ok=True)
    return root


def invoke(context, method: str, params: dict | None = None):
    return build_registry().invoke(method, context, params or {})


class CrossRootTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = new_temp_dir()
        self.project = write_project_v2(self.tmp / "project")
        (self.project / "tests" / "test_ok.py").write_text(
            "def test_ok():\n    assert True\n", encoding="utf-8"
        )
        (self.project / "test_data" / "test_cases" / "demo.yaml").write_text(
            "demo:\n  - name: alpha\n", encoding="utf-8"
        )
        (self.project / "test_data" / "group-meta.yaml").write_text(
            '"demo.yaml#demo":\n  desc: 示例\n  sources: [beta]\n',
            encoding="utf-8",
        )
        self.context = Context.create(
            state=StateStore(self.tmp / "state.json"),
            app_data=self.tmp / "appdata",
        )
        self.manifest = load_manifest(ENGINE_ROOT / "autotest.engine.yaml")
        self.context.registry_v2.register(self.manifest)
        self.context.trust_v2.trust(self.manifest, by="test")
        invoke(self.context, "project.open", {"path": str(self.project)})

    def tearDown(self) -> None:
        self.context.close()

    def test_engine_package_and_project_are_different_roots(self) -> None:
        workspace = self.context.workspace_v2
        assert workspace is not None
        self.assertEqual(workspace.manifest.root, ENGINE_ROOT.resolve())
        self.assertEqual(workspace.root, self.project.resolve())
        self.assertNotEqual(workspace.manifest.root, workspace.root)

    def test_workspace_collects_the_project_not_the_engine(self) -> None:
        cases = invoke(self.context, "workspace.get", {"kind": "cases"})
        self.assertTrue(cases["available"])
        self.assertEqual(
            [unit["uri"] for unit in cases["units"]],
            ["file:tests/test_ok.py"],
        )
        first = cases["units"][0]["payload"]["cases"][0]
        self.assertEqual(first["key"], "tests/test_ok.py::test_ok")

        data = invoke(self.context, "workspace.get", {"kind": "data"})
        self.assertTrue(data["available"])
        self.assertEqual(
            [unit["uri"] for unit in data["units"]],
            ["file:test_data/test_cases/demo.yaml"],
        )
        group = data["units"][0]["payload"]["groups"][0]
        self.assertEqual(group["name"], "demo")
        self.assertEqual(group["desc"], "示例")
        self.assertEqual(group["labels"], {"env": "beta"})


if __name__ == "__main__":
    unittest.main()
