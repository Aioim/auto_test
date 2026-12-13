"""Draft store RPC: crash recovery for unsaved editor buffers."""

from __future__ import annotations

import unittest

from autotest_core.methods import build_registry
from autotest_core.services.project import open_project

from .helpers import make_context, make_v2_project, new_temp_dir, trust_engine


class DraftTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = new_temp_dir()
        self.root = make_v2_project(self.tmp / "demo")
        self.context = make_context(self.tmp)
        open_project(self.context, str(self.root))
        trust_engine(self.context)
        self.registry = build_registry()

    def tearDown(self) -> None:
        self.context.close()

    def test_save_get_list_clear(self) -> None:
        saved = self.registry.invoke(
            "draft.save",
            self.context,
            {"path": "tests/test_ok.py", "text": "def test_x():\n    pass\n", "version": "v1"},
        )
        self.assertEqual(saved["draft"]["path"], "tests/test_ok.py")
        self.assertEqual(saved["draft"]["version"], "v1")

        fetched = self.registry.invoke("draft.get", self.context, {"path": "tests/test_ok.py"})
        self.assertIn("def test_x", fetched["draft"]["text"])

        listed = self.registry.invoke("draft.list", self.context, {})
        self.assertEqual(len(listed["drafts"]), 1)
        self.assertNotIn("text", listed["drafts"][0])

        cleared = self.registry.invoke("draft.clear", self.context, {"path": "tests/test_ok.py"})
        self.assertTrue(cleared["cleared"])
        self.assertIsNone(self.registry.invoke("draft.get", self.context, {"path": "tests/test_ok.py"})["draft"])

    def test_drafts_are_stored_in_app_data_not_the_project(self) -> None:
        self.registry.invoke(
            "draft.save",
            self.context,
            {"path": "tests/test_ok.py", "text": "x = 1\n"},
        )
        self.assertFalse((self.root / ".autotest" / "drafts").exists())
        self.assertTrue(self.context.drafts.root.is_dir())


if __name__ == "__main__":
    unittest.main()
