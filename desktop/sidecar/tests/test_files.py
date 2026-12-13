"""FileService: path validation, text decoding, cache and error mapping."""

from __future__ import annotations

import hashlib
import os
import stat
import unittest
from pathlib import Path
from unittest import mock

from autotest_core.services import files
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

    def _write_error(self, callable_):  # noqa: ANN001
        with self.assertRaises(FileError) as raised:
            callable_()
        return raised.exception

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

        # 线上文本恒为 LF：CRLF 只留在磁盘上，来源文件的换行由 eol 说明。
        self.assertEqual(payload["text"], "line1\nline2\n")
        self.assertEqual(payload["eol"], "crlf")
        self.assertEqual(payload["path"], "tests/crlf.py")
        self.assertEqual(
            payload["version"],
            hashlib.sha1(payload["text"].encode()).hexdigest()[:16],
        )
        self.assertNotIn("bom", payload)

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

    def test_write_text_version_matches_the_next_read_for_crlf(self) -> None:
        # 已有文件是 CRLF：保存后换行保留，版本也要能被下一次读取接受。
        self._write("tests/eol.py", b"a = 1\r\n")
        written = self.service.write_text("engine", "tests/eol.py", "a = 1\nb = 2\n")
        read = self.service.read_text("engine", "tests/eol.py")
        self.assertEqual(written["version"], read["version"])
        self.assertEqual(read["eol"], "crlf")
        self.assertEqual(
            (self.engine / "tests" / "eol.py").read_bytes(),
            b"a = 1\r\nb = 2\r\n",
        )
        self.service.write_text(
            "engine",
            "tests/eol.py",
            "a = 1\nb = 3\n",
            expected_version=written["version"],
        )

    def test_write_text_preserves_mixed_endings_line_by_line(self) -> None:
        self._write("tests/mixed.py", b"a\r\nb\nc\r\n")
        self.service.write_text("engine", "tests/mixed.py", "a\nB\nc\n")
        # 行数没变：按位置保留，被改的那一行也沿用自己原来的换行。
        self.assertEqual(
            (self.engine / "tests" / "mixed.py").read_bytes(),
            b"a\r\nB\nc\r\n",
        )

        self._write("tests/mixed2.py", b"a\r\nb\nc")
        self.service.write_text("engine", "tests/mixed2.py", "a\nb\nc\nd")
        # 多出来的行用主导换行；原最后一行不再收尾，必须补一个换行。
        self.assertEqual(
            (self.engine / "tests" / "mixed2.py").read_bytes(),
            b"a\r\nb\nc\r\nd",
        )

    def test_write_text_preserves_bom(self) -> None:
        self._write("tests/bom.py", b"\xef\xbb\xbfa = 1\n")
        written = self.service.write_text("engine", "tests/bom.py", "a = 2\n")
        self.assertEqual(
            (self.engine / "tests" / "bom.py").read_bytes(),
            b"\xef\xbb\xbfa = 2\n",
        )
        self.assertEqual(
            written["version"],
            self.service.read_text("engine", "tests/bom.py")["version"],
        )

    def test_write_text_new_file_is_lf_without_bom(self) -> None:
        (self.engine / "tests").mkdir(parents=True, exist_ok=True)
        self.service.write_text("engine", "tests/new.py", "a\r\nb\r\n")
        self.assertEqual(
            (self.engine / "tests" / "new.py").read_bytes(),
            b"a\nb\n",
        )

    def test_stat_version_matches_read_text_for_bom_and_crlf(self) -> None:
        self._write("tests/bom.py", b"\xef\xbb\xbfx = 1\r\n")
        stat = self.service.stat("engine", "tests/bom.py")
        read = self.service.read_text("engine", "tests/bom.py")
        self.assertEqual(stat["version"], read["version"])

    def test_write_text_leaves_no_predictable_temp_name(self) -> None:
        path = self._write("tests/atomic.py", b"a = 1\n")
        self.service.write_text("engine", "tests/atomic.py", "a = 2\n")
        leftovers = [item.name for item in path.parent.iterdir() if item.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    def test_write_text_retries_a_transient_denial(self) -> None:
        path = self._write("tests/retry.py", b"a = 1\n")
        real = files.atomic_write_bytes
        calls = {"count": 0}

        def flaky(target: Path, raw: bytes) -> None:
            calls["count"] += 1
            if calls["count"] == 1:
                raise PermissionError(5, "Access is denied")
            real(target, raw)

        with mock.patch.object(files, "atomic_write_bytes", side_effect=flaky):
            written = self.service.write_text("engine", "tests/retry.py", "a = 2\n")

        self.assertEqual(calls["count"], 2, "一次被拒绝的保存应补一次重试")
        self.assertEqual(written["size"], len(b"a = 2\n"))
        self.assertEqual(path.read_bytes(), b"a = 2\n")

    def test_write_text_does_not_retry_a_full_disk(self) -> None:
        self._write("tests/full.py", b"a = 1\n")
        calls = {"count": 0}

        def full(*_args, **_kwargs):  # noqa: ANN002, ANN003
            calls["count"] += 1
            raise OSError(28, "No space left on device")

        with mock.patch.object(files, "atomic_write_bytes", side_effect=full):
            error = self._write_error(lambda: self.service.write_text("engine", "tests/full.py", "a = 2\n"))

        self.assertEqual(calls["count"], 1, "写满磁盘重试没有意义，必须立刻失败")
        self.assertIn("磁盘空间不足", str(error))

    def test_write_text_says_when_the_directory_rejects_the_temp_file(self) -> None:
        self._write("tests/denied.py", b"a = 1\n")
        denied = PermissionError(13, "Access is denied")
        with (
            mock.patch.object(files, "atomic_write_bytes", side_effect=denied),
            mock.patch.object(files, "open_temp_file", side_effect=denied),
        ):
            error = self._write_error(lambda: self.service.write_text("engine", "tests/denied.py", "a = 2\n"))

        self.assertEqual(error.code, "E_IO")
        self.assertIn("目录没有写权限", str(error))

    @unittest.skipUnless(os.name == "nt", "POSIX 的 rename 会直接覆盖只读文件")
    def test_write_text_says_when_the_target_is_read_only(self) -> None:
        path = self._write("tests/readonly.py", b"a = 1\n")
        os.chmod(path, stat.S_IREAD)
        try:
            error = self._write_error(lambda: self.service.write_text("engine", "tests/readonly.py", "a = 2\n"))
        finally:
            os.chmod(path, stat.S_IWRITE)

        self.assertEqual(error.code, "E_IO")
        self.assertIn("只读", str(error))
        self.assertEqual(path.read_bytes(), b"a = 1\n")

    @unittest.skipUnless(os.name == "nt", "POSIX 允许覆盖另一个进程打开的文件")
    def test_write_text_says_when_another_program_holds_the_file(self) -> None:
        path = self._write("tests/busy.py", b"a = 1\n")
        # Python 的 open() 共享读/写但不共享删除，和记事本、Excel 一样：于是
        # os.replace 拿到的是 ERROR_ACCESS_DENIED，而不是「文件被占用」的错误码。
        with path.open("rb"):
            error = self._write_error(lambda: self.service.write_text("engine", "tests/busy.py", "a = 2\n"))

        self.assertEqual(error.code, "E_IO")
        self.assertIn("占用", str(error))
        self.assertNotIn("没有写权限", str(error))
        self.assertEqual(path.read_bytes(), b"a = 1\n")
        # 前端靠这份证据决定出哪个按钮，而不是解析中文文案。
        self.assertEqual(error.evidence["occupied"], True)
        self.assertEqual(error.evidence["parentWritable"], True)
        self.assertEqual(error.evidence["readOnly"], False)

    @unittest.skipUnless(os.name == "nt", "Windows 只读属性才让 os.replace 失败")
    def test_write_text_reports_read_only_evidence(self) -> None:
        path = self._write("tests/evidence-ro.py", b"a = 1\n")
        os.chmod(path, stat.S_IREAD)
        try:
            error = self._write_error(lambda: self.service.write_text("engine", "tests/evidence-ro.py", "a = 2\n"))
        finally:
            os.chmod(path, stat.S_IWRITE)
        self.assertEqual(error.evidence, {"readOnly": True})

    @unittest.skipUnless(os.name == "nt", "Windows 只读属性才让 os.replace 失败")
    def test_write_text_clears_a_read_only_target_when_asked(self) -> None:
        path = self._write("tests/clear-ro.py", b"a = 1\n")
        os.chmod(path, stat.S_IREAD)
        written = self.service.write_text("engine", "tests/clear-ro.py", "a = 2\n", clear_read_only=True)
        self.assertEqual(path.read_bytes(), b"a = 2\n")
        self.assertTrue(os.access(path, os.W_OK), "只读属性应被清掉")
        self.assertEqual(written["size"], len(b"a = 2\n"))

    def test_write_text_reports_directory_evidence(self) -> None:
        self._write("tests/denied-evidence.py", b"a = 1\n")
        denied = PermissionError(13, "Access is denied")
        with (
            mock.patch.object(files, "atomic_write_bytes", side_effect=denied),
            mock.patch.object(files, "open_temp_file", side_effect=denied),
        ):
            error = self._write_error(lambda: self.service.write_text("engine", "tests/denied-evidence.py", "a = 2\n"))
        self.assertEqual(error.evidence, {"readOnly": False, "parentWritable": False})

    def test_symlink_escape_is_rejected(self) -> None:
        outside = self.tmp / "outside-secret.txt"
        outside.write_text("secret", encoding="utf-8")
        link = self.engine / "tests" / "escape.py"
        link.parent.mkdir(exist_ok=True)
        try:
            os.symlink(outside, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlink 不可用")
        self._assert_code(
            "E_OUTSIDE_ROOT",
            lambda: self.service.read_text("engine", "tests/escape.py"),
        )


if __name__ == "__main__":
    unittest.main()
