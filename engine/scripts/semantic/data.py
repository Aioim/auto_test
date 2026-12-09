"""Data semantic provider: one YAML file becomes one semantic unit.

The unit only carries what the YAML states (groups, form, rows, fields, desc).
``sources`` (environment identity) comes from ``group-meta.yaml`` and the
``yaml_data`` bindings come from the case provider; the sidecar joins both so a
change to one test file does not require re-parsing every YAML file.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import yaml

from .model import Unit, make_unit, warning

DEFAULT_DATA_ROOT = "test_data/test_cases"
DEFAULT_META_FILE = "test_data/group-meta.yaml"

#: Editor copies / temp files. Skipping them avoids duplicate group ids.
SKIP_MARKERS = ("副本", " - Copy", "~$", ".bak")
SKIP_PREFIXES = (".", "~$")

#: Metadata files are not test data even when they happen to live inside the
#: data root (an old layout kept a copy there).
RESERVED_NAMES = frozenset({"group-meta.yaml"})

VALID_SOURCES = ("beta", "alpha", "prod")


class TestDataError(RuntimeError):
    """A group value that cannot be interpreted as rows."""

    def __init__(self, code: str, message: str, detail: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.detail = detail


def _read_text(path: Path) -> str:
    """Read text and strip the BOM: PyYAML rejects ``\\ufeff`` as ScannerError."""
    return path.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")


def is_copy(path: Path) -> bool:
    name = path.name
    if name.startswith(SKIP_PREFIXES):
        return True
    return any(marker in name for marker in SKIP_MARKERS)


def rel_path(data_root: Path, path: Path) -> str:
    return path.resolve().relative_to(data_root.resolve()).as_posix()


def _rows_of(group: str, value: Any) -> tuple[str, list[dict[str, Any]], int]:
    """Return ``(form, rows, dropped)``; non-object list rows are reported."""
    if isinstance(value, dict):
        return "mapping", [value], 0
    if isinstance(value, list):
        rows = [row for row in value if isinstance(row, dict)]
        return "list", rows, len(value) - len(rows)
    raise TestDataError(
        "E_PARSE",
        f"数据组 {group} 既不是 list 也不是 mapping",
        f"实际类型：{type(value).__name__}",
    )


def _yaml_error(exc: yaml.YAMLError) -> str:
    mark = getattr(exc, "problem_mark", None)
    problem = getattr(exc, "problem", None) or str(exc).splitlines()[0]
    if mark is None:
        return problem
    return f"第 {mark.line + 1} 行第 {mark.column + 1} 列：{problem}"


def _unit_for_file(
    engine_root: Path,
    data_root: Path,
    path: Path,
) -> tuple[Unit | None, list[dict[str, str]]]:
    try:
        relative = rel_path(data_root, path)
        engine_relative = path.resolve().relative_to(engine_root.resolve()).as_posix()
    except (OSError, ValueError):
        # A symlinked data file can resolve outside the data/engine root.
        # Report it instead of letting ``relative_to`` abort the whole scan.
        return None, [warning("outside-root", "error", f"{path} 不在 engine 目录内，已跳过")]
    if path.name in RESERVED_NAMES:
        return None, []
    if is_copy(path):
        return None, [warning("skipped-copy", "warn", f"跳过副本文件 {relative}")]
    try:
        text = _read_text(path)
        parsed = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return None, [warning("yaml-syntax", "error", f"{relative} 解析失败：{_yaml_error(exc)}")]
    except OSError as exc:
        return None, [warning("yaml-syntax", "error", f"{relative} 读取失败：{exc}")]

    if parsed is None:
        return None, [warning("empty-group", "warn", f"{relative} 是空文件")]
    if not isinstance(parsed, dict):
        return None, [warning("yaml-syntax", "error", f"{relative} 顶层不是 mapping，无法按 group 解析")]

    groups: list[dict[str, Any]] = []
    warnings: list[dict[str, str]] = []
    for position, (name, value) in enumerate(parsed.items(), start=1):
        group_id = f"{relative}#{name}"
        try:
            form, rows, dropped = _rows_of(str(name), value)
        except TestDataError as exc:
            warnings.append(warning(exc.code, "error", f"{group_id}：{exc}"))
            continue
        if dropped:
            warnings.append(warning("data-row-invalid", "warn", f"{group_id}：{dropped} 行不是对象，已跳过"))
        fields = list(rows[0].keys()) if rows else []
        first_desc = str(rows[0].get("desc") or "") if rows else ""
        groups.append(
            {
                "file": relative,
                "group": str(name),
                "position": position,
                "form": form,
                "desc": first_desc,
                "rows": rows,
                "fields": fields,
            }
        )

    payload = {"groups": groups, "sourceHash": hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]}
    return (
        make_unit("data", engine_relative, payload, inputs=[engine_relative], warnings=warnings),
        warnings,
    )


def compute(
    engine_root: Path,
    *,
    mode: str,
    files: Sequence[str] = (),
    options: dict[str, Any] | None = None,
) -> tuple[list[Unit], dict[str, Any], list[dict[str, str]]]:
    """Compute data units for the whole data root or a changed-file batch."""
    options = options or {}
    data_root = engine_root / str(options.get("dataRoot") or DEFAULT_DATA_ROOT)
    warnings: list[dict[str, str]] = []
    units: list[Unit] = []

    if mode == "all":
        if not data_root.is_dir():
            return units, {}, warnings
        candidates = sorted(data_root.rglob("*.yaml"))
    else:
        candidates = []
        for raw in files:
            path = engine_root / raw
            if path.is_file():
                candidates.append(path)

    for path in candidates:
        unit, file_warnings = _unit_for_file(engine_root, data_root, path)
        warnings.extend(file_warnings)
        if unit is not None:
            units.append(unit)
    return units, {}, warnings


def _meta_rel(engine_root: Path, options: dict[str, Any]) -> Path:
    raw = str(options.get("metaFile") or DEFAULT_META_FILE)
    return engine_root / raw


def compute_meta(
    engine_root: Path,
    *,
    options: dict[str, Any] | None = None,
) -> tuple[Unit, list[dict[str, str]]]:
    """Parse ``group-meta.yaml`` (desc / sources); a missing file is not an error."""
    options = options or {}
    path = _meta_rel(engine_root, options)
    warnings: list[dict[str, str]] = []
    meta: dict[str, dict[str, Any]] = {}
    if path.is_file():
        try:
            raw = yaml.safe_load(_read_text(path)) or {}
        except yaml.YAMLError as exc:
            warnings.append(warning("yaml-syntax", "error", f"{path.name} 解析失败：{_yaml_error(exc)}"))
            raw = {}
        if isinstance(raw, dict):
            for key, value in raw.items():
                if isinstance(value, dict):
                    meta[str(key)] = value
    payload = {"meta": meta}
    relative: str | None = None
    if path.exists():
        try:
            relative = path.resolve().relative_to(engine_root.resolve()).as_posix()
        except (OSError, ValueError):
            warnings.append(warning("outside-root", "error", f"{path.name} 不在 engine 目录内，已忽略"))
    inputs = [relative] if relative else []
    return make_unit("dataMeta", "$data-meta", payload, inputs=inputs, warnings=warnings), warnings


def classify(exc: BaseException) -> tuple[str, str]:
    """Exception → (frontend error code, stage)."""
    if isinstance(exc, TestDataError):
        return exc.code, "parse"
    if isinstance(exc, yaml.YAMLError):
        return "E_PARSE", "parse"
    if isinstance(exc, OSError):
        return "E_IO", "collect"
    return "E_IO", "collect"


__all__ = [
    "DEFAULT_DATA_ROOT",
    "DEFAULT_META_FILE",
    "TestDataError",
    "compute",
    "compute_meta",
    "is_copy",
]
