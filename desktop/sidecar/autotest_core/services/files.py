"""File service: normalized reads, stats, hashes and a small content cache.

This is the sidecar's equivalent of VS Code's ``IFileService``: every path is
validated against a named root, text reads are decoded consistently, and errors
become stable ``E_*`` tokens instead of raw ``OSError`` messages.

Writes are opt-in: the desktop client may save through ``fs.writeText`` only
inside an ``authoring`` root, with an optimistic content version, an EOL policy
and an atomic replace. The engine package stays read-only.
"""

from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import os
import stat as stat_module
import time
from collections import OrderedDict
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath
from threading import Lock
from typing import Any

from . import textio
from .atomic import atomic_write_bytes, open_temp_file

MAX_READ_BYTES = 2 * 1024 * 1024
MAX_WRITE_BYTES = 2 * 1024 * 1024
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
        evidence: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.stage = stage
        self.detail = detail
        # 前端要按「能做什么」而不是解析中文文案来出按钮：只读可以替用户取消，
        # 目录不可写只能换位置，被占用只能等他关程序。
        self.evidence = evidence


_OS_REASONS = {
    3: "路径不存在",  # ERROR_PATH_NOT_FOUND
    5: "没有写权限",  # ERROR_ACCESS_DENIED
    13: "没有写权限",  # EACCES
    28: "磁盘空间不足",  # ENOSPC
    32: "文件被其他程序占用",  # ERROR_SHARING_VIOLATION
    112: "磁盘空间不足",  # ERROR_DISK_FULL
}


def _os_reason(exc: OSError) -> str:
    """把 Windows/errno 的原始错误折成一句人能读的原因。

    前端只能显示 message，所以「写入失败」必须带上原因，否则用户只看到路径，
    分不清是权限、占用还是空间不足。
    """
    winerror = getattr(exc, "winerror", None)
    if winerror in _OS_REASONS:
        return _OS_REASONS[winerror]
    if exc.errno in _OS_REASONS:
        return _OS_REASONS[exc.errno]
    return exc.strerror or type(exc).__name__


#: 一次被拒绝的原子写最多补两次。同步盘、杀毒扫描、刚关掉的编辑器通常只占用
#: 几十毫秒；补两次既覆盖了这种抖动，又不会让真正没权限的保存等太久。
_WRITE_RETRY_DELAYS = (0.05, 0.15)

#: ``ERROR_ACCESS_DENIED`` / ``EACCES``。Windows 对「文件只读」「目录建不了
#: 临时文件」「目标被别的程序占着（没有 FILE_SHARE_DELETE）」返回的是同一个
#: 错误码，所以文案必须自己分辨，否则用户会被引去改根本没问题的权限。
_ACCESS_DENIED = frozenset({5, 13})


def _is_access_denied(exc: OSError) -> bool:
    return getattr(exc, "winerror", None) in _ACCESS_DENIED or exc.errno in _ACCESS_DENIED


def _is_read_only(path: Path) -> bool:
    """``FILE_ATTRIBUTE_READONLY`` 在 st_mode 上表现为「没有属主写位」。"""
    try:
        return not path.stat().st_mode & stat_module.S_IWUSR
    except OSError:
        return False


def _directory_takes_files(directory: Path) -> bool:
    """用保存本身那套「同目录建临时文件」探一下目录，只在失败路径调用。"""
    try:
        descriptor, probe = open_temp_file(directory, prefix=".write-probe-")
    except OSError:
        return False
    try:
        os.close(descriptor)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(probe)
    return True


def _write_failure(target: Path, exc: OSError) -> tuple[str, dict[str, Any]]:
    """把一次写入拒绝翻成「用户能动手的原因 + 结构化证据」。

    ``os.replace`` 在 Windows 上对三种互不相关的情况都返回
    ``ERROR_ACCESS_DENIED``：目标是只读文件、目录建不了临时文件、目标正被
    别的程序以「不含删除共享」的方式打开（记事本、Excel、同步盘、杀毒扫描）。
    前两种便宜且可以证实，剩下的按「被占用」说明——比笼统说「没有写权限」
    更能把用户引到正确的动作上。
    """
    if not _is_access_denied(exc):
        return _os_reason(exc), {}
    read_only = _is_read_only(target)
    evidence: dict[str, Any] = {"readOnly": read_only}
    if read_only:
        return "文件是只读的，取消只读属性后再保存", evidence
    parent_writable = _directory_takes_files(target.parent)
    evidence["parentWritable"] = parent_writable
    if not parent_writable:
        return "目录没有写权限", evidence
    evidence["occupied"] = True
    return "文件正被其他程序占用（记事本、Excel、同步盘或杀毒扫描），关闭后重试", evidence


def _clear_read_only(path: Path) -> bool:
    """去掉只读属性（Windows 上是 ``FILE_ATTRIBUTE_READONLY``）。只读是唯一
    「应用自己能替用户解决」的写入失败。"""
    try:
        mode = path.stat().st_mode
        os.chmod(path, mode | stat_module.S_IWUSR)
    except OSError:
        return False
    return True


