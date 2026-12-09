"""FileService: path validation, text decoding, cache and error mapping."""

from __future__ import annotations

import hashlib
import os
import unittest
from pathlib import Path

from autotest_core.services.files import FileError, FileService

from .helpers import new_temp_dir


class FileServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = new_temp_dir()
        self.engine = self.tmp / "engine"
        self.engine.mkdir(parents=True, exist_ok=True)
        self.project = self.tmp
        self.service = FileService(
            {"engine": self.engine, "project": self.project},
            max_read_bytes=1024,
            cache_entries=4,
            cache_bytes=2048,
        )

    def tearDown(self) -> None:
        self.service = None

    def _write(self, relative: str, payload: bytes) -> Path:
        path = self.engine / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        return path

    def _assert_code(self, code: str, callable_):  # noqa: ANN001
        with self.assertRaises(FileError) as raised:
            callable_()
        self.assertEqual(raised.exception.code, code)

    def test_rejects_traversal_and_absolute_paths(self) -> None:
        self._assert_code("E_OUTSIDE_ROOT", lambda: self.service.resolve("engine", "../x"))
        self._assert_code("E_OUTSIDE_ROOT", lambda: self.service.resolve("engine", "tests/../../x"))
        self._assert_code("E_OUTSIDE_ROOT", lambda: self.service.resolve("engine", "C:/Windows/x"))
        self._assert_code("E_OUTSIDE_ROOT", lambda: self.service.resolve("engine", "/etc/passwd"))
        self._assert_code("E_INVALID_PATH", lambda: self.service.resolve("engine", "bad\x00name"))
        self._assert_code("E_INVALID_PATH", lambda: self.service.resolve("unknown", "x"))

    def test_stat_missing_and_file(self) -> None:
        missing = self.service.stat("engine", "tests/none.py")
        self.assertFalse(missing["exists"])
        self.assertIsNone(missing["version"])

        path = self._write("tests/a.py", b"def test_a():\n    pass\n")
        info = self.service.stat("engine", "tests/a.py")
        self.assertTrue(info["exists"])
        self.assertEqual(info["kind"], "file")
        self.assertEqual(info["size"], path.stat().st_size)
        self.assertEqual(info["version"], hashlib.sha1(path.read_bytes()).hexdigest()[:16])

    def test_read_text_strips_bom_and_reports_eol(self) -> None:
        self._write("tests/crlf.py", b"\xef\xbb\xbfline1\r\nline2\r\n")

        payload = self.service.read_text("engine", "tests/crlf.py")

        self.assertEqual(payload["text"], "line1\r\nline2\r\n")
        self.assertEqual(payload["eol"], "crlf")
        self.assertEqual(payload["path"], "tests/crlf.py")
        self.assertEqual(payload["version"], hashlib.sha1(payload["text"].encode()).hexdigest()[:16])

    def test_read_text_missing_and_directory(self) -> None:
        self._assert_code("E_NOT_FOUND", lambda: self.service.read_text("engine", "missing.py"))
        (self.engine / "tests").mkdir(exist_ok=True)
        self._assert_code("E_NOT_DIR", lambda: self.service.read_text("engine", "tests"))

    def test_read_text_rejects_binary_and_large_files(self) -> None:
        self._write("tests/blob.bin", b"abc\x00def")
        self._assert_code("E_BINARY", lambda: self.service.read_text("engine", "tests/blob.bin"))

        self._write("tests/big.txt", b"x" * 4096)
        self._assert_code("E_TOO_LARGE", lambda: self.service.read_text("engine", "tests/big.txt"))

    def test_cache_invalidates_when_size_changes(self) -> None:
        path = self._write("tests/cache.py", b"a = 1\n")
        first = self.service.read_text("engine", "tests/cache.py")
        self.assertEqual(first["text"], "a = 1\n")

        path.write_bytes(b"a = 22\n")
        second = self.service.read_text("engine", "tests/cache.py")
        self.assertNotEqual(first["version"], second["version"])
        self.assertEqual(second["text"], "a = 22\n")

    def test_list_entries_and_limit(self) -> None:
        self._write("tests/a.py", b"a")
        self._write("tests/b.py", b"bb")
        self._write("tests/nested/c.yaml", b"c")

        flat = self.service.list("engine", "tests")
        self.assertEqual([entry["path"] for entry in flat["entries"]], ["a.py", "b.py", "nested"])
        self.assertFalse(flat["truncated"])

        filtered = self.service.list("engine", "tests", recursive=True, globs=("*.py",))
        self.assertEqual([entry["path"] for entry in filtered["entries"]], ["a.py", "b.py"])

        limited = self.service.list("engine", "tests", limit=1)
        self.assertTrue(limited["truncated"])
        self.assertEqual(len(limited["entries"]), 1)

    def test_list_missing_is_not_found(self) -> None:
        self._assert_code("E_NOT_FOUND", lambda: self.service.list("engine", "missing"))

    def test_read_hash_missing_returns_none(self) -> None:
        self.assertIsNone(self.service.read_hash("engine", "tests/none.py"))

    def test_symlink_escape_is_rejected(self) -> None:
        outside = self.tmp / "outside-secret.txt"
        outside.write_text("secret", encoding="utf-8")
        link = self.engine / "tests" / "escape.py"
        link.parent.mkdir(exist_ok=True)
        try:
            os.symlink(outside, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlink 不可用")
        self._assert_code("E_OUTSIDE_ROOT", lambda: self.service.read_text("engine", "tests/escape.py"))


if __name__ == "__main__":
    unittest.main()
