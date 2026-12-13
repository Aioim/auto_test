"""Trust gate (v2): an untrusted engine must never be written to or executed.

These tests prove the contract end to end on a ``schemaVersion: 2`` project:

* opening a workspace with an untrusted engine reports it and starts no analyzer;
* write/execute methods are rejected centrally with ``E_UNTRUSTED``;
* tool probes do not run before the user trusts the engine.
"""

from __future__ import annotations

import sys
import time
import unittest

from autotest_core.errors import RpcError
from autotest_core.methods import build_registry
from autotest_core.services.project import open_project

from .helpers import make_context, make_v2_project, new_temp_dir

ENGINE_ID = "probe-engine"

ENGINE = """schemaVersion: 2
id: "__ENGINE_ID__"
name: "Probe engine"
version: "1.0.0"
kind: "project"
protocol: "2.1"
language: { id: "python", extensions: [".py"] }
runtime:
  kind: "python"
  tools:
    - { name: "python", probe: ["__PYTHON__", "-c", "open(r'__MARKER__', 'w').write('probe')"] }
authoring:
  roots:
    - { rootKind: "testCase" }
  create:
    - id: "test-case"
      name: "Test case"
      template: "templates/case.py.tmpl"
      target: "{name}.py"
      rootKind: "testCase"
      fields:
        - { name: "name", type: "string", required: true }
analysis:
  adapter: { command: ["__PYTHON__", "analyzer.py"] }
  provides: ["cases"]
"""


def invoke(context, method: str, params: dict | None = None):
    return build_registry().invoke(method, context, params or {})


def write_engine(root_marker) -> str:
    return (
        ENGINE.replace("__ENGINE_ID__", ENGINE_ID)
        .replace("__PYTHON__", sys.executable.replace("\\", "/"))
        .replace("__MARKER__", root_marker.as_posix())
    )


class UntrustedEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = new_temp_dir()
        self.marker = self.tmp / "probe-ran.txt"
        self.root = make_v2_project(
            self.tmp / "demo",
            engine_id=ENGINE_ID,
            engine_text=write_engine(self.marker),
        )
        (self.root / "tests" / "test_ok.py").write_text(
            "def test_ok():\n    assert True\n", encoding="utf-8"
        )
        (self.root / "analyzer.py").write_text("print('analyzer')\n", encoding="utf-8")
        self.context = make_context(self.tmp)
        self.project = open_project(self.context, str(self.root))

    def tearDown(self) -> None:
        self.context.close()

    def test_open_reports_the_engine_as_untrusted(self) -> None:
        self.assertTrue(
            any("未受信任" in warning for warning in self.project.warnings),
            self.project.warnings,
        )
        opened = invoke(self.context, "workspace.open")
        self.assertFalse(opened["trust"]["ok"])
        projection = invoke(self.context, "workspace.get", {"kind": "cases"})
        self.assertFalse(projection["trusted"])
        self.assertEqual(projection["units"], [])
        assert self.context.analyzer_v2 is not None
        self.assertEqual(self.context.analyzer_v2.status()["state"], "idle")

    def test_write_methods_are_rejected_before_the_handler(self) -> None:
        invoke(self.context, "workspace.open")

        for method, params in (
            ("fs.writeText", {"path": "tests/test_ok.py", "text": "x"}),
            ("cases.create", {"templateId": "test-case", "fields": {"name": "x"}}),
            ("edit.undo", {"path": "tests/test_ok.py"}),
            ("draft.save", {"path": "tests/test_ok.py", "text": "x"}),
            ("cases.validate", {"path": "tests/test_ok.py", "text": "x"}),
            ("engine.doctor", {}),
        ):
            with self.assertRaises(RpcError, msg=method) as raised:
                invoke(self.context, method, params)
            self.assertEqual(
                (raised.exception.data or {}).get("code"), "E_UNTRUSTED", method
            )

    def test_run_start_is_rejected(self) -> None:
        invoke(self.context, "workspace.open")
        with self.assertRaises(RpcError) as raised:
            invoke(self.context, "run.start", {"targets": []})
        self.assertEqual((raised.exception.data or {}).get("code"), "E_UNTRUSTED")

    def test_list_does_not_run_probes_before_trust(self) -> None:
        listed = invoke(self.context, "engine.list")
        item = next(entry for entry in listed["engines"] if entry["id"] == ENGINE_ID)
        self.assertFalse(item["trust"]["ok"])
        self.assertEqual(item["state"], "attention")
        time.sleep(0.3)
        self.assertFalse(self.marker.exists(), "untrusted probe must not run")

    def test_trust_then_doctor_runs_the_probe(self) -> None:
        invoke(self.context, "engine.trust", {"engineId": ENGINE_ID})
        doctor = invoke(self.context, "engine.doctor", {})
        self.assertTrue(doctor["ok"], doctor["checks"])
        self.assertTrue(self.marker.exists(), "trusted probes are allowed to run")


if __name__ == "__main__":
    unittest.main()