def _atomic_write_with_retry(target: Path, raw: bytes) -> None:
    """原子写入；只对「被拒绝」重试，其余错误立即冒泡。

    只读文件、只读目录、磁盘写满在每次重试里都会同样失败，重试只会推迟真正的
    错误提示，所以它们直接抛出。
    """
    for delay in (*_WRITE_RETRY_DELAYS, None):
        try:
            atomic_write_bytes(target, raw)
            return
        except OSError as exc:
            if delay is None or not _is_access_denied(exc):
                raise
            time.sleep(delay)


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
        self.max_write_bytes = MAX_WRITE_BYTES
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
        decoded = textio.decode(raw)
        payload = {
            "path": relative,
            # 线上文本恒为 LF：版本按归一后的文本算，写回时也按同一口径，
            # 否则「保存完紧接着的下一次保存」会撞 E_CONFLICT。
            "version": textio.text_version(decoded.text),
            "size": len(raw),
            "mtimeMs": int(info.st_mtime * 1000),
            "eol": decoded.eol,
            "text": decoded.text,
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

    # -- writes -----------------------------------------------------------
    def write_text(
        self,
        root: str,
        path: str,
        text: str,
        *,
        expected_version: str | None = None,
        clear_read_only: bool = False,
    ) -> dict[str, Any]:
        """Write ``text`` atomically with optimistic locking (doc §4.7).

        The caller must have validated the path against the write policy; this
        method only owns CAS, encoding, line endings and atomicity.

        ``text`` 是 ``read_text`` 口径的 LF 文本（含 CR 也会先归一）。换行符与
        BOM 不属于客户端：这里读一遍被覆盖的文件，按它的逐行换行恢复，BOM 原样
        写回；新文件则统一 LF、无 BOM。``expected_version`` 是同一份 LF 文本的
        version，不一致是 ``E_CONFLICT``（``detail`` 是当前版本）。

        ``clear_read_only`` 由前端在用户点了「去掉只读并重试」时传 true：只读是
        ``ERROR_ACCESS_DENIED`` 里唯一我们能当场替用户解决的一种，其余两种
        （目录不可写、被别的程序占用）只能报告并让用户自己处理。
        """
        target, relative = self.resolve(root, path)
        if target.is_dir():
            raise FileError("E_NOT_DIR", f"不是普通文件：{relative}", stage="write")

        previous: textio.DecodedText | None = None
        if target.is_file():
            try:
                previous_raw = target.read_bytes()
            except OSError as exc:
                raise self._io_error(target, exc) from exc
            if b"\x00" in previous_raw[:BINARY_SNIFF_BYTES]:
                raise FileError(
                    "E_BINARY",
                    f"二进制文件无法按文本写入：{relative}",
                    stage="write",
                )
            if len(previous_raw) > self.max_read_bytes:
                raise FileError(
                    "E_TOO_LARGE",
                    f"文件超过读取上限（{self.max_read_bytes} 字节）：{relative}",
                    stage="write",
                    detail=str(len(previous_raw)),
                )
            previous = textio.decode(previous_raw)

        current = textio.text_version(previous.text) if previous is not None else None
        if expected_version and expected_version != current:
            raise FileError(
                "E_CONFLICT",
                f"文件已被其他窗口修改：{relative}",
                stage="conflict",
                detail=current,
            )

        normalized = textio.normalize_newlines(text)
        body = textio.restore_endings(normalized, previous)
        use_bom = previous is not None and previous.bom
        raw = (textio.UTF8_BOM if use_bom else b"") + body.encode("utf-8")
        if len(raw) > self.max_write_bytes:
            raise FileError(
                "E_TOO_LARGE",
                f"内容超过写入上限（{self.max_write_bytes} 字节）：{relative}",
                stage="write",
                detail=str(len(raw)),
            )
        try:
            try:
                _atomic_write_with_retry(target, raw)
            except OSError:
                if not (clear_read_only and _is_read_only(target)):
                    raise
                if not _clear_read_only(target):
                    raise
                # 属性清掉后再写一次；这次再失败就走下面的统一分类。
                _atomic_write_with_retry(target, raw)
        except OSError as exc:
            reason, evidence = _write_failure(target, exc)
            raise FileError(
                "E_IO",
                f"写入失败：{relative}（{reason}）",
                stage="io",
                detail=str(exc),
                evidence=evidence,
            ) from exc
        self._cache_clear(root, relative)
        return {
            "path": relative,
            # 与下一次 ``read_text`` 的口径一致：对落盘内容的 LF 视图取 hash。
            "version": textio.text_version(normalized),
            "size": len(raw),
            "eol": textio.eol_of(body),
            "writtenAt": int(target.stat().st_mtime * 1000),
        }

    def _cache_clear(self, root: str, relative: str) -> None:
        with self._lock:
            entry = self._cache.pop((root, relative), None)
            if entry is not None:
                self._cache_size -= int(entry["payload"].get("size") or 0)

    # -- internals --------------------------------------------------------
    def _io_error(self, path: Path, exc: OSError) -> FileError:
        return FileError(
            "E_IO", f"读取失败：{path}（{_os_reason(exc)}）", stage="io", detail=str(exc)
        )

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
            raw = target.read_bytes()
        except OSError:
            return None
        # ``stat.version`` must agree with ``read_text.version``: the LF view of
        # the decoded, BOM-stripped text.
        return textio.text_version(textio.decode(raw).text)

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
