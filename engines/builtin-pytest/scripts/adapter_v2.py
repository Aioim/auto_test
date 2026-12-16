#!/usr/bin/env python3
"""Built-in pytest engine: adapter for the v2 analyzer protocol.

The v2 contract separates *analysis* (cases/data semantics) from *execution*
(pytest command + JUnit parsing), both declared in ``autotest.engine.yaml``.
This adapter only implements the former:

* ``hello``    -- protocol/features/capabilities;
* ``analyze``  -- pytest collection + YAML data scan, emitted as v2 units;
* ``rows``     -- lazy data rows for the groups the UI asks for;
* ``validate`` -- syntax diagnostics (never imports user code);
* ``doctor``   -- toolchain self-check;
* ``shutdown`` -- exit.

The heavy lifting lives in the ``semantic`` providers, which already answer
"which cases/data does this project have" for the v1 transport. This module
maps their payloads onto the v2 unit/group shapes and keeps the rows cache so
``rows`` can answer without re-reading every YAML file.

Protocol rules that matter here:

* stdout carries NDJSON frames only (provider code already redirects print);
* unknown methods return ``-32601``;
* a malformed request never kills the loop.
"""

from __future__ import annotations

import json
import os
import platform
import sys
import traceback
from pathlib import Path
from typing import Any

from scripts.semantic import cases as case_provider
from scripts.semantic import data as data_provider
from scripts.semantic.cases import CollectionError

PROTOCOL = {"major": 2, "minor": 1}
ENGINE = {"id": "builtin-pytest", "version": "2.0.0"}
FEATURES: list[str] = []
CAPABILITIES = ["analyze", "rows", "validate", "doctor", "shutdown"]
LIMITS = {"maxAnalyzeMs": 300_000}

#: ``group id -> {columns, rows, total}``; filled by ``analyze`` so ``rows``
#: never has to re-parse YAML just to page through one group.
_ROWS: dict[str, dict[str, Any]] = {}


def _write(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _result(request_id: Any, result: Any) -> None:
    _write({"jsonrpc": "2.0", "id": request_id, "result": result})


def _error(request_id: Any, code: int, message: str, detail: str | None = None) -> None:
    error: dict[str, Any] = {"code": code, "message": message}
    if detail:
        error["data"] = {"detail": detail}
    _write({"jsonrpc": "2.0", "id": request_id, "error": error})


def _fail(request_id: Any, code: str, message: str, detail: str | None = None) -> None:
    _write(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {
                "code": -32000,
                "message": message,
                "data": {"code": code, "message": message, "detail": detail},
            },
        }
    )


# ---------------------------------------------------------------------------
# Request helpers
# ---------------------------------------------------------------------------


def _project_root(params: dict[str, Any]) -> Path:
    options = params.get("options") or {}
    raw = options.get("projectRoot") or "."
    return Path(str(raw)).resolve()


def _cache_root(params: dict[str, Any], project_root: Path) -> Path:
    options = params.get("options") or {}
    raw = options.get("cacheDir")
    # A cache written next to the project keeps warm starts fast even when the
    # host has no app-data directory (CLI/tests); ``.autotest`` is user-owned
    # scratch space, not a deliverable.
    return Path(str(raw)).resolve() if raw else (project_root / ".autotest" / "cache")


def _roots(params: dict[str, Any]) -> list[dict[str, str]]:
    roots: list[dict[str, str]] = []
    for item in params.get("roots") or []:
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        path = str(item.get("path") or "").strip()
        if not isinstance(kind, str) or not path:
            continue
        roots.append({"kind": kind, "path": path})
    return roots


def _case_paths(roots: list[dict[str, str]]) -> tuple[str, ...]:
    paths = tuple(root["path"] for root in roots if root["kind"] == "testCase")
    return paths or case_provider.DEFAULT_PATHS


def _data_root(roots: list[dict[str, str]]) -> str:
    for root in roots:
        if root["kind"] == "testData":
            return root["path"]
    return data_provider.DEFAULT_DATA_ROOT


