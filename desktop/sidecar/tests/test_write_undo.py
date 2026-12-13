"""fs.writeText + edit.undo: snapshots, conflict detection and one-step undo."""

from __future__ import annotations

import json
import os
import stat
import unittest

from autotest_core.errors import RpcError
from autotest_core.methods import build_registry
from autotest_core.services.project import open_project

from .helpers import make_context, make_v2_project, new_temp_dir, trust_engine


class WriteUndoTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = new_temp_dir()
        self.root = make_v2_project(self.tmp / "demo")
        (self.root / "tests" / "test_edit.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")
        (self.root / "tests" / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
        self.context = make_context(self.tmp)
        open_project(self.context, str(self.root))
        trust_engine(self.context)
        self.registry = build_registry()

    def tearDown(self) -> None:
        self.context.close()

    def _read(self, path: str) -> dict:
        return self.registry.invoke("fs.readText", self.context, {"path": path})

    def test_write_updates_content_and_version(self) -> None:
        before = self._read("tests/test_edit.py")
        result = self.registry.invoke(
            "fs.writeText",
            self.context,
            {"path": "tests/test_edit.py", "text": "def test_b():\n    assert True\n"},
        )
        self.assertEqual(result["rootId"], "cases")
        self.assertNotEqual(result["version"], before["version"])
        self.assertEqual(self._read("tests/test_edit.py")["text"], "def test_b():\n    assert True\n")
        self.assertEqual(
            (self.root / "tests" / "test_edit.py").read_text(encoding="utf-8"),
            "def test_b():\n    assert True\n",
        )

    def test_stale_version_is_a_conflict(self) -> None:
        stale = self._read("tests/test_edit.py")["version"]
        self.registry.invoke(
            "fs.writeText",
            self.context,
            {"path": "tests/test_edit.py", "text": "x = 1\n", "expectedVersion": stale},
        )
        with self.assertRaises(RpcError) as raised:
            self.registry.invoke(
                "fs.writeText",
                self.context,
                {"path": "tests/test_edit.py", "text": "x = 2\n", "expectedVersion": stale},
            )
        self.assertEqual(raised.exception.data["code"], "E_CONFLICT")
        self.assertIsNotNone(raised.exception.data["detail"])

    @unittest.skipUnless(os.name == "nt", "Windows 只读属性才让 os.replace 失败")
    def test_read_only_target_reports_evidence_and_clears_on_request(self) -> None:
        """RPC 层：证据要能到前端，`clearReadOnly` 要真的清属性再写。"""
        target = self.root / "tests" / "test_edit.py"
        os.chmod(target, stat.S_IREAD)
        try:
            with self.assertRaises(RpcError) as raised:
                self.registry.invoke(
                    "fs.writeText",
                    self.context,
                    {"path": "tests/test_edit.py", "text": "x = 1\n"},
                )
            self.assertEqual(raised.exception.data["code"], "E_IO")
            self.assertEqual(raised.exception.data["evidence"], {"readOnly": True})

            self.registry.invoke(
                "fs.writeText",
                self.context,
                {"path": "tests/test_edit.py", "text": "x = 2\n", "clearReadOnly": True},
            )
            self.assertEqual(target.read_text(encoding="utf-8"), "x = 2\n")
            self.assertTrue(os.access(target, os.W_OK))
        finally:
            os.chmod(target, stat.S_IWRITE)

    def test_engine_root_is_not_writable(self) -> None:
        with self.assertRaises(RpcError) as raised:
            self.registry.invoke(
                "fs.writeText",
                self.context,
                {"rootId": "engine", "path": "autotest.engine.yaml", "text": "# x\n"},
            )
        self.assertEqual(raised.exception.data["code"], "E_READONLY")

    def test_test_data_root_is_writable(self) -> None:
        """The data page saves YAML in the same way the case page saves code."""

        target = self.root / "test_data" / "users.yaml"
        target.write_text("users:\n  - name: a\n", encoding="utf-8")
        before = self._read("test_data/users.yaml")
        result = self.registry.invoke(
            "fs.writeText",
            self.context,
            {
                "path": "test_data/users.yaml",
                "text": "users:\n  - name: b\n",
                "expectedVersion": before["version"],
            },
        )
        self.assertEqual(result["rootId"], "data")
        self.assertNotEqual(result["version"], before["version"])
        self.assertEqual(
            target.read_text(encoding="utf-8"),
            "users:\n  - name: b\n",
        )

    def test_bom_is_preserved_automatically(self) -> None:
        """A UTF-8 BOM is part of the file: saving must not silently drop it."""

        target = self.root / "test_data" / "bom.yaml"
        target.write_bytes(b"\xef\xbb\xbfusers:\n  - name: a\n")
        before = self._read("test_data/bom.yaml")
        self.assertEqual(before["text"], "users:\n  - name: a\n")

        result = self.registry.invoke(
            "fs.writeText",
            self.context,
            {
                "path": "test_data/bom.yaml",
                "text": "users:\n  - name: b\n",
                "expectedVersion": before["version"],
            },
        )
        raw = target.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        # 版本按去掉 BOM 的文本算：写回 BOM 不能让下一次读取认为内容又变了。
        self.assertEqual(result["version"], self._read("test_data/bom.yaml")["version"])
        self.assertEqual(self._read("test_data/bom.yaml")["text"], "users:\n  - name: b\n")

        # 新文件不会凭空多出一个 BOM。
        plain = self.root / "tests" / "plain.py"
        self.registry.invoke(
            "fs.writeText",
            self.context,
            {"path": "tests/plain.py", "text": "x = 1\n"},
        )
        self.assertFalse(plain.read_bytes().startswith(b"\xef\xbb\xbf"))

    def test_eol_is_preserved_automatically(self) -> None:
        target = self.root / "tests" / "test_edit.py"
        target.write_bytes(b"def test_a():\r\n    assert True\r\n")
        result = self.registry.invoke(
            "fs.writeText",
            self.context,
            {"path": "tests/test_edit.py", "text": "a\nb\n"},
        )
        self.assertEqual(result["eol"], "crlf")
        self.assertEqual(target.read_bytes(), b"a\r\nb\r\n")

    def test_undo_restores_the_previous_content(self) -> None:
        self.registry.invoke(
            "fs.writeText",
            self.context,
            {"path": "tests/test_edit.py", "text": "def test_b():\n    pass\n"},
        )
        self.registry.invoke(
            "fs.writeText",
            self.context,
            {"path": "tests/test_edit.py", "text": "def test_c():\n    pass\n"},
        )
        restored = self.registry.invoke("edit.undo", self.context, {"path": "tests/test_edit.py"})
        self.assertEqual(restored["path"], "tests/test_edit.py")
        self.assertEqual(
            (self.root / "tests" / "test_edit.py").read_text(encoding="utf-8"),
            "def test_b():\n    pass\n",
        )
        # One more undo walks further back, then runs out.
        self.registry.invoke("edit.undo", self.context, {"path": "tests/test_edit.py"})
        with self.assertRaises(RpcError) as raised:
            self.registry.invoke("edit.undo", self.context, {"path": "tests/test_edit.py"})
        self.assertEqual(raised.exception.data["code"], "E_NOT_FOUND")

    def test_undo_without_history_reports_not_found(self) -> None:
        with self.assertRaises(RpcError) as raised:
            self.registry.invoke("edit.undo", self.context, {"path": "tests/test_ok.py"})
        self.assertEqual(raised.exception.data["code"], "E_NOT_FOUND")

    def test_poisoned_edit_index_cannot_read_outside_files(self) -> None:
        secret = self.tmp / "secret.txt"
        secret.write_text("TOP-SECRET\n", encoding="utf-8")
        self.registry.invoke(
            "fs.writeText",
            self.context,
            {"path": "tests/test_edit.py", "text": "x = 1\n"},
        )
        before = (self.root / "tests" / "test_edit.py").read_text(encoding="utf-8")
        base = self.root / ".autotest" / "edits"
        session = next(path for path in base.iterdir() if path.is_dir())
        # The project controls this file; a traversal must not be followed.
        (session / "index.json").write_text(
            json.dumps(
                [
                    {
                        "path": "tests/test_edit.py",
                        "backup": "../../../secret.txt",
                        "ts": "20260101-000000-000000",
                        "size": 11,
                    }
                ]
            ),
            encoding="utf-8",
        )

        with self.assertRaises(RpcError) as raised:
            self.registry.invoke("edit.undo", self.context, {"path": "tests/test_edit.py"})

        self.assertEqual(raised.exception.data["code"], "E_NOT_FOUND")
        self.assertEqual(
            (self.root / "tests" / "test_edit.py").read_text(encoding="utf-8"), before
        )


if __name__ == "__main__":
    unittest.main()
