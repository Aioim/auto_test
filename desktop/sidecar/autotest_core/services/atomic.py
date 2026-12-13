"""Atomic file writes.

Every service that persists state (file saves, edit backups, drafts, registry,
trust, ledger) uses the same rules:

* the temporary file is created next to the target with an unpredictable name,
  so two threads cannot collide and the rename stays on one volume;
* contents are flushed and ``fsync``-ed before the rename;
* ``os.replace`` swaps it in atomically;
* a failure removes the temporary file instead of leaving debris behind.

Why not ``tempfile.mkstemp``: on Windows CPython treats *any* ``PermissionError``
as "a directory with that name already exists" and retries while the parent
directory looks writable. When the create is truly denied (ACL, antivirus,
read-only volume, sandbox) that loop runs up to ``os.TMP_MAX`` (2**31-1 on
Windows) times at 100% CPU, so a denied save never returns and the caller's RPC
times out instead of reporting ``E_IO``. The bounded loop below keeps the retry
for genuine name collisions and surfaces the denial immediately.
"""

from __future__ import annotations

import contextlib
import os
import secrets
from pathlib import Path

__all__ = ["atomic_write_bytes", "atomic_write_text", "open_temp_file"]

#: Enough attempts for random collisions, small enough to fail fast when the
#: directory itself is not writable.
_TEMP_ATTEMPTS = 32


def open_temp_file(parent: Path, *, prefix: str, suffix: str = ".tmp") -> tuple[int, Path]:
    """Create a uniquely named temporary file inside ``parent``.

    Returns an open descriptor plus its path. Raises the underlying ``OSError``
    (``PermissionError`` for a denied directory) instead of retrying forever.
    """
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    last: OSError | None = None
    for _ in range(_TEMP_ATTEMPTS):
        candidate = parent / f"{prefix}{secrets.token_hex(8)}{suffix}"
        try:
            return os.open(candidate, flags, 0o600), candidate
        except FileExistsError as exc:  # 随机名撞车：换一个再试
            last = exc
            continue
    raise FileExistsError(
        f"无法在 {parent} 创建临时文件（尝试 {_TEMP_ATTEMPTS} 次）"
    ) from last


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` atomically (raises ``OSError`` on failure)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = open_temp_file(path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    finally:
        # After a successful replace the temporary name no longer exists; a
        # missing file here is the normal case, not an error.
        with contextlib.suppress(OSError):
            os.unlink(temp_name)


def atomic_write_text(path: Path, text: str, *, encoding: str = "utf-8") -> None:
    """Text variant of :func:`atomic_write_bytes`."""
    atomic_write_bytes(path, text.encode(encoding))