def _meta_file(project_root: Path, data_root: str) -> str:
    """Locate ``group-meta.yaml``; it sits next to (not inside) the data root.

    The v1 layout kept it in ``test_data/`` while scanning
    ``test_data/test_cases``; a project may also put it inside the data root or
    at the project root. The first existing candidate wins, and the historical
    ``<data root parent>/group-meta.yaml`` is the fallback for a fresh project.
    """
    data_path = Path(data_root)
    candidates = [
        data_path.parent / "group-meta.yaml",
        data_path / "group-meta.yaml",
        Path("test_data/group-meta.yaml"),
        Path("group-meta.yaml"),
    ]
    for candidate in candidates:
        if (project_root / candidate).is_file():
            return candidate.as_posix()
    parent = data_path.parent.as_posix()
    return "group-meta.yaml" if parent in ("", ".") else f"{parent}/group-meta.yaml"


# ---------------------------------------------------------------------------
# Unit mapping
# ---------------------------------------------------------------------------


def _case_unit(unit: Any) -> dict[str, Any] | None:
    relative = unit.uri
    payload = unit.payload or {}
    rows = payload.get("rows")
    if not isinstance(rows, list):
        return None
    ranges = payload.get("ranges")
    if not isinstance(ranges, dict):
        ranges = {}
    junit_keys = payload.get("junitKeys") or {}
    cases: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        key = row.get("id")
        if not isinstance(key, str) or not key:
            continue
        alias_keys = junit_keys.get(key) if isinstance(junit_keys, dict) else []
        result_keys = [
            # The v1 provider keys results as ``module::name``; the v2 JUnit
            # parser (and the join) uses ``junit:<classname>#<name>``.
            "junit:" + item.replace("::", "#", 1)
            for item in (alias_keys or [])
            if isinstance(item, str) and item
        ]
        line = int(row.get("line") or 0)
        # ``defLine`` is the source block (``def``/signature lines), not line
        # numbers. The semantic layer has a complete definition range, including
        # decorators, under ``payload.ranges``; prefer it so the case page can
        # show the whole test and not just its signature.
        block = row.get("defLine") or []
        definition_key = f"{relative}::{row.get('className') or ''}::{row.get('func') or ''}"
        source_range = ranges.get(definition_key)
        if (
            isinstance(source_range, list)
            and len(source_range) == 2
            and all(isinstance(value, int) and not isinstance(value, bool) for value in source_range)
        ):
            start_line = max(0, source_range[0])
            end_line = max(start_line, source_range[1])
        else:
            start_line = max(0, line)
            end_line = start_line + max(0, len(block) - 1)
        cases.append(
            {
                "key": key,
                "title": str(row.get("title") or row.get("func") or key.rsplit("::", 1)[-1]),
                "locator": {"uri": relative, "line": start_line, "endLine": end_line},
                "resultKeys": result_keys,
                "runTarget": key,
                "traits": {
                    "framework": "pytest",
                    "suite": [relative],
                    "tags": [str(item) for item in row.get("markers") or []],
                    "params": [str(row["param"])] if row.get("param") is not None else [],
                    "skip": row.get("skip"),
                    "feature": row.get("feature"),
                    "story": row.get("story"),
                    "severity": row.get("severity"),
                    "doc": row.get("doc"),
                    "fixtures": [
                        str(item) for item in row.get("fixtures") or [] if isinstance(item, str)
                    ],
                    "decorators": [
                        str(item) for item in row.get("decorators") or [] if isinstance(item, str)
                    ],
                    "signature": str(row.get("signature") or ""),
                    "defLine": [
                        str(item) for item in row.get("defLine") or [] if isinstance(item, str)
                    ],
                },
            }
        )
    return {
        "kind": "case",
        "uri": f"file:{relative}",
        "version": unit.version,
        "inputs": list(unit.inputs),
        "payload": {"cases": cases},
    }


#: Group-keyed binding seeds, kept across incremental analyzes so that a data
#: unit rebuilt later still sees the seeds from unchanged test files.
_BINDINGS: dict[str, list[dict[str, Any]]] = {}
_BINDINGS_BY_FILE: dict[str, list[dict[str, Any]]] = {}


