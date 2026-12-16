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

from . import cache
from .model import PROVIDER_VERSIONS, Unit, make_unit, warning

try:  # PyYAML when the project environment happens to have it installed.
    import yaml as _pyyaml
except ImportError:  # pytest-only virtualenv (or a broken PyYAML): use the subset.
    _pyyaml = None
    from . import yaml_min as _subset

if _pyyaml is not None:
    #: libyaml parses the safe subset ~7x faster than the pure-Python loader.
    #: Fall back to ``SafeLoader`` on builds without the C extension.
    _LOADER = getattr(_pyyaml, "CSafeLoader", _pyyaml.SafeLoader)
    _LOADER_NAME = _LOADER.__name__
    _YAML_VERSION = str(getattr(_pyyaml, "__version__", "pyyaml"))
    _YAML_ERROR: tuple[type[BaseException], ...] = (_pyyaml.YAMLError,)
    YAML_BACKEND = "pyyaml"

    def _load(text: str) -> Any:
        return _pyyaml.load(text, Loader=_LOADER)

else:
    _LOADER = None
    _LOADER_NAME = "yaml_min"
    _YAML_VERSION = "stdlib-subset"
    _YAML_ERROR = (_subset.YamlError,)
    YAML_BACKEND = "subset"

    def _load(text: str) -> Any:
        return _subset.loads(text)


DEFAULT_DATA_ROOT = "test_data/test_cases"
DEFAULT_META_FILE = "test_data/group-meta.yaml"

#: Bump when the cached unit shape changes (the provider file hash already
#: invalidates on code edits; this covers data migrations).
#: 2: entries record ``(mtime_ns, size)`` so a warm scan can skip re-reading
#: every YAML file; the source hash still decides when the stat moved.
DATA_CACHE_SCHEMA = 2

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


def _source_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def is_copy(path: Path) -> bool:
    name = path.name
    if name.startswith(SKIP_PREFIXES):
        return True
    return any(marker in name for marker in SKIP_MARKERS)


def _relative_to(base: Path, path: Path) -> str | None:
    """POSIX path of ``path`` under ``base`` without resolving every component.

    ``Path.resolve()`` is a filesystem round trip per call (``GetFinalPathName``
    on Windows), and the candidate paths already come from walking the data
    root, so the cheap ``relative_to`` covers the normal case. ``resolve`` stays
    only as the fallback for symlinked / oddly-cased paths.
    """
    try:
        return path.relative_to(base).as_posix()
    except ValueError:
        try:
            return path.resolve().relative_to(base.resolve()).as_posix()
        except (OSError, ValueError):
            return None


def rel_path(data_root: Path, path: Path) -> str:
    relative = _relative_to(data_root, path)
    if relative is None:
        raise ValueError(f"{path} 不在 {data_root} 内")
    return relative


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


def _yaml_error(exc: BaseException) -> str:
    mark = getattr(exc, "problem_mark", None)
    if mark is not None:
        problem = getattr(exc, "problem", None) or str(exc).splitlines()[0]
        return f"第 {mark.line + 1} 行第 {mark.column + 1} 列：{problem}"
    # The stdlib subset already formats "第 N 行：..." in its message.
    return str(exc).splitlines()[0] if str(exc) else "YAML 解析失败"


def _unit_for_file(
    project_root: Path,
    data_root: Path,
    path: Path,
    *,
    text: str | None = None,
    relative: str | None = None,
    project_relative: str | None = None,
) -> tuple[Unit | None, list[dict[str, str]]]:
    if relative is None:
        relative = _relative_to(data_root, path)
    if project_relative is None:
        project_relative = _relative_to(project_root, path)
    if relative is None or project_relative is None:
        # A symlinked data file can resolve outside the data/project root.
        # Report it instead of letting ``relative_to`` abort the whole scan.
        return None, [warning("outside-root", "error", f"{path} 不在项目目录内，已跳过")]
    if path.name in RESERVED_NAMES:
        return None, []
    if is_copy(path):
        return None, [warning("skipped-copy", "warn", f"跳过副本文件 {relative}")]
    if text is None:
        try:
            text = _read_text(path)
        except OSError as exc:
            return None, [warning("yaml-syntax", "error", f"{relative} 读取失败：{exc}")]
    try:
        parsed = _load(text)
    except _YAML_ERROR as exc:
        return None, [warning("yaml-syntax", "error", f"{relative} 解析失败：{_yaml_error(exc)}")]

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
        make_unit("data", project_relative, payload, inputs=[project_relative], warnings=warnings),
        warnings,
    )


def _provider_hash() -> str:
    try:
        return hashlib.sha1(Path(__file__).read_bytes()).hexdigest()[:12]
    except OSError:
        return "unknown"


