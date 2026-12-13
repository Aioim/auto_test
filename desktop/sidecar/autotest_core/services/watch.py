"""Polling file watcher.

The sidecar must stay standard-library only, so instead of ``watchdog`` it
fingerprints registered roots with ``(st_mtime_ns, st_size)`` and diffs the
result. Bursts of writes are coalesced into one batch after a short debounce,
which is what the semantic layer needs: one recompute per save, not one per
byte.

The watcher is deliberately dumb: it does not know what a change means. The
workspace service maps paths to providers.
"""

from __future__ import annotations

import fnmatch
import logging
import os
import stat as stat_module
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger("autotest_core.watch")

DEFAULT_INTERVAL_MS = 800
DEFAULT_DEBOUNCE_MS = 350
DEFAULT_MAX_PENDING = 5000
DEFAULT_MAX_ENTRIES = 20000

DEFAULT_EXCLUDE_DIRS = frozenset(
    {
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".venv",
        ".git",
        "node_modules",
        ".browser_cache",
        ".tmp",
        # 项目配置的生成物与编辑备份都在这里：不是测试数据。
        ".autotest",
    }
)


@dataclass(frozen=True)
class WatchSpec:
    """One watched root, filtered by exact files, prefixes or names."""

    name: str
    root: Path
    extensions: tuple[str, ...] = ()
    include_names: tuple[str, ...] = ()
    exact_files: tuple[str, ...] = ()
    include_prefixes: tuple[str, ...] = ()
    #: Walk only these subdirectories of ``root`` instead of the whole tree.
    #: Paths stay relative to ``root`` so invalidation is unchanged.
    subdirs: tuple[str, ...] = ()
    exclude_dirs: frozenset[str] = DEFAULT_EXCLUDE_DIRS
    max_entries: int = DEFAULT_MAX_ENTRIES

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "root": str(self.root),
            "extensions": list(self.extensions),
            "includeNames": list(self.include_names),
            "exactFiles": list(self.exact_files),
            "includePrefixes": list(self.include_prefixes),
            "subdirs": list(self.subdirs),
        }


@dataclass(frozen=True)
class FileChange:
    root: str
    path: str
    kind: str  # created | changed | deleted
    mtime_ns: int | None = None
    size: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "root": self.root,
            "path": self.path,
            "kind": self.kind,
            "mtimeMs": None if self.mtime_ns is None else self.mtime_ns // 1_000_000,
            "size": self.size,
        }


BatchCallback = Callable[[list[FileChange], bool], None]