def _update_bindings(units: list[Any], *, replace: bool) -> None:
    if replace:
        _BINDINGS.clear()
        _BINDINGS_BY_FILE.clear()
    else:
        for unit in units:
            uri = str(getattr(unit, "uri", "") or "")
            for seed in _BINDINGS_BY_FILE.pop(uri, []):
                key = f"{seed.get('file')}#{seed.get('group')}"
                seeds = _BINDINGS.get(key)
                if seeds is None:
                    continue
                remaining = [item for item in seeds if item is not seed]
                if remaining:
                    _BINDINGS[key] = remaining
                else:
                    _BINDINGS.pop(key, None)
    for unit in units:
        uri = str(getattr(unit, "uri", "") or "")
        payload = getattr(unit, "payload", None) or {}
        seeds = [
            seed
            for seed in (payload.get("bindings") or [] if isinstance(payload, dict) else [])
            if isinstance(seed, dict)
            and isinstance(seed.get("file"), str)
            and isinstance(seed.get("group"), str)
            and seed.get("file")
            and seed.get("group")
        ]
        if not seeds:
            continue
        _BINDINGS_BY_FILE[uri] = seeds
        for seed in seeds:
            _BINDINGS.setdefault(f"{seed['file']}#{seed['group']}", []).append(seed)


def _data_units(
    units: list[Any],
    meta: dict[str, Any],
    *,
    data_root: str,
) -> list[dict[str, Any]]:
    """Map data units, filling the rows cache for ``rows`` requests."""
    result: list[dict[str, Any]] = []
    root_path = Path(data_root)
    bindings_by_group = _BINDINGS
    for unit in units:
        relative = unit.uri
        payload = unit.payload or {}
        raw_groups = payload.get("groups")
        if not isinstance(raw_groups, list):
            continue
        try:
            data_relative = Path(relative).relative_to(root_path).as_posix()
        except ValueError:
            data_relative = Path(relative).name
        groups: list[dict[str, Any]] = []
        for group in raw_groups:
            if not isinstance(group, dict):
                continue
            name = str(group.get("group") or "")
            if not name:
                continue
            group_id = f"{relative}#{name}"
            fields = [str(field) for field in group.get("fields") or [] if field]
            rows = [row for row in group.get("rows") or [] if isinstance(row, dict)]
            columns = [{"name": field, "type": "string", "secret": False} for field in fields]
            _ROWS[group_id] = {
                "columns": columns,
                "rows": [[row.get(field) for field in fields] for row in rows],
                "total": len(rows),
            }
            meta_entry = meta.get(f"{data_relative}#{name}") or {}
            sources = [
                str(item)
                for item in (meta_entry.get("sources") or [])
                if item in ("beta", "alpha", "prod")
            ]
            labels = {"env": sources[0]} if sources else {}
            fields_set = set(fields)
            bindings = []
            for seed in bindings_by_group.get(f"{data_relative}#{name}", []):
                signature = [
                    str(item)
                    for item in seed.get("signature") or []
                    if isinstance(item, str)
                ]
                bindings.append(
                    {
                        "testFile": str(seed.get("testFile") or ""),
                        "className": str(seed.get("className") or ""),
                        "testName": str(seed.get("testName") or ""),
                        "markerLine": int(seed.get("markerLine") or 0),
                        # Same split the v1 sidecar computed: declared params
                        # come from the group, the rest are fixtures.
                        "params": [item for item in signature if item in fields_set],
                        "fixtures": [
                            item for item in signature if item not in fields_set
                        ],
                    }
                )
            groups.append(
                {
                    "id": group_id,
                    "name": name,
                    "source": {"uri": f"file:{relative}", "format": "yaml"},
                    "columns": columns,
                    "rowCount": len(rows),
                    "labels": labels,
                    "desc": str(meta_entry.get("desc") or group.get("desc") or ""),
                    "form": str(group.get("form") or "mapping"),
                    "bindings": bindings,
                }
            )
        result.append(
            {
                "kind": "data",
                "uri": f"file:{relative}",
                "version": unit.version,
                "inputs": list(unit.inputs),
                "payload": {"groups": groups},
            }
        )
    return result


# ---------------------------------------------------------------------------
# analyze
# ---------------------------------------------------------------------------


def _diagnostic(uri: str, code: str, message: str) -> dict[str, Any]:
    return {
        "uri": uri,
        "line": 0,
        "column": 0,
        "severity": "error",
        "code": code,
        "message": message,
    }