def _cache_key(project_root: Path, data_root: Path) -> str:
    """Fingerprint the data root plus the parser/provider versions.

    Data units are pure functions of one YAML file, so unlike cases there is no
    support-file fingerprint: each unit is validated by its own source hash.
    The provider file hash plus the YAML loader/version invalidates the cache
    when parsing behaviour changes.
    """
    try:
        relative = data_root.resolve().relative_to(project_root.resolve()).as_posix()
    except (OSError, ValueError):
        relative = data_root.as_posix()
    provider = _provider_hash()
    basis = (
        f"{DATA_CACHE_SCHEMA}:{PROVIDER_VERSIONS['data']}:{relative}:{provider}:{_YAML_VERSION}:{_LOADER_NAME}"
    )
    return hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16]


def _meta_cache_key(project_root: Path, path: Path) -> str | None:
    """``group-meta.yaml`` is one file that can reach megabytes: key it by stat."""
    try:
        info = path.stat()
    except OSError:
        return None
    try:
        relative = path.relative_to(project_root).as_posix()
    except ValueError:
        relative = path.as_posix()
    basis = (
        f"{DATA_CACHE_SCHEMA}:{PROVIDER_VERSIONS['dataMeta']}:{relative}:"
        f"{_provider_hash()}:{_YAML_VERSION}:{_LOADER_NAME}:{info.st_mtime_ns}:{info.st_size}"
    )
    if cache.is_racy(info):
        # A same-size edit inside one timestamp tick keeps both stat fields
        # unchanged; hash the bytes so the entry cannot be reused stale.
        basis += f":{cache.file_digest(path)}"
    return hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16]


def _unit_from_cache(uri: str, raw: Any) -> Unit | None:
    """Rebuild a cached data unit; a damaged entry is a miss, never a failure."""
    if not isinstance(raw, dict):
        return None
    payload = raw.get("payload")
    version = raw.get("version")
    if not isinstance(payload, dict) or not isinstance(version, str) or not version:
        return None
    inputs_raw = raw.get("inputs")
    inputs = tuple(item for item in inputs_raw if isinstance(item, str)) if isinstance(inputs_raw, list) else (uri,)
    warnings_raw = raw.get("warnings")
    warnings = tuple(
        item for item in (warnings_raw if isinstance(warnings_raw, list) else []) if isinstance(item, dict)
    )
    return Unit(kind="data", uri=uri, version=version, inputs=inputs, payload=payload, warnings=warnings)


def _load_cache(cache_root: Path, key: str) -> dict[str, tuple[Unit, list[int] | None]]:
    """Cached units plus the ``(mtime_ns, size)`` they were built from."""
    payload = cache.read(cache_root, "data", key)
    if payload is None:
        return {}
    units: dict[str, tuple[Unit, list[int] | None]] = {}
    for uri, raw in payload["units"].items():
        unit = _unit_from_cache(uri, raw)
        if unit is None:
            continue
        stat_raw = raw.get("stat") if isinstance(raw, dict) else None
        stat: list[int] | None = None
        if isinstance(stat_raw, list) and len(stat_raw) == 2 and all(isinstance(item, int) for item in stat_raw):
            stat = [int(stat_raw[0]), int(stat_raw[1])]
        units[uri] = (unit, stat)
    return units


def _write_cache(
    cache_root: Path,
    key: str,
    units: Sequence[Unit],
    stats: dict[str, list[int]],
) -> None:
    entries: dict[str, Any] = {}
    for unit in units:
        entry = unit.as_dict()
        stat = stats.get(unit.uri)
        if stat is not None:
            # Validating a warm cache by stat avoids re-reading every YAML file;
            # the source hash still decides when the stat moved.
            entry["stat"] = stat
        entries[unit.uri] = entry
    cache.write(cache_root, "data", key, entries)


