"""JUnit XML parser producing normalized result entries.

Result files are *inputs*: the ledger stores the joined outcome, not a pointer
to the adapter's format. This parser is therefore the only place that knows
JUnit's XML shape.

Normalized entry::

    {
      "resultKeys": ["junit:<classname>#<name>"],
      "title": "<name>",
      "classname": "...",
      "file": "pkg/user_test.go" | null,
      "status": "passed|failed|skipped|error|unknown",
      "durationMs": 1200,
      "message": "..." | null,
      "details": "..." | null,
      "attachments": []
    }

``<failure>`` maps to ``failed`` and ``<error>`` to ``error``; ``broken`` is
reserved for formats (Allure) that distinguish it.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

__all__ = ["MAX_CASES", "MAX_FILES", "MAX_FILE_BYTES", "ResultsError", "count_statuses", "parse_junit"]

MAX_FILES = 500
MAX_CASES = 20_000
MAX_FILE_BYTES = 64 * 1024 * 1024


class ResultsError(RuntimeError):
    """A result file/directory cannot be parsed."""

    code = "E_RESULTS"

    def __init__(self, message: str, *, path: Path | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.path = path

    def as_data(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "stage": "results",
            "message": self.message,
            "detail": str(self.path) if self.path else None,
        }


def parse_junit(target: str | Path) -> list[dict[str, Any]]:
    """Parse a JUnit file or a directory of ``*.xml`` files."""
    path = Path(target)
    if path.is_dir():
        return _parse_directory(path)
    if path.is_file():
        return _parse_file(path)
    raise ResultsError(f"结果路径不存在：{path}", path=path)


def _parse_directory(directory: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for index, file in enumerate(sorted(directory.rglob("*.xml"))):
        if index >= MAX_FILES or len(entries) >= MAX_CASES:
            break
        entries.extend(_parse_file(file, remaining=MAX_CASES - len(entries)))
    return entries


def _parse_file(path: Path, *, remaining: int = MAX_CASES) -> list[dict[str, Any]]:
    try:
        size = path.stat().st_size
    except OSError as error:
        raise ResultsError(f"无法读取结果文件：{error}", path=path) from error
    if size > MAX_FILE_BYTES:
        raise ResultsError(f"结果文件过大（>{MAX_FILE_BYTES} 字节）", path=path)
    entries: list[dict[str, Any]] = []
    try:
        for _, element in ElementTree.iterparse(str(path), events=("end",)):
            if _local_name(element.tag) != "testcase":
                continue
            entries.append(_testcase(element))
            element.clear()
            if len(entries) >= remaining:
                break
    except ElementTree.ParseError as error:
        raise ResultsError(f"JUnit XML 解析失败：{error}", path=path) from error
    except (OSError, RecursionError) as error:
        raise ResultsError(f"JUnit XML 无法读取：{error}", path=path) from error
    return entries


def _testcase(element: ElementTree.Element) -> dict[str, Any]:
    classname = element.get("classname") or ""
    name = element.get("name") or ""
    status = "passed"
    message: str | None = None
    details: str | None = None
    stdout: str | None = None
    for child in element:
        tag = _local_name(child.tag)
        if tag == "error":
            status = "error"
            message = _text(child.get("message")) or _text(child.text)
            details = _text(child.text)
            break
        if tag == "failure":
            status = "failed"
            message = _text(child.get("message")) or _text(child.text)
            details = _text(child.text)
        elif tag == "skipped":
            if status == "passed":
                status = "skipped"
            message = _text(child.get("message")) or message
        elif tag == "system-out" and stdout is None:
            stdout = _text(child.text)
    result_keys = (
        [f"junit:{classname}#{name}"]
        if classname
        else [f"junit:#{name}"]
    )
    return {
        "resultKeys": result_keys,
        "title": name or "(unnamed)",
        "classname": classname,
        "file": _normalize_file(element.get("file")),
        "status": status,
        "durationMs": _duration(element.get("time")),
        "message": message,
        "details": details,
        "stdout": stdout,
        "attachments": [],
    }


def _local_name(tag: Any) -> str:
    return str(tag).rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _normalize_file(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text or None


def _text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    return text[:8000]


def _duration(raw: Any) -> int:
    try:
        value = float(raw) * 1000
    except (TypeError, ValueError, OverflowError):
        return 0
    if not math.isfinite(value) or value < 0:
        return 0
    return int(value)


def count_statuses(entries: Iterable[dict[str, Any]]) -> dict[str, int]:
    """Aggregate statuses using the ledger counters."""
    counts = {
        "total": 0,
        "passed": 0,
        "failed": 0,
        "skipped": 0,
        "broken": 0,
        "error": 0,
        "unknown": 0,
        "unmatched": 0,
    }
    for entry in entries:
        counts["total"] += 1
        status = entry.get("status", "unknown")
        if status in counts:
            counts[status] += 1
        else:
            counts["unknown"] += 1
    return counts
