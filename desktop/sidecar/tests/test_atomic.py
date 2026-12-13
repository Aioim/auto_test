"""Atomic writes: 正常落盘、失败清理、拒绝写入要立刻报错（不能自旋）。

回归点：Windows 上 ``tempfile.mkstemp`` 把 ``PermissionError`` 当成「同名目录
已存在」，只要父目录看起来可写就一直重试到 ``os.TMP_MAX``（2**31-1），于是
一次被拒绝的保存永远不返回，调用方 30s 后只看到「sidecar 调用超时」。
``atomic_write_bytes`` 现在的重试是有界的，拒绝写入必须马上冒泡成 OSError。
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

from autotest_core.services import atomic
from autotest_core.services.atomic import (
    atomic_write_bytes,
    atomic_write_text,
    open_temp_file,
)

from .helpers import new_temp_dir


class AtomicWriteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp: Path = new_temp_dir()
        self.target = self.tmp / "sample.txt"

    def test_writes_content_without_leaving_temp_files(self) -> None:
        atomic_write_text(self.target, "hello\n")
        self.assertEqual(self.target.read_text(encoding="utf-8"), "hello\n")
        leftovers = [p.name for p in self.tmp.iterdir() if p.name != self.target.name]
        self.assertEqual(leftovers, [], "临时文件必须被 rename 或删除")

    def test_overwrite_keeps_target_path(self) -> None:
        self.target.write_text("old", encoding="utf-8")
        atomic_write_text(self.target, "new")
        self.assertEqual(self.target.read_text(encoding="utf-8"), "new")

    def test_permission_error_is_raised_immediately(self) -> None:
        calls = {"count": 0}

        def denied(*_args, **_kwargs):
            calls["count"] += 1
            raise PermissionError(13, "Permission denied")

        with (
            mock.patch.object(atomic.os, "open", side_effect=denied),
            self.assertRaises(PermissionError),
        ):
            atomic_write_bytes(self.target, b"x")
        self.assertEqual(calls["count"], 1, "拒绝写入不应重试（否则会自旋到 os.TMP_MAX）")
        self.assertFalse(self.target.exists())

    def test_name_collision_is_retried_a_bounded_number_of_times(self) -> None:
        real_open = os.open
        calls = {"count": 0}

        def collide_twice(path, flags, mode=0o777):
            calls["count"] += 1
            if calls["count"] <= 2:
                raise FileExistsError(17, "exists")
            return real_open(path, flags, mode)

        with mock.patch.object(atomic.os, "open", side_effect=collide_twice):
            atomic_write_bytes(self.target, b"ok")
        self.assertEqual(calls["count"], 3)
        self.assertEqual(self.target.read_bytes(), b"ok")

    def test_always_colliding_names_stop_after_the_attempt_budget(self) -> None:
        calls = {"count": 0}

        def always_exists(*_args, **_kwargs):
            calls["count"] += 1
            raise FileExistsError(17, "exists")

        with (
            mock.patch.object(atomic.os, "open", side_effect=always_exists),
            self.assertRaises(FileExistsError),
        ):
            open_temp_file(self.tmp, prefix=".probe.")
        self.assertEqual(calls["count"], atomic._TEMP_ATTEMPTS)

    def test_failed_rename_removes_the_temp_file(self) -> None:
        with (
            mock.patch.object(atomic.os, "replace", side_effect=OSError(5, "denied")),
            self.assertRaises(OSError),
        ):
            atomic_write_bytes(self.target, b"x")
        self.assertEqual(list(self.tmp.iterdir()), [], "失败的写入不能留临时文件")


if __name__ == "__main__":
    unittest.main()