def compute(
    project_root: Path,
    *,
    cache_root: Path | None = None,
    mode: str,
    files: Sequence[str] = (),
    options: dict[str, Any] | None = None,
    force: bool = False,
) -> tuple[list[Unit], dict[str, Any], list[dict[str, str]]]:
    """Compute data units for the whole data root or a changed-file batch."""
    options = options or {}
    cache_root = cache_root or project_root
    data_root = project_root / str(options.get("dataRoot") or DEFAULT_DATA_ROOT)
    warnings: list[dict[str, str]] = []
    units: list[Unit] = []

    if mode != "all":
        for raw in files:
            path = project_root / raw
            if path.is_file():
                unit, file_warnings = _unit_for_file(project_root, data_root, path)
                warnings.extend(file_warnings)
                if unit is not None:
                    units.append(unit)
        return units, {}, warnings

    if not data_root.is_dir():
        return units, {}, warnings
    candidates = sorted(data_root.rglob("*.yaml"))
    key = _cache_key(project_root, data_root)
    cached = {} if force else _load_cache(cache_root, key)
    stats: dict[str, list[int]] = {}
    # A refresh and any file that had to be re-parsed make the cache stale; a
    # cache where every entry was reused by stat is already on disk verbatim.
    dirty = force
    for path in candidates:
        try:
            info = path.stat()
        except OSError:
            continue
        stat = [info.st_mtime_ns, info.st_size]
        uri = _relative_to(project_root, path)
        entry = cached.get(uri) if uri else None
        text: str | None = None
        if entry is not None and uri is not None:
            unit, cached_stat = entry
            # A matching stat is proof only for a file old enough that its
            # mtime could not have been reused by a second write.
            if cached_stat == stat and not cache.is_racy(info):
                units.append(unit)
                stats[uri] = stat
                continue
            try:
                text = _read_text(path)
            except OSError:
                text = None
            if text is not None and unit.payload.get("sourceHash") == _source_hash(text):
                # Same bytes with a new mtime (formatter, git checkout, restore),
                # or a racy stat that the hash just cleared: keep the unit and
                # record the new stat so the next run is cheap.
                units.append(unit)
                stats[uri] = stat
                dirty = dirty or cached_stat != stat
                continue
        dirty = True
        unit, file_warnings = _unit_for_file(project_root, data_root, path, text=text)
        warnings.extend(file_warnings)
        if unit is not None:
            units.append(unit)
            if uri:
                stats[uri] = stat
    if dirty or len(units) != len(cached):
        _write_cache(cache_root, key, units, stats)
    return units, {}, warnings


def _meta_rel(project_root: Path, options: dict[str, Any]) -> Path:
    raw = str(options.get("metaFile") or DEFAULT_META_FILE)
    return project_root / raw


def compute_meta(
    project_root: Path,
    *,
    cache_root: Path | None = None,
    options: dict[str, Any] | None = None,
) -> tuple[Unit, list[dict[str, str]]]:
    """Parse ``group-meta.yaml`` (desc / sources); a missing file is not an error."""
    options = options or {}
    cache_root = cache_root or project_root
    path = _meta_rel(project_root, options)
    warnings: list[dict[str, str]] = []
    meta: dict[str, dict[str, Any]] = {}
    is_file = path.is_file()
    key = _meta_cache_key(project_root, path) if is_file else None
    if key is not None:
        cached = cache.read(cache_root, "dataMeta", key)
        unit = _meta_unit_from_cache(cached)
        if unit is not None:
            return unit, [dict(item) for item in unit.warnings]
    if is_file:
        try:
            raw = _load(_read_text(path)) or {}
        except _YAML_ERROR as exc:
            warnings.append(warning("yaml-syntax", "error", f"{path.name} 解析失败：{_yaml_error(exc)}"))
            raw = {}
        if isinstance(raw, dict):
            for key_, value in raw.items():
                if isinstance(value, dict):
                    meta[str(key_)] = value
    payload = {"meta": meta}
    relative: str | None = None
    if path.exists():
        relative = _relative_to(project_root, path)
        if relative is None:
            warnings.append(warning("outside-root", "error", f"{path.name} 不在项目目录内，已忽略"))
    inputs = [relative] if relative else []
    unit = make_unit("dataMeta", "$data-meta", payload, inputs=inputs, warnings=warnings)
    if key is not None:
        # ``group-meta`` reaches megabytes on a large repo and YAML construction
        # is pure-Python per node (~0.4s for 20k groups). Reusing the parsed unit
        # while its stat is unchanged removes that from every data load.
        cache.write(cache_root, "dataMeta", key, {"$data-meta": unit.as_dict()})
    return unit, warnings


def _meta_unit_from_cache(payload: dict[str, Any] | None) -> Unit | None:
    if not isinstance(payload, dict):
        return None
    raw = payload.get("units")
    entry = raw.get("$data-meta") if isinstance(raw, dict) else None
    if not isinstance(entry, dict):
        return None
    body = entry.get("payload")
    version = entry.get("version")
    if not isinstance(body, dict) or not isinstance(version, str) or not version:
        return None
    inputs_raw = entry.get("inputs")
    inputs = tuple(item for item in inputs_raw if isinstance(item, str)) if isinstance(inputs_raw, list) else ()
    warnings_raw = entry.get("warnings")
    warnings = tuple(
        item for item in (warnings_raw if isinstance(warnings_raw, list) else []) if isinstance(item, dict)
    )
    return Unit(kind="dataMeta", uri="$data-meta", version=version, inputs=inputs, payload=body, warnings=warnings)


def classify(exc: BaseException) -> tuple[str, str]:
    """Exception → (frontend error code, stage)."""
    if isinstance(exc, TestDataError):
        return exc.code, "parse"
    if isinstance(exc, _YAML_ERROR):
        return "E_PARSE", "parse"
    if isinstance(exc, OSError):
        return "E_IO", "collect"
    return "E_IO", "collect"


__all__ = [
    "DEFAULT_DATA_ROOT",
    "DEFAULT_META_FILE",
    "TestDataError",
    "YAML_BACKEND",
    "compute",
    "compute_meta",
    "is_copy",
]
