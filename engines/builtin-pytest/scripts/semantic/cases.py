"""Case semantic provider: pytest collection + AST facts, one unit per file.

The provider deliberately keeps pytest in the engine process: allure labels,
``skipif`` evaluation, parametrization instances and ``yaml_data`` bindings can
only be observed during collection. The sidecar only orchestrates it and caches
the resulting per-file units.
"""

from __future__ import annotations

import ast
import contextlib
import hashlib
import inspect
import io
import os
from collections import defaultdict
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from . import cache
from .junit import latest_junit
from .junit import parse as parse_junit
from .model import PROVIDER_VERSIONS, Unit, make_unit, warning

#: Markers that are pytest machinery rather than a human-facing classification.
EXCLUDED_MARKERS = frozenset(
    {
        "allure_label",
        "parametrize",
        "usefixtures",
        "skipif",
        "skip",
        "xfail",
        "filterwarnings",
        "timeout",
        "yaml_data",
    }
)

#: Parameters that never come from YAML.
IMPLICIT_PARAMS = frozenset({"self", "cls", "request"})

DEFAULT_PATHS: tuple[str, ...] = ("tests",)

#: Collection depends on these shared files; a change invalidates every case.
PYTEST_CONFIG_FILES = ("pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini")


class CollectionError(RuntimeError):
    """pytest collection failed for one file or for the whole batch."""

    def __init__(self, code: str, stage: str, message: str, detail: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.stage = stage
        self.detail = detail


class _Collector:
    """Grab every collected item at the end of a collection run."""

    def __init__(self) -> None:
        self.items: list[Any] = []

    def pytest_collection_finish(self, session: Any) -> None:  # noqa: ANN401 - pytest hook
        self.items = list(session.items)


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")


def _relative_path(project_root: Path, path: str | Path) -> str:
    """POSIX path relative to the engine root, without a stat per pytest item.

    ``Path.resolve()`` resolves every component on disk; doing that for each of
    thousands of collected items dominated collection post-processing. pytest
    already hands us paths under the engine root, so ``abspath`` is enough.
    Symlinked/out-of-root paths keep the strict fallback.
    """
    root = os.path.abspath(str(project_root))
    raw = str(path)
    if not os.path.isabs(raw):
        raw = os.path.join(root, raw)
    absolute = os.path.abspath(raw)
    relative = os.path.relpath(absolute, root)
    if relative == os.pardir or relative.startswith(os.pardir + os.sep):
        return Path(str(path)).resolve().relative_to(Path(root)).as_posix()
    return relative.replace(os.sep, "/")


def rel_path(project_root: Path, path: Path) -> str:
    """POSIX path relative to the engine root (the API's canonical case uri)."""
    return _relative_path(project_root, path)


def _relative_cached(project_root: Path, path: str | Path, cache: dict[str, str]) -> str:
    key = str(path)
    found = cache.get(key)
    if found is None:
        found = _relative_path(project_root, path)
        cache[key] = found
    return found


def collect_items(project_root: Path, paths: Sequence[str]) -> tuple[list[Any], str]:
    """Run one pytest collection for ``paths`` and return (items, pytest version)."""
    import pytest

    collector = _Collector()
    args = ["--collect-only", "-q", "-p", "no:cacheprovider", *paths]
    buffer = io.StringIO()
    with contextlib.chdir(project_root), contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(io.StringIO()):
        code = pytest.main(args, plugins=[collector])
    if code not in (0, 5):
        raise CollectionError(
            "E_PARSE",
            "collect",
            f"pytest 收集失败（exit code {code}）",
            buffer.getvalue()[-2000:] or None,
        )
    return collector.items, pytest.__version__


def _iter_test_files(project_root: Path, paths: Sequence[str]) -> list[str]:
    """列出 ``paths`` 下所有 ``test_*.py``（相对 project_root 的 POSIX 路径）

    批量收集失败后要退化为逐文件收集，必须先知道有哪些候选文件：
    ``pytest --collect-only`` 在导入期就抛错，失败文件根本不会出现在结果里。
    """
    found: set[str] = set()
    for raw in paths:
        base = project_root / raw
        if not base.exists():
            continue
        if base.is_file():
            if base.name.startswith("test_") and base.suffix == ".py":
                try:
                    found.add(_relative_path(project_root, base))
                except (OSError, ValueError):
                    continue
            continue
        for path in base.rglob("test_*.py"):
            try:
                found.add(_relative_path(project_root, path))
            except (OSError, ValueError):
                continue
    return sorted(found)


def _collect_per_file(
    project_root: Path,
    files: Sequence[str],
    texts: dict[str, str],
    junit_results: dict[str, dict[str, Any]],
    junit_rel: str | None,
) -> tuple[list[Unit], str | None, int]:
    """逐文件收集：一个坏文件只影响自己。

    Returns:
        ``(units, pytest_version, 成功收集的文件数)``
    """
    units: list[Unit] = []
    pytest_version: str | None = None
    ok_files = 0
    for file in files:
        try:
            file_items, file_version = collect_items(project_root, (file,))
        except CollectionError as exc:
            units.append(
                _build_unit(
                    project_root,
                    file,
                    [],
                    texts,
                    junit_results,
                    junit_rel,
                    extra_warnings=[warning("collection-error", "error", str(exc))],
                )
            )
            continue
        ok_files += 1
        if pytest_version is None:
            pytest_version = file_version
        units.append(
            _build_unit(
                project_root,
                file,
                file_items,
                texts,
                junit_results,
                junit_rel,
            )
        )
    return units, pytest_version, ok_files


def _source_head(lines: list[str], start_line: int) -> tuple[int, list[str], list[str]]:
    """Locate the ``def`` block starting at pytest's (decorator) line."""
    index = max(0, start_line)
    limit = min(len(lines), index + 40)
    def_line = None
    while index < limit:
        if lines[index].lstrip().startswith("def "):
            def_line = index
            break
        index += 1
    if def_line is None:
        return start_line + 1, [], []

    decorators = [text.strip() for text in lines[max(0, start_line) : def_line] if text.strip().startswith("@")]
    block: list[str] = []
    cursor = def_line
    while cursor < len(lines) and len(block) < 16:
        text = lines[cursor].rstrip()
        block.append(text)
        if text.endswith(":"):
            break
        cursor += 1
    return def_line + 1, decorators, block


def _display_name(item: Any) -> str | None:  # noqa: ANN401 - pytest item
    obj = getattr(item, "obj", None)
    title = getattr(obj, "__allure_display_name__", None)
    if not isinstance(title, str) or not title.strip():
        return None
    callspec = getattr(item, "callspec", None)
    if callspec:
        for key, value in callspec.params.items():
            if isinstance(value, (str, int, float, bool)):
                title = title.replace("{" + key + "}", str(value))
    return title.strip()


def _labels(item: Any) -> tuple[str | None, str | None, str | None]:  # noqa: ANN401
    found: dict[str, str] = {}
    for marker in item.iter_markers(name="allure_label"):
        label_type = marker.kwargs.get("label_type")
        if label_type and marker.args and label_type not in found:
            found[str(label_type)] = str(marker.args[0])
    return found.get("feature"), found.get("story"), found.get("severity")


def _static_skip(item: Any) -> dict[str, str] | None:  # noqa: ANN401
    for marker in item.iter_markers(name="skipif"):
        args = list(marker.args)
        if args and args[0] is True:
            return {
                "reason": str(marker.kwargs.get("reason") or "skipif 条件成立"),
                "source": "skipif",
            }
    marker = item.get_closest_marker("skip")
    if marker is not None:
        return {
            "reason": str(marker.kwargs.get("reason") or "skip marker"),
            "source": "skip",
        }
    return None


def _data_binding(item: Any) -> dict[str, Any] | None:  # noqa: ANN401
    marker = item.get_closest_marker("yaml_data")
    if marker is None:
        return None
    callspec = getattr(item, "callspec", None)
    fields = sorted(callspec.params) if callspec else []
    return {
        "file": str(marker.kwargs.get("file") or ""),
        "group": str(marker.kwargs.get("group") or ""),
        "fields": fields,
    }


def _junit_keys(row: dict[str, Any]) -> list[str]:
    """Candidate junit ``classname::name`` keys for one case row."""
    file = str(row["file"])
    module = file[: -len(".py")].replace("/", ".") if file.endswith(".py") else file
    base = row["func"] if row["param"] is None else f"{row['func']}[{row['param']}]"
    keys: list[str] = []
    class_name = row.get("className")
    if class_name:
        keys.append(f"{module}.{class_name}::{base}")
        keys.append(f"{module}::{class_name}.{base}")
    keys.append(f"{module}::{base}")
    return keys


def _row_of(item: Any, file: str, lines: list[str]) -> tuple[dict[str, Any], list[str]]:  # noqa: ANN401
    start_line = int(item.location[1])
    line, decorators, def_block = _source_head(lines, start_line)

    obj = getattr(item, "obj", None)
    func = getattr(item, "originalname", None) or item.name.split("[", 1)[0]
    param: str | None = None
    if item.name.startswith(f"{func}[") and item.name.endswith("]"):
        param = item.name[len(func) + 1 : -1]

    parent = item.parent
    class_name = parent.name if parent is not None and type(parent).__name__ == "Class" else None

    callspec = getattr(item, "callspec", None)
    param_keys = set(callspec.params) if callspec else set()
    fixtures = [
        name
        for name in getattr(item, "fixturenames", []) or []
        if name not in param_keys and name != "request" and not name.startswith("_")
    ]

    feature, story, severity = _labels(item)
    doc = inspect.getdoc(obj) if obj is not None else None
    doc_first = doc.strip().splitlines()[0].strip() if doc else None

    try:
        signature = str(inspect.signature(obj)) if obj is not None else "()"
    except (TypeError, ValueError):
        signature = "(...)"

    row: dict[str, Any] = {
        "id": item.nodeid,
        "file": file,
        "line": line,
        "defLine": def_block,
        "className": class_name,
        "func": func,
        "param": param,
        "title": _display_name(item) or doc_first or func,
        "doc": doc_first,
        "markers": sorted({marker.name for marker in item.iter_markers()} - EXCLUDED_MARKERS),
        "feature": feature,
        "story": story,
        "severity": severity,
        "skip": _static_skip(item),
        "data": _data_binding(item),
        "fixtures": fixtures,
        "decorators": decorators,
        "signature": signature,
        "lastRun": None,
    }
    return row, _junit_keys(row)


def _definition_ranges(file: str, tree: ast.Module) -> dict[str, list[int]]:
    ranges: dict[str, list[int]] = {}

    def remember(class_name: str, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        starts = [node.lineno, *(item.lineno for item in node.decorator_list)]
        ranges[f"{file}::{class_name}::{node.name}"] = [
            min(starts),
            node.end_lineno or node.lineno,
        ]

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            remember("", node)
        elif isinstance(node, ast.ClassDef):
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    remember(node.name, child)
    return ranges


def definition_ranges(file: str, text: str) -> dict[str, list[int]]:
    """Definition ranges keyed by ``file::Class::func`` (same key as the UI)."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return {}
    return _definition_ranges(file, tree)


def _yaml_data_marker(
    node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
) -> tuple[dict[str, str], int] | None:
    for decorator in node.decorator_list:
        if not isinstance(decorator, ast.Call):
            continue
        func = decorator.func
        if not isinstance(func, ast.Attribute) or func.attr != "yaml_data":
            continue
        found: dict[str, str] = {}
        for keyword in decorator.keywords:
            if keyword.arg in ("file", "group") and isinstance(keyword.value, ast.Constant):
                found[keyword.arg] = str(keyword.value.value)
        if found.get("file") and found.get("group"):
            return found, decorator.lineno
    return None


def _signature_of(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    args = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
    return [arg.arg for arg in args if arg.arg not in IMPLICIT_PARAMS]


def _bindings_of_tree(file: str, tree: ast.Module) -> list[dict[str, Any]]:
    seeds: list[dict[str, Any]] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        marker = _yaml_data_marker(node)
        if marker is None:
            continue
        payload, marker_line = marker
        if isinstance(node, ast.ClassDef):
            targets = [child for child in node.body if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))]
            class_name = node.name
        else:
            targets = [node]
            class_name = ""
        for target in targets:
            if not target.name.startswith("test_"):
                continue
            seeds.append(
                {
                    # The marker's own arguments: the join to data groups keys on
                    # ``file#group``. They were parsed but previously dropped, so
                    # every binding resolved to "None#None" and never matched.
                    "file": payload["file"],
                    "group": payload["group"],
                    "testFile": file,
                    "className": class_name,
                    "testName": target.name,
                    "markerLine": marker_line,
                    "signature": _signature_of(target),
                }
            )
    return seeds


def bindings_of_file(project_root: Path, file: str, text: str) -> list[dict[str, Any]]:
    """``yaml_data`` bindings declared by one test file (seed shape)."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    return _bindings_of_tree(file, tree)


def _file_facts(file: str, text: str) -> tuple[dict[str, list[int]], list[dict[str, Any]]]:
    """Parse a test file once for both definition ranges and data bindings."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return {}, []
    return _definition_ranges(file, tree), _bindings_of_tree(file, tree)


def _conftest_chain(project_root: Path, file: str) -> list[str]:
    parts = Path(file).parts[:-1]
    chain: list[str] = []
    for index in range(len(parts) + 1):
        relative = Path(*parts[:index]) / "conftest.py"
        if (project_root / relative).is_file():
            chain.append(relative.as_posix())
    return chain


def _shared_inputs(project_root: Path, file: str, junit_rel: str | None) -> list[str]:
    inputs = [file, *_conftest_chain(project_root, file)]
    inputs.extend(relative for relative in PYTEST_CONFIG_FILES if (project_root / relative).is_file())
    if junit_rel:
        inputs.append(junit_rel)
    return inputs


def _junit_relative(project_root: Path, path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        return path.resolve().relative_to(project_root.resolve()).as_posix()
    except (OSError, ValueError):
        return None


def _build_unit(
    project_root: Path,
    file: str,
    items: list[Any],
    texts: dict[str, str],
    junit_results: dict[str, dict[str, Any]],
    junit_rel: str | None,
    extra_warnings: Iterable[dict[str, str]] = (),
) -> Unit:
    path = project_root / file
    text = texts.get(file)
    if text is None:
        try:
            text = _read_text(path)
        except OSError as exc:
            warnings = [warning("collection-error", "error", f"{file} 读取失败：{exc}")]
            return make_unit(
                "cases",
                file,
                {"rows": [], "ranges": {}, "bindings": [], "junitKeys": {}, "sourceHash": None},
                inputs=[file],
                warnings=warnings,
            )
        texts[file] = text

    lines = text.splitlines()
    rows: list[dict[str, Any]] = []
    junit_keys: dict[str, list[str]] = {}
    for item in items:
        row, keys = _row_of(item, file, lines)
        rows.append(row)
        junit_keys[row["id"]] = keys
        found = None
        for key in keys:
            if key in junit_results:
                found = junit_results[key]
                break
        row["lastRun"] = found

    ranges, bindings = _file_facts(file, text)
    payload = {
        "rows": rows,
        "ranges": ranges,
        "bindings": bindings,
        "junitKeys": junit_keys,
        "sourceHash": hashlib.sha1(text.encode("utf-8")).hexdigest()[:16],
    }
    return make_unit(
        "cases",
        file,
        payload,
        inputs=_shared_inputs(project_root, file, junit_rel),
        warnings=list(extra_warnings),
    )


def _split_by_file(items: Iterable[Any], project_root: Path) -> dict[str, list[Any]]:
    grouped: dict[str, list[Any]] = defaultdict(list)
    cache: dict[str, str] = {}
    for item in items:
        raw = str(getattr(item, "path", None) or item.fspath)
        try:
            relative = _relative_cached(project_root, raw, cache)
        except (OSError, ValueError):
            # A symlinked/out-of-root collect path cannot be represented as a
            # workspace uri. Skip that item instead of failing the whole run.
            continue
        grouped[relative].append(item)
    return dict(grouped)


def _unit_from_cache(uri: str, raw: Any) -> Unit | None:
    """Rebuild a cached unit; a damaged entry is a miss, never a failure."""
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
    return Unit(kind="cases", uri=uri, version=version, inputs=inputs, payload=payload, warnings=warnings)


def _cacheable(unit: Unit) -> bool:
    # A collection error can be transient (a DB/import that is down right now).
    # Caching it would freeze the error until an unrelated file changes, so
    # those files are re-collected on the next full build.
    return all(item.get("code") != "collection-error" for item in unit.warnings)


def _write_cache(cache_root: Path, key: str, units: Sequence[Unit], meta: dict[str, Any]) -> None:
    cache.write(
        cache_root,
        "cases",
        key,
        {unit.uri: unit.as_dict() for unit in units if _cacheable(unit)},
        meta={"pytest": str(meta.get("pytest") or "")},
    )


def _compute_all(
    project_root: Path,
    cache_root: Path,
    paths: Sequence[str],
    texts: dict[str, str],
    junit_results: dict[str, dict[str, Any]],
    junit_rel: str | None,
    meta: dict[str, Any],
    warnings: list[dict[str, str]],
    *,
    force: bool,
) -> list[Unit]:
    """Full collection, reusing per-file units whose source hash is unchanged.

    The disk cache is what makes the second launch cheap: pytest collection is
    a hard ~1.4s floor for 50 files, and a new worker process pays it on every
    open. Cached units are still validated against the workspace support
    fingerprint, so a conftest/helper change invalidates every entry.
    """
    candidates = _iter_test_files(project_root, paths)
    if not candidates:
        # Preserve the old behaviour: still run one collection so pytest config
        # errors surface instead of being swallowed by an empty directory.
        items, pytest_version = collect_items(project_root, paths)
        meta["pytest"] = pytest_version
        return []

    key = cache.support_key(
        project_root,
        cache_root,
        paths=tuple(paths),
        env=str(meta.get("env") or ""),
        provider_version=PROVIDER_VERSIONS["cases"],
    )
    cached: dict[str, Unit] = {}
    cached_meta: dict[str, Any] = {}
    if not force:
        payload = cache.read(cache_root, "cases", key)
        if payload is not None:
            raw_meta = payload.get("meta")
            cached_meta = raw_meta if isinstance(raw_meta, dict) else {}
            for uri, raw in payload["units"].items():
                unit = _unit_from_cache(uri, raw)
                if unit is not None:
                    cached[uri] = unit

    units: list[Unit] = []
    missing: list[str] = []
    for file in candidates:
        text = texts.get(file)
        if text is None:
            try:
                text = _read_text(project_root / file)
            except OSError:
                continue
            texts[file] = text
        source_hash = hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]
        found = cached.get(file)
        if found is not None and found.payload.get("sourceHash") == source_hash:
            units.append(found)
            continue
        missing.append(file)

    if not missing:
        if cached_meta.get("pytest"):
            meta["pytest"] = str(cached_meta["pytest"])
        return units

    try:
        items, pytest_version = collect_items(project_root, tuple(missing))
    except CollectionError as exc:
        # 一个语法错误的文件不应该让整个 cases 索引不可用（桌面端面板会空白）。
        # 退化为逐文件收集，把错误挂到具体文件上。
        per_units, per_version, ok_files = _collect_per_file(project_root, missing, texts, junit_results, junit_rel)
        if ok_files == 0 and not units:
            raise
        warnings.append(warning("collection-error", "error", f"批量收集失败，已逐文件收集：{exc}"))
        if per_version is not None:
            meta["pytest"] = per_version
        units.extend(per_units)
        _write_cache(cache_root, key, units, meta)
        return units

    if not items:
        # 批量收集"成功"但一条用例都没有：常见于 conftest 静默吞异常。
        # 同样退化为逐文件，全部为空才报错。
        per_units, per_version, ok_files = _collect_per_file(project_root, missing, texts, junit_results, junit_rel)
        if ok_files == 0 and not units:
            raise CollectionError("E_PARSE", "collect", "未收集到任何用例", "pytest 收集结果为空")
        if per_version is not None:
            meta["pytest"] = per_version
        units.extend(per_units)
        _write_cache(cache_root, key, units, meta)
        return units

    meta["pytest"] = pytest_version
    grouped = _split_by_file(items, project_root)
    for file in missing:
        units.append(
            _build_unit(
                project_root,
                file,
                grouped.get(file, []),
                texts,
                junit_results,
                junit_rel,
            )
        )
    _write_cache(cache_root, key, units, meta)
    return units


def compute(
    project_root: Path,
    *,
    cache_root: Path | None = None,
    mode: str,
    files: Sequence[str] = (),
    options: dict[str, Any] | None = None,
    force: bool = False,
) -> tuple[list[Unit], dict[str, Any], list[dict[str, str]]]:
    """Compute case units for the whole workspace or a changed-file batch."""
    options = options or {}
    cache_root = cache_root or project_root
    paths = tuple(options.get("paths") or DEFAULT_PATHS)
    junit_path = latest_junit(project_root, options.get("junit"))
    junit_rel = _junit_relative(project_root, junit_path)
    junit_results: dict[str, dict[str, Any]] = {}
    warnings: list[dict[str, str]] = []
    if junit_path is not None:
        junit_results, junit_warnings = parse_junit(junit_path)
        warnings.extend(junit_warnings)

    texts: dict[str, str] = {}
    meta: dict[str, Any] = {"env": os.environ.get("AUTOTEST_ENV", "beta")}

    if mode == "all":
        units = _compute_all(
            project_root,
            cache_root,
            paths,
            texts,
            junit_results,
            junit_rel,
            meta,
            warnings,
            force=force,
        )
        return units, meta, warnings

    # Incremental mode: only the files the watcher reported.
    wanted = [file for file in files if (project_root / file).is_file()]
    missing = [file for file in files if file not in wanted]
    file_units: list[Unit] = []
    for file in missing:
        warnings.append(warning("case-missing", "warn", f"{file} 已不存在，已移除该文件索引"))

    if not wanted:
        return file_units, meta, warnings

    try:
        items, pytest_version = collect_items(project_root, tuple(wanted))
    except CollectionError:
        # One broken file must not wipe the whole batch: collect one by one and
        # attach the failure to the offending file only.
        file_units, per_version, _ok = _collect_per_file(project_root, wanted, texts, junit_results, junit_rel)
        if per_version is not None:
            meta.setdefault("pytest", per_version)
        return file_units, meta, warnings

    meta["pytest"] = pytest_version
    grouped = _split_by_file(items, project_root)
    for file in wanted:
        file_units.append(
            _build_unit(
                project_root,
                file,
                grouped.get(file, []),
                texts,
                junit_results,
                junit_rel,
            )
        )
    return file_units, meta, warnings


__all__ = [
    "CollectionError",
    "DEFAULT_PATHS",
    "bindings_of_file",
    "collect_items",
    "compute",
    "definition_ranges",
    "rel_path",
]