class PollingWatcher:
    """One background thread; ``poll_once``/``drain`` are available for tests."""

    def __init__(
        self,
        specs: Iterable[WatchSpec],
        *,
        interval_ms: int = DEFAULT_INTERVAL_MS,
        debounce_ms: int = DEFAULT_DEBOUNCE_MS,
        max_pending: int = DEFAULT_MAX_PENDING,
        on_batch: BatchCallback | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.specs = tuple(specs)
        self.interval = max(0.2, interval_ms / 1000)
        self.debounce = max(0.0, debounce_ms / 1000)
        self.max_pending = max(1, max_pending)
        self.on_batch = on_batch
        self._clock = clock

        self._seen: dict[tuple[str, str], tuple[int, int]] = {}
        self._pending: OrderedDict[tuple[str, str], FileChange] = OrderedDict()
        self._deadline: float | None = None
        self._truncated = False
        self._seq = 0
        self._last_event_at: float | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # -- lifecycle --------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="autotest-watch",
            daemon=True,
        )
        self._thread.start()

    def prime(self) -> None:
        """Snapshot the current tree without queueing "created" events.

        The baseline semantic build already covers everything that exists, so
        the first real poll must not re-announce the whole repository.
        """
        current: dict[tuple[str, str], tuple[int, int]] = {}
        for spec in self.specs:
            found, _ = self._scan(spec)
            for relative, fingerprint in found.items():
                current[(spec.name, relative)] = fingerprint
        with self._lock:
            self._seen = current
            self._pending.clear()
            self._truncated = False
            self._deadline = None

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2)
        self._thread = None

    @property
    def watching(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "watching": self.watching,
                "intervalMs": int(self.interval * 1000),
                "debounceMs": int(self.debounce * 1000),
                "seq": self._seq,
                "pending": len(self._pending),
                "truncated": self._truncated,
                "lastEventAt": self._last_event_at,
                "roots": [spec.describe() for spec in self.specs],
            }

    # -- polling ----------------------------------------------------------
    def poll_once(self) -> list[FileChange]:
        """Scan every spec, diff against the previous scan, queue changes."""
        current: dict[tuple[str, str], tuple[int, int]] = {}
        scan_truncated = False
        for spec in self.specs:
            found, truncated = self._scan(spec)
            scan_truncated = scan_truncated or truncated
            for relative, fingerprint in found.items():
                current[(spec.name, relative)] = fingerprint

        changes: list[FileChange] = []
        with self._lock:
            for key, fingerprint in current.items():
                previous = self._seen.get(key)
                relative = key[1]
                if previous is None:
                    changes.append(
                        FileChange(
                            root=key[0],
                            path=relative,
                            kind="created",
                            mtime_ns=fingerprint[0],
                            size=fingerprint[1],
                        )
                    )
                elif previous != fingerprint:
                    changes.append(
                        FileChange(
                            root=key[0],
                            path=relative,
                            kind="changed",
                            mtime_ns=fingerprint[0],
                            size=fingerprint[1],
                        )
                    )
            for key in set(self._seen) - set(current):
                changes.append(FileChange(root=key[0], path=key[1], kind="deleted"))
            self._seen = current

            if scan_truncated:
                self._truncated = True
            for change in changes:
                key = (change.root, change.path)
                if key not in self._pending and len(self._pending) >= self.max_pending:
                    self._truncated = True
                    continue
                self._pending[key] = change
            if changes or scan_truncated:
                self._deadline = self._clock() + self.debounce
        return changes

    def drain(self) -> tuple[list[FileChange], bool]:
        """Return the coalesced batch and reset the debounce window."""
        with self._lock:
            if not self._pending and not self._truncated:
                return [], False
            changes = list(self._pending.values())
            self._pending.clear()
            truncated = self._truncated
            self._truncated = False
            self._deadline = None
            self._seq += 1
            self._last_event_at = self._clock()
            return changes, truncated

    # -- internals --------------------------------------------------------
    def _loop(self) -> None:
        next_poll = self._clock()
        while not self._stop.is_set():
            now = self._clock()
            if now >= next_poll:
                try:
                    self.poll_once()
                except Exception:  # noqa: BLE001 - watcher thread boundary
                    logger.exception("watch poll failed")
                next_poll = self._clock() + self.interval

            with self._lock:
                deadline = self._deadline
            now = self._clock()
            if deadline is not None and now >= deadline:
                changes, truncated = self.drain()
                if (changes or truncated) and self.on_batch is not None:
                    try:
                        self.on_batch(changes, truncated)
                    except Exception:  # noqa: BLE001 - never kill the watcher
                        logger.exception("watch batch handler failed")
                next_poll = max(next_poll, self._clock() + self.interval)

            with self._lock:
                deadline = self._deadline
            wake_at = next_poll if deadline is None else min(next_poll, deadline)
            self._stop.wait(max(0.01, wake_at - self._clock()))

    def _scan(self, spec: WatchSpec) -> tuple[dict[str, tuple[int, int]], bool]:
        files: dict[str, tuple[int, int]] = {}
        truncated = False

        def add(relative: str, info: os.stat_result | None = None) -> bool:
            nonlocal truncated
            if info is None:
                try:
                    info = (spec.root / relative).stat()
                except OSError:
                    return True
            if not stat_module.S_ISREG(info.st_mode):
                return True
            files[relative] = (info.st_mtime_ns, info.st_size)
            if len(files) > spec.max_entries:
                truncated = True
                return False
            return True

        for relative in spec.exact_files:
            add(relative)
        for prefix in spec.include_prefixes:
            if self._walk(spec, spec.root / prefix, files, add):
                truncated = True
                break
        for subdir in spec.subdirs:
            if self._walk(spec, spec.root / subdir, files, add):
                truncated = True
                break

        walk_root = bool(
            (spec.extensions or spec.include_names or not spec.exact_files)
            and not spec.include_prefixes
            and not spec.subdirs
        )
        if walk_root and not truncated:
            truncated = self._walk(spec, spec.root, files, add)
        return files, truncated

    def _walk(
        self,
        spec: WatchSpec,
        base: Path,
        files: dict[str, tuple[int, int]],
        add: Callable[[str], bool],
    ) -> bool:
        """Walk ``base`` and record ``(relative, (mtime_ns, size))``; True = truncated.

        The hot loop avoids ``pathlib`` on purpose: at 10k files the per-file
        ``Path`` construction + ``relative_to`` + fresh extension tuple cost
        more than the ``stat`` itself, and the watcher pays it every poll.
        """
        if not base.exists():
            return False
        if base.is_file():
            relative = base.relative_to(spec.root).as_posix()
            if self._matches(spec, relative):
                add(relative)
            return False
        root = os.path.abspath(str(spec.root))
        walk_base = os.path.abspath(str(base))
        extensions = tuple(ext.lower() for ext in spec.extensions)
        patterns = spec.include_names
        for dirpath, dirnames, filenames in os.walk(walk_base, followlinks=False):
            dirnames[:] = [name for name in dirnames if name not in spec.exclude_dirs and not name.startswith("~$")]
            prefix = dirpath[len(root) :].replace("\\", "/").strip("/")
            for name in filenames:
                relative = f"{prefix}/{name}" if prefix else name
                if patterns:
                    if not any(fnmatch.fnmatch(name, pattern) for pattern in patterns):
                        continue
                elif extensions and not relative.lower().endswith(extensions):
                    # No extension filter means "every file" (used by the
                    # results-directory prefix spec); the old unconditional
                    # ``endswith(())`` check made that spec match nothing.
                    continue
                try:
                    info = os.stat(os.path.join(dirpath, name))
                except OSError:
                    continue
                if not stat_module.S_ISREG(info.st_mode):
                    continue
                files[relative] = (info.st_mtime_ns, info.st_size)
                if len(files) > spec.max_entries:
                    return True
        return False

    @staticmethod
    def _matches(spec: WatchSpec, relative: str) -> bool:
        name = relative.rsplit("/", 1)[-1]
        under_prefix = any(relative.startswith(prefix) for prefix in spec.include_prefixes)
        if under_prefix:
            if not spec.include_names:
                return True
            return any(fnmatch.fnmatch(name, pattern) for pattern in spec.include_names)
        if spec.extensions and not relative.lower().endswith(tuple(ext.lower() for ext in spec.extensions)):
            return False
        if spec.include_names:
            return any(fnmatch.fnmatch(name, pattern) for pattern in spec.include_names)
        return bool(spec.extensions)


__all__ = [
    "DEFAULT_DEBOUNCE_MS",
    "DEFAULT_EXCLUDE_DIRS",
    "DEFAULT_INTERVAL_MS",
    "FileChange",
    "PollingWatcher",
    "WatchSpec",
]
