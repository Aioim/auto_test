"""PollingWatcher: diffing, filters, coalescing and lifecycle."""

from __future__ import annotations

import os
import unittest
from pathlib import Path

from autotest_core.services.watch import FileChange, PollingWatcher, WatchSpec

from .helpers import new_temp_dir


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class PollingWatcherTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = new_temp_dir()
        self.root = self.tmp / "engine"
        self.root.mkdir(parents=True, exist_ok=True)
        self.clock = FakeClock()

    def _spec(self, **overrides) -> WatchSpec:
        options = {
            "name": "tests",
            "root": self.root,
            "extensions": (".py",),
        }
        options.update(overrides)
        return WatchSpec(**options)

    def _watcher(self, specs, **overrides) -> PollingWatcher:
        options = {
            "interval_ms": 500,
            "debounce_ms": 100,
            "max_pending": 100,
            "clock": self.clock,
        }
        options.update(overrides)
        return PollingWatcher(specs, **options)

    def _write(self, relative: str, payload: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(payload, encoding="utf-8")
        return path

    def test_create_modify_delete_cycle(self) -> None:
        watcher = self._watcher([self._spec()])

        self._write("tests/unit/test_a.py", "a")
        created = watcher.poll_once()
        self.assertEqual(
            [(change.path, change.kind) for change in created],
            [("tests/unit/test_a.py", "created")],
        )
        self.assertEqual(watcher.poll_once(), [])

        path = self._write("tests/unit/test_a.py", "a-longer")
        changed = watcher.poll_once()
        self.assertEqual(
            [(change.path, change.kind) for change in changed],
            [("tests/unit/test_a.py", "changed")],
        )

        path.unlink()
        deleted = watcher.poll_once()
        self.assertEqual(
            [(change.path, change.kind) for change in deleted],
            [("tests/unit/test_a.py", "deleted")],
        )

    def test_ignored_directories_and_extensions(self) -> None:
        watcher = self._watcher([self._spec()])
        self._write("tests/__pycache__/test_cache.py", "ignored")
        self._write("tests/unit/notes.txt", "ignored")
        self._write("tests/unit/test_ok.py", "ok")

        changes = watcher.poll_once()

        self.assertEqual([change.path for change in changes], ["tests/unit/test_ok.py"])

    def test_exact_files_spec(self) -> None:
        watcher = self._watcher(
            [
                WatchSpec(
                    name="junit",
                    root=self.root,
                    exact_files=("output/junit.xml",),
                )
            ]
        )
        self._write("output/junit.xml", "<testsuite />")
        self._write("output/other.xml", "<testsuite />")

        changes = watcher.poll_once()

        self.assertEqual([change.path for change in changes], ["output/junit.xml"])

    def test_include_names_spec(self) -> None:
        watcher = self._watcher(
            [
                WatchSpec(
                    name="allure",
                    root=self.root,
                    include_names=("*-result.json", "environment.properties"),
                )
            ]
        )
        self._write("output/allure-results/a-result.json", "{}")
        self._write("output/allure-results/a-container.json", "{}")
        self._write("output/allure-results/attachment.txt", "x")

        changes = watcher.poll_once()

        self.assertEqual([change.path for change in changes], ["output/allure-results/a-result.json"])

    def test_drain_returns_coalesced_batch_and_seq(self) -> None:
        watcher = self._watcher([self._spec()])
        self._write("a.py", "a")
        self._write("b.py", "b")
        watcher.poll_once()

        changes, truncated = watcher.drain()

        self.assertFalse(truncated)
        self.assertEqual(sorted(change.path for change in changes), ["a.py", "b.py"])
        self.assertEqual(watcher.status()["seq"], 1)
        self.assertEqual(watcher.drain(), ([], False))

    def test_subdir_spec_walks_only_that_subtree(self) -> None:
        watcher = self._watcher([self._spec(subdirs=("tests",))])
        self._write("tests/unit/test_ok.py", "ok")
        self._write("tests/unit/notes.txt", "ignored")
        self._write("src/test_outside.py", "outside")

        changes = watcher.poll_once()

        self.assertEqual([change.path for change in changes], ["tests/unit/test_ok.py"])

    def test_pending_truncation(self) -> None:
        watcher = self._watcher([self._spec()], max_pending=2)
        for index in range(4):
            self._write(f"test_{index}.py", str(index))

        watcher.poll_once()
        changes, truncated = watcher.drain()

        self.assertTrue(truncated)
        self.assertEqual(len(changes), 2)

    def test_start_stop_is_idempotent(self) -> None:
        delivered: list[tuple[list[FileChange], bool]] = []
        watcher = PollingWatcher(
            [self._spec()],
            interval_ms=50,
            debounce_ms=0,
            on_batch=lambda changes, truncated: delivered.append((changes, truncated)),
            clock=self.clock,
        )
        watcher.start()
        watcher.start()
        self.assertTrue(watcher.status()["watching"])
        watcher.stop()
        watcher.stop()
        self.assertFalse(watcher.status()["watching"])

    def test_scan_does_not_follow_symlinked_directories(self) -> None:
        if not hasattr(os, "symlink"):
            self.skipTest("symlink 不可用")
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "test_secret.py").write_text("x", encoding="utf-8")
        link = self.root / "link"
        try:
            os.symlink(outside, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlink 不可用")

        watcher = self._watcher([self._spec()])
        changes = watcher.poll_once()

        self.assertEqual(changes, [])


if __name__ == "__main__":
    unittest.main()
