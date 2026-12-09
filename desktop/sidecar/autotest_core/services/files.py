"""File service: normalized reads, stats, hashes and a small content cache.

This is the sidecar's equivalent of VS Code's ``IFileService``: every path is
validated against a named root, text reads are decoded consistently, and errors
become stable ``E_*`` tokens instead of raw ``OSError`` messages.

Read-only on purpose: the desktop client only displays repository data today.
A write path can be added behind a new capability when the product needs it.
"""

from __future__ import annotations

import fnmatch
import hashlib
import stat as stat_module
from collections import OrderedDict
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath
from threading import Lock
from typing import Any

MAX_READ_BYTES = 2 * 1024 * 1024
MAX_LIST_LIMIT = 5000
DEFAULT_CACHE_ENTRIES = 64
DEFAULT_CACHE_BYTES = 8 * 1024 * 1024
BINARY_SNIFF_BYTES = 8192
HASH_CHUNK = 1024 * 1024


class FileError(RuntimeError):
    """A file operation failed with a frontend-facing error code."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        stage: str = "read",
        detail: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.stage = stage
        self.detail = detail


def _eol_of(text: str) -> str:
    if "\r\n" in text:
        return "crlf"
    if "\r" in text:
        return "cr"
    return "lf"


class FileService:
    """Validated access to a fixed set of named roots (``engine`` / ``project``)."""

    def __init__(
        self,
        roots: Mapping[str, Path],
        *,
        max_read_bytes: int = MAX_READ_BYTES,
        cache_entries: int = DEFAULT_CACHE_ENTRIES,
        cache_bytes: int = DEFAULT_CACHE_BYTES,
    ) -> None:
        self._roots: dict[str, Path] = {name: path.expanduser().resolve() for name, path in roots.items() if path}
        self.max_read_bytes = max(1, max_read_bytes)
        self._cache_entries = max(1, cache_entries)
        self._cache_bytes = max(1024, cache_bytes)
        self._cache: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()
        self._cache_size = 0
        self._lock = Lock()

    # -- paths ------------------------------------------------------------
    def roots(self) -> list[str]:
        return sorted(self._roots)

    def resolve(self, root: str, path: str) -> tuple[Path, str]:
        """Resolve a root-relative POSIX path; reject escapes and absolutes."""
        base = self._roots.get(root)
        if base is None:
            raise FileError("E_INVALID_PATH", f"未知的根：{root}", stage="resolve")
        raw = (path or ".").replace("\\", "/").strip()
        if not raw or "\x00" in raw:
            raise FileError("E_INVALID_PATH", "路径为空或包含非法字符", stage="resolve")
        if raw.startswith("/") or (len(raw) >= 2 and raw[1] == ":"):
            raise FileError("E_OUTSIDE_ROOT", f"只接受相对路径：{path}", stage="resolve")
        pure = PurePosixPath(raw)
        if any(part == ".." for part in pure.parts):
            raise FileError("E_OUTSIDE_ROOT", f"路径不能越出根目录：{path}", stage="resolve")
        candidate = (base / Path(*pure.parts)).resolve()
        try:
            relative = candidate.relative_to(base)
        except ValueError as exc:
            raise FileError(
                "E_OUTSIDE_ROOT",
                f"路径越出根目录：{path}",
                stage="resolve",
                detail=str(exc),
            ) from exc
        return candidate, relative.as_posix()

    # -- stats / hashes ---------------------------------------------------
    def stat(self, root: str, path: str) -> dict[str, Any]:
        target, relative = self.resolve(root, path)
        try:
            info = target.stat()
        except FileNotFoundError:
            return {
                "path": relative,
                "exists": False,
                "kind": None,
                "size": 0,
                "mtimeMs": None,
                "version": None,
            }
        except OSError as exc:
            raise self._io_error(target, exc) from exc

        if stat_module.S_ISREG(info.st_mode):
            kind = "file"
        elif stat_module.S_ISDIR(info.st_mode):
            kind = "dir"
        else:
            kind = "other"
        version = None
        if kind == "file" and info.st_size <= self.max_read_bytes:
            version = self._version_for(root, relative, info.st_mtime_ns, info.st_size, target)
        return {
            "path": relative,
            "exists": True,
            "kind": kind,
            "size": info.st_size,
            "mtimeMs": int(info.st_mtime * 1000),
            "version": version,
        }

    def read_hash(self, root: str, path: str) -> str | None:
        target, _ = self.resolve(root, path)
        try:
            return self._hash_file(target)
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise self._io_error(target, exc) from exc

    # -- text -------------------------------------------------------------
    def read_text(self, root: str, path: str) -> dict[str, Any]:
        target, relative = self.resolve(root, path)
        try:
            info = target.stat()
        except FileNotFoundError as exc:
            raise FileError("E_NOT_FOUND", f"文件不存在：{relative}", stage="read") from exc
        except OSError as exc:
            raise self._io_error(target, exc) from exc
        if not stat_module.S_ISREG(info.st_mode):
            raise FileError("E_NOT_DIR", f"不是普通文件：{relative}", stage="read")
        if info.st_size > self.max_read_bytes:
            raise FileError(
                "E_TOO_LARGE",
                f"文件超过读取上限（{self.max_read_bytes} 字节）：{relative}",
                stage="read",
                detail=str(info.st_size),
            )

        cached = self._cache_get(root, relative, info.st_mtime_ns, info.st_size)
        if cached is not None:
            return cached

        try:
            raw = target.read_bytes()
        except OSError as exc:
            raise self._io_error(target, exc) from exc
        if b"\x00" in raw[:BINARY_SNIFF_BYTES]:
            raise FileError("E_BINARY", f"二进制文件无法按文本读取：{relative}", stage="read")
        text = raw.decode("utf-8", errors="replace").lstrip("\ufeff")
        payload = {
            "path": relative,
            # Keep the version aligned with semantic ``sourceHash`` (which is
            # computed on the BOM-stripped text), otherwise BOM files would
            # look stale forever in the lazy source cache.
            "version": hashlib.sha1(text.encode()).hexdigest()[:16],
            "size": len(raw),
            "mtimeMs": int(info.st_mtime * 1000),
            "eol": _eol_of(text),
            "text": text,
        }
        self._cache_put(root, relative, info.st_mtime_ns, info.st_size, payload)
        return payload

    def list(
        self,
        root: str,
        path: str = ".",
        *,
        recursive: bool = False,
        globs: Iterable[str] = (),
        limit: int = MAX_LIST_LIMIT,
    ) -> dict[str, Any]:
        target, relative = self.resolve(root, path)
        try:
            info = target.stat()
        except FileNotFoundError as exc:
            raise FileError("E_NOT_FOUND", f"目录不存在：{relative}", stage="list") from exc
        except OSError as exc:
            raise self._io_error(target, exc) from exc
        if not stat_module.S_ISDIR(info.st_mode):
            raise FileError("E_NOT_DIR", f"不是目录：{relative}", stage="list")

        patterns = tuple(globs)
        capped = max(1, min(limit, MAX_LIST_LIMIT))
        entries: list[dict[str, Any]] = []
        truncated = False
        try:
            walker = target.rglob("*") if recursive else target.iterdir()
            for child in walker:
                try:
                    child_info = child.stat()
                except OSError:
                    continue
                child_rel = child.relative_to(target).as_posix()
                if patterns and not any(fnmatch.fnmatch(child_rel, item) for item in patterns):
                    continue
                kind = (
                    "file"
                    if stat_module.S_ISREG(child_info.st_mode)
                    else "dir"
                    if stat_module.S_ISDIR(child_info.st_mode)
                    else "other"
                )
                entries.append(
                    {
                        "path": child_rel,
                        "kind": kind,
                        "size": child_info.st_size,
                        "mtimeMs": int(child_info.st_mtime * 1000),
                    }
                )
                if len(entries) >= capped:
                    truncated = True
                    break
        except OSError as exc:
            raise self._io_error(target, exc) from exc
        entries.sort(key=lambda item: item["path"])
        return {"path": relative, "entries": entries, "truncated": truncated}

    # -- internals --------------------------------------------------------
    def _io_error(self, path: Path, exc: OSError) -> FileError:
        return FileError("E_IO", f"读取失败：{path}", stage="io", detail=str(exc))

    def _hash_file(self, path: Path) -> str:
        digest = hashlib.sha1()
        with path.open("rb") as handle:
            while chunk := handle.read(HASH_CHUNK):
                digest.update(chunk)
        return digest.hexdigest()[:16]

    def _version_for(
        self,
        root: str,
        relative: str,
        mtime_ns: int,
        size: int,
        target: Path,
    ) -> str | None:
        cached = self._cache_get(root, relative, mtime_ns, size)
        if cached is not None:
            return str(cached["version"])
        try:
            return self._hash_file(target)
        except OSError:
            return None

    def _cache_get(
        self,
        root: str,
        relative: str,
        mtime_ns: int,
        size: int,
    ) -> dict[str, Any] | None:
        key = (root, relative)
        with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                return None
            if entry["mtime_ns"] != mtime_ns or entry["size"] != size:
                return None
            self._cache.move_to_end(key)
            return dict(entry["payload"])

    def _cache_put(
        self,
        root: str,
        relative: str,
        mtime_ns: int,
        size: int,
        payload: dict[str, Any],
    ) -> None:
        key = (root, relative)
        with self._lock:
            old = self._cache.pop(key, None)
            if old is not None:
                self._cache_size -= int(old["payload"].get("size") or 0)
            self._cache[key] = {
                "mtime_ns": mtime_ns,
                "size": size,
                "payload": dict(payload),
            }
            self._cache_size += int(payload.get("size") or 0)
            while self._cache and (len(self._cache) > self._cache_entries or self._cache_size > self._cache_bytes):
                _, evicted = self._cache.popitem(last=False)
                self._cache_size -= int(evicted["payload"].get("size") or 0)


__all__ = ["BINARY_SNIFF_BYTES", "FileError", "FileService", "MAX_READ_BYTES"]
