"""On-disk caches for semantic providers that are expensive to recompute.

The cache lives where the **host** says (application data), not inside the
engine package: a packaged engine directory is read-only, and the project is
user-owned. ``scan_root`` is the project the support fingerprint is computed
from; ``cache_root`` is the writable directory that stores the entries.

The cache is content-addressed, never time-based:

* a provider entry is reused only when the *support* fingerprint matches —
  every module a test can import, the pytest config, ``.env`` / environment
  YAML and the test-data YAML that ``yaml_data`` parametrizes from;
* a case unit is reused only when its own source hash matches.

Editing one test file therefore invalidates that file only, while editing a
conftest/helper/page object (or the provider itself) invalidates everything.
``workspace.refresh`` bypasses the cache on purpose.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
import time
from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

#: Bump when the on-disk shape or the key material changes. Old files simply
#: miss and are overwritten on the next full build.
CACHE_SCHEMA = 1

CACHE_DIR = ".tmp/semantic-cache"

#: Directories that never contain collection inputs. Dot-directories
#: (``.venv`` / ``.git`` / ``.tmp`` / tool caches) are skipped as well.
EXCLUDED_DIRS = frozenset(
    {
        "__pycache__",
        "node_modules",
        "output",
        "logs",
        "backups",
        "build",
        "dist",
    }
)

#: Files whose content influences pytest collection.
CONFIG_FILES = frozenset({"pyproject.toml", "pytest.ini", "setup.cfg", "tox.ini", ".env"})

#: Test-data YAML can change parametrization through the ``yaml_data`` marker.
DATA_ROOT = "test_data"


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _digest(path: Path) -> str:
    try:
        return hashlib.sha1(path.read_bytes()).hexdigest()
    except OSError:
        return ""


#: Files modified this recently are "racily clean": Windows (and some network
#: shares) can report the *same* ``mtime_ns`` for two writes inside one clock
#: tick, so a stat that matches the cache does not prove the bytes are
#: unchanged. Every stat fast path re-hashes such a file until it ages out.
RACY_NS = 2_000_000_000


def is_racy(info: os.stat_result, *, now_ns: int | None = None) -> bool:
    """Return True when ``info`` is too fresh for its timestamp to be trusted."""
    now = time.time_ns() if now_ns is None else now_ns
    return now - info.st_mtime_ns < RACY_NS


def file_digest(path: Path) -> str:
    """Content digest for a file whose stat cannot prove it is unchanged."""
    return _digest(path)


def _support_files(scan_root: Path) -> Iterable[Path]:
    """Yield files that can influence pytest collection, in a stable order.

    ``test_*.py`` files are deliberately excluded: their own source hash keys
    the cache entry, so editing one test file must not invalidate the others.
    """
    for dirpath, dirnames, filenames in os.walk(scan_root, followlinks=False):
        dirnames[:] = sorted(name for name in dirnames if name not in EXCLUDED_DIRS and not name.startswith("."))
        for name in sorted(filenames):
            path = Path(dirpath) / name
            try:
                relative = path.relative_to(scan_root).as_posix()
            except ValueError:
                continue
            if name.endswith(".py"):
                if name.startswith("test_") or name.endswith("_test.py"):
                    continue
                yield path
            elif (
                (name.endswith(".yaml") or name.endswith(".json"))
                and (relative.startswith(f"{DATA_ROOT}/") or relative.startswith("environments/"))
            ) or relative in CONFIG_FILES:
                yield path


def support_key(
    scan_root: Path,
    cache_root: Path | None = None,
    *,
    paths: Sequence[str],
    env: str,
    provider_version: int,
) -> str:
    """Fingerprint everything a collection run depends on except the test files.

    Hashing every support file on every request is the whole cost at scale
    (10k ``test_data`` YAML files read + hashed: ~1s per case build), so the
    digest of each file is remembered next to its ``(mtime_ns, size)`` and only
    files whose stat moved are read again. The key stays content-addressed: the
    manifest only avoids re-reading bytes that provably did not change.
    """
    root = cache_root or scan_root
    digest = hashlib.sha1()
    digest.update(f"{CACHE_SCHEMA}:{provider_version}:{env}:{','.join(paths)}\n".encode())
    manifest = _read_manifest(root)
    updated: dict[str, list[Any]] = {}
    changed = False
    for path in _support_files(scan_root):
        try:
            relative = path.relative_to(scan_root).as_posix()
            info = path.stat()
        except (OSError, ValueError):
            continue
        record = manifest.get(relative)
        if (
            isinstance(record, list)
            and len(record) == 3
            and record[0] == info.st_mtime_ns
            and record[1] == info.st_size
            and isinstance(record[2], str)
            and not is_racy(info)
        ):
            file_digest = record[2]
        else:
            file_digest = _digest(path)
            changed = True
        updated[relative] = [info.st_mtime_ns, info.st_size, file_digest]
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(file_digest.encode("ascii"))
        digest.update(b"\n")
    if changed or len(updated) != len(manifest):
        _write_manifest(root, updated)
    return digest.hexdigest()[:16]


def _manifest_file(cache_root: Path) -> Path:
    return cache_root / CACHE_DIR / "support-manifest.json"


def _read_manifest(cache_root: Path) -> dict[str, list[Any]]:
    try:
        payload = json.loads(_manifest_file(cache_root).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    files = payload.get("files") if isinstance(payload, dict) else None
    return files if isinstance(files, dict) else {}


def _write_manifest(cache_root: Path, files: dict[str, list[Any]]) -> None:
    path = _manifest_file(cache_root)
    temp_path: str | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        blob = json.dumps({"schema": CACHE_SCHEMA, "files": files}, separators=(",", ":"))
        fd, temp_path = tempfile.mkstemp(prefix=".support-", suffix=".tmp", dir=str(path.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(blob)
        os.replace(temp_path, path)
        temp_path = None
    except OSError:
        # A read-only checkout must not fail a scan just because the manifest
        # could not be persisted; the next run simply re-hashes.
        pass
    finally:
        if temp_path is not None:
            with contextlib.suppress(OSError):
                os.unlink(temp_path)


def cache_file(cache_root: Path, kind: str) -> Path:
    return cache_root / CACHE_DIR / f"{kind}.json"


def read(cache_root: Path, kind: str, key: str) -> dict[str, Any] | None:
    """Return the cached payload when its key matches; any damage means a miss."""
    path = cache_file(cache_root, kind)
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("schema") != CACHE_SCHEMA or payload.get("key") != key:
        return None
    if not isinstance(payload.get("units"), dict):
        return None
    return payload


def write(
    cache_root: Path,
    kind: str,
    key: str,
    units: dict[str, Any],
    *,
    meta: dict[str, Any] | None = None,
) -> None:
    """Atomically persist one provider cache; failure is never fatal."""
    path = cache_file(cache_root, kind)
    payload = {
        "schema": CACHE_SCHEMA,
        "key": key,
        "savedAt": _now_iso(),
        "meta": meta or {},
        "units": units,
    }
    temp_path: str | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # ``json.dump`` streams through ``_iterencode`` and issues one ``write``
        # per token: for a 12MB data cache that is ~2.5M tiny writes (~1.5s).
        # Encoding once and writing the finished string is two orders of
        # magnitude cheaper for the same bytes.
        blob = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        fd, temp_path = tempfile.mkstemp(prefix=f".{kind}-", suffix=".tmp", dir=str(path.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(blob)
        os.replace(temp_path, path)
        temp_path = None
    except OSError:
        # A read-only checkout or a full disk must not fail a scan.
        pass
    finally:
        if temp_path is not None:
            with contextlib.suppress(OSError):
                os.unlink(temp_path)


def invalidate(cache_root: Path, kind: str | None = None) -> None:
    """Delete one (or every) cache file; used by an explicit refresh."""
    if kind is not None:
        with contextlib.suppress(OSError):
            cache_file(cache_root, kind).unlink()
        return
    with contextlib.suppress(OSError):
        for path in (cache_root / CACHE_DIR).glob("*.json"):
            path.unlink()


__all__ = [
    "CACHE_DIR",
    "CACHE_SCHEMA",
    "cache_file",
    "file_digest",
    "invalidate",
    "is_racy",
    "read",
    "support_key",
    "write",
]