def _analyze_cases(
    project_root: Path,
    cache_root: Path,
    *,
    mode: str,
    files: list[str],
    roots: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    options = {"paths": list(_case_paths(roots))}
    try:
        units, _meta, _warnings = case_provider.compute(
            project_root,
            cache_root=cache_root,
            mode=mode,
            files=[item for item in files if item.endswith(".py")],
            options=options,
        )
    except CollectionError as exc:
        return [], [_diagnostic(_case_paths(roots)[0], "PY_COLLECT", str(exc))]
    except Exception as exc:  # noqa: BLE001 - the adapter must answer, never die
        return [], [_diagnostic(_case_paths(roots)[0], "PY_ANALYZE", f"{exc}")]
    _update_bindings(units, replace=mode == "all")
    mapped = [
        unit for unit in (_case_unit(item) for item in units) if unit is not None
    ]
    diagnostics: list[dict[str, Any]] = []
    for item in units:
        for issue in item.warnings or ():
            message = str(issue.get("message") or "")
            if message:
                diagnostics.append(
                    _diagnostic(
                        item.uri,
                        str(issue.get("code") or "PY_WARNING"),
                        message,
                    )
                )
    return mapped, diagnostics


def _analyze_data(
    project_root: Path,
    cache_root: Path,
    *,
    mode: str,
    files: list[str],
    roots: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    data_root = _data_root(roots)
    options = {
        "dataRoot": data_root,
        "metaFile": _meta_file(project_root, data_root),
    }
    wanted = [item for item in files if not item.endswith(".py")]
    try:
        units, _meta, _warnings = data_provider.compute(
            project_root,
            cache_root=cache_root,
            mode=mode,
            files=wanted,
            options=options,
        )
        meta_unit, _meta_warnings = data_provider.compute_meta(
            project_root, cache_root=cache_root, options=options
        )
    except Exception as exc:  # noqa: BLE001
        return [], [_diagnostic(data_root, "YAML_ANALYZE", f"{exc}")]
    meta_payload = meta_unit.payload.get("meta") if isinstance(meta_unit.payload, dict) else {}
    return (
        _data_units(
            units,
            meta_payload if isinstance(meta_payload, dict) else {},
            data_root=data_root,
        ),
        [],
    )


def _analyze(request_id: Any, params: dict[str, Any]) -> None:
    project_root = _project_root(params)
    cache_root = _cache_root(params, project_root)
    mode = str(params.get("mode") or "all")
    roots = _roots(params)
    files = [str(item) for item in params.get("files") or [] if isinstance(item, str)]
    if mode == "all":
        _ROWS.clear()

    case_units, diagnostics = _analyze_cases(
        project_root, cache_root, mode=mode, files=files, roots=roots
    )
    data_units: list[dict[str, Any]] = []
    if mode == "all" or any(not item.endswith(".py") for item in files):
        data_units, data_diagnostics = _analyze_data(
            project_root, cache_root, mode=mode, files=files, roots=roots
        )
        diagnostics.extend(data_diagnostics)

    _result(
        request_id,
        {
            "units": [*case_units, *data_units],
            "diagnostics": diagnostics,
            "stale": [
                item
                for item in files
                if not (project_root / item).is_file()
            ],
            "meta": {"generator": ENGINE["id"], "mode": mode},
        },
    )


# ---------------------------------------------------------------------------
# rows / validate / doctor
# ---------------------------------------------------------------------------


def _rows(request_id: Any, params: dict[str, Any]) -> None:
    groups: dict[str, Any] = {}
    for item in params.get("groups") or []:
        if not isinstance(item, dict):
            continue
        group_id = item.get("id")
        if not isinstance(group_id, str):
            continue
        cached = _ROWS.get(group_id)
        if cached is None:
            groups[group_id] = {"columns": [], "rows": [], "total": 0}
            continue
        offset = item.get("offset")
        limit = item.get("limit")
        start = offset if isinstance(offset, int) and offset > 0 else 0
        size = limit if isinstance(limit, int) and limit > 0 else 200
        size = min(size, 1000)
        rows = cached["rows"][start : start + size]
        groups[group_id] = {
            "columns": cached["columns"],
            "rows": rows,
            "total": cached["total"],
        }
    _result(request_id, {"groups": groups})


def _validate(request_id: Any, params: dict[str, Any]) -> None:
    import ast

    level = str(params.get("level") or "syntax").strip().lower()
    diagnostics: list[dict[str, Any]] = []
    if level == "none":
        _result(request_id, {"diagnostics": []})
        return
    if level not in ("syntax", "collect"):
        for item in params.get("files") or []:
            if not isinstance(item, dict):
                continue
            uri = str(item.get("uri") or "")
            diagnostics.append(
                {
                    "uri": uri,
                    "line": 0,
                    "column": 0,
                    "severity": "error",
                    "code": "PY_VALIDATE_LEVEL",
                    "message": f"unknown validate level: {level}",
                }
            )
        _result(request_id, {"diagnostics": diagnostics})
        return
    if level == "collect":
        # Collection executes user code. The builtin engine declares only
        # ``syntax``; do not silently downgrade a requested collect check into
        # a syntax check that cannot catch import/collection failures.
        for item in params.get("files") or []:
            if not isinstance(item, dict):
                continue
            uri = str(item.get("uri") or "")
            diagnostics.append(
                {
                    "uri": uri,
                    "line": 0,
                    "column": 0,
                    "severity": "error",
                    "code": "PY_VALIDATE_UNSUPPORTED",
                    "message": "内置 pytest 引擎只支持 syntax 级校验",
                }
            )
        _result(request_id, {"diagnostics": diagnostics})
        return
    for item in params.get("files") or []:
        if not isinstance(item, dict):
            continue
        uri = str(item.get("uri") or "")
        text = str(item.get("text") or "")
        try:
            ast.parse(text, filename=uri)
        except SyntaxError as error:
            diagnostics.append(
                {
                    "uri": uri,
                    "line": int(error.lineno or 0),
                    "column": int(error.offset or 0),
                    "severity": "error",
                    "code": "PY_SYNTAX",
                    "message": error.msg or "syntax error",
                }
            )
    _result(request_id, {"diagnostics": diagnostics})


def _doctor(request_id: Any) -> None:
    checks: list[dict[str, Any]] = [
        {
            "name": "python",
            "ok": True,
            "message": platform.python_version(),
        }
    ]
    for module in ("pytest",):
        try:
            __import__(module)
        except ImportError as error:
            checks.append({"name": module, "ok": False, "message": str(error)})
        else:
            checks.append({"name": module, "ok": True, "message": "importable"})
    if data_provider.YAML_BACKEND == "pyyaml":
        checks.append({"name": "yaml", "ok": True, "message": "importable (PyYAML)"})
    else:
        # A pytest-only project venv has no PyYAML; the analyzer still starts
        # and parses the common data subset, but block scalars/anchors fail per
        # file. Report it as healthy with a note rather than as a broken engine.
        checks.append(
            {
                "name": "yaml",
                "ok": True,
                "message": "未安装 PyYAML，使用内置 YAML 子集解析器（不支持块标量 / 锚点）",
            }
        )
    checks.append(
        {
            "name": "engine",
            "ok": True,
            "message": str(Path(__file__).resolve().parent.parent),
        }
    )
    _result(request_id, {"checks": checks})


def _hello() -> dict[str, Any]:
    return {
        "protocol": PROTOCOL,
        "engine": ENGINE,
        "capabilities": CAPABILITIES,
        "limits": LIMITS,
        "features": FEATURES,
    }


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------


def main() -> int:
    for raw in iter(sys.stdin.buffer.readline, b""):
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(request, dict):
            continue
        request_id = request.get("id")
        method = request.get("method")
        params = request.get("params")
        if not isinstance(params, dict):
            params = {}
        try:
            if method == "hello":
                _result(request_id, _hello())
            elif method == "analyze":
                _analyze(request_id, params)
            elif method == "rows":
                _rows(request_id, params)
            elif method == "validate":
                _validate(request_id, params)
            elif method == "doctor":
                _doctor(request_id)
            elif method == "shutdown":
                _result(request_id, {"ok": True})
                return 0
            else:
                _error(request_id, -32601, f"Method not found: {method}")
        except Exception as exc:  # noqa: BLE001 - keep the protocol alive
            if os.environ.get("AUTOTEST_ADAPTER_DEBUG"):
                traceback.print_exc(file=sys.stderr)
            _fail(request_id, "E_ADAPTER", f"适配器内部错误：{exc}")
    return 0


if __name__ == "__main__":  # pragma: no cover - subprocess entrypoint
    raise SystemExit(main())
