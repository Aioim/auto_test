#!/usr/bin/env python3
"""Reference Python analyzer for the v2 protocol (standard library only).

This is intentionally static: it reads test files with :mod:`ast` and never
imports or executes user code. That makes ``analyze`` and ``validate`` safe for
untrusted project content and keeps the adapter usable without pytest present.

Collected cases:

* module-level ``def test_*``;
* ``class Test*`` methods named ``test_*`` (no fixtures/parametrization yet).

``resultKeys`` use pytest's JUnit naming (``junit:<module>#<test>``), so a
JUnit report from ``pytest --junitxml`` joins without extra configuration.
Parametrized invocations are not expanded statically; their results arrive as
``...(...)[n]`` and the host's title heuristic attaches them to the base case.
"""

from __future__ import annotations

import ast
import hashlib
import json
import platform
import sys
from pathlib import Path
from typing import Any

PROTOCOL = {"major": 2, "minor": 1}
ENGINE = {"id": "python-ast", "version": "1.0.0"}
FEATURES = ["stream-analyze"]
CAPABILITIES = ["analyze", "validate"]
LIMITS = {"maxAnalyzeMs": 120_000}

SKIP_DIRS = frozenset(
    {
        "__pycache__",
        ".git",
        ".venv",
        "venv",
        ".tox",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "node_modules",
        "build",
        "dist",
        "output",
        ".autotest",
    }
)


def _write(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _result(request_id: Any, result: Any) -> None:
    _write({"jsonrpc": "2.0", "id": request_id, "result": result})


def _error(request_id: Any, code: int, message: str) -> None:
    _write({"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}})


def _notice(method: str, params: Any) -> None:
    _write({"jsonrpc": "2.0", "method": method, "params": params})


def _hello() -> dict[str, Any]:
    return {
        "protocol": PROTOCOL,
        "engine": ENGINE,
        "capabilities": CAPABILITIES,
        "limits": LIMITS,
        "features": FEATURES,
    }


# ---------------------------------------------------------------------------
# Project scanning
# ---------------------------------------------------------------------------


def _project_root(params: dict[str, Any]) -> Path:
    options = params.get("options") or {}
    raw = options.get("projectRoot") or "."
    return Path(raw).resolve()


def _test_files(root: Path, params: dict[str, Any]) -> list[Path]:
    files: list[Path] = []
    seen: set[str] = set()
    for entry in params.get("roots") or []:
        if entry.get("kind") != "testCase":
            continue
        base = (root / str(entry.get("path") or ".")).resolve()
        if base.is_file() and base.suffix == ".py":
            candidates = [base]
        elif base.is_dir():
            candidates = sorted(base.rglob("*.py"))
        else:
            continue
        for path in candidates:
            if path.name.startswith(".") or any(part in SKIP_DIRS for part in path.parts):
                continue
            if not _looks_like_test(path.name):
                continue
            relative = _relative(root, path)
            if relative in seen:
                continue
            seen.add(relative)
            files.append(path)
    return files


def _looks_like_test(name: str) -> bool:
    return name.startswith("test_") or name.endswith("_test.py")


def _relative(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _module_name(relative: str) -> str:
    text = relative[:-3] if relative.endswith(".py") else relative
    parts = [part for part in text.split("/") if part]
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


# ---------------------------------------------------------------------------
# AST analysis
# ---------------------------------------------------------------------------


def _analyze_file(root: Path, path: Path) -> dict[str, Any] | None:
    relative = _relative(root, path)
    try:
        source = path.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")
    except OSError:
        return None
    try:
        tree = ast.parse(source, filename=relative)
    except SyntaxError:
        return None
    module = _module_name(relative)
    cases: list[dict[str, Any]] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            cases.append(_case(relative, module, node, qualname=node.name, classname=module))
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            classname = f"{module}.{node.name}" if module else node.name
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name.startswith("test_"):
                    cases.append(
                        _case(
                            relative,
                            module,
                            child,
                            qualname=f"{node.name}.{child.name}",
                            classname=classname,
                        )
                    )
    if not cases:
        # An existing test file with no cases still produces an empty unit so
        # the host can clear cases that were removed from the file.
        digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]
        return {
            "kind": "case",
            "uri": f"file:{relative}",
            "version": digest,
            "inputs": [relative],
            "payload": {"cases": []},
        }
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]
    return {
        "kind": "case",
        "uri": f"file:{relative}",
        "version": digest,
        "inputs": [relative],
        "payload": {"cases": cases},
    }


def _case(
    relative: str,
    module: str,
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    qualname: str,
    classname: str,
) -> dict[str, Any]:
    line = int(getattr(node, "lineno", 0) or 0)
    end_line = int(getattr(node, "end_lineno", line) or line)
    result_keys = [f"junit:{classname}#{node.name}"]
    return {
        "key": f"{relative}::{qualname}",
        "title": node.name,
        "locator": {"uri": relative, "line": line, "endLine": end_line},
        "resultKeys": result_keys,
        "runTarget": f"{relative}::{qualname}",
        "traits": {
            "framework": "pytest",
            "suite": [module] if module else [],
            "tags": [],
            "params": [],
            "dataRefs": [],
            "skip": None,
        },
    }


def _analyze(request_id: Any, params: dict[str, Any], *, stream: bool) -> None:
    analysis_id = str(params.get("analysisId") or "an-0")
    mode = str(params.get("mode") or "all")
    root = _project_root(params)
    if mode == "files":
        requested = [str(item) for item in params.get("files") or []]
        units: list[dict[str, Any]] = []
        stale: list[str] = []
        for relative in requested:
            path = (root / relative).resolve()
            unit = _analyze_file(root, path) if path.is_file() else None
            if unit is None:
                stale.append(relative)
            else:
                units.append(unit)
    else:
        units = [
            unit
            for path in _test_files(root, params)
            if (unit := _analyze_file(root, path)) is not None
        ]
        stale = []

    if stream:
        _result(request_id, {"analysisId": analysis_id})
        for seq, unit in enumerate(units, start=1):
            _notice(
                "analyze.batch",
                {
                    "analysisId": analysis_id,
                    "seq": seq,
                    "units": [unit],
                    "diagnostics": [],
                },
            )
        _result(
            request_id,
            {"analysisId": analysis_id, "done": True, "count": len(units), "stale": stale},
        )
        return
    _result(
        request_id,
        {
            "units": units,
            "diagnostics": [],
            "stale": stale,
            "meta": {"generator": "python-ast", "files": len(units)},
        },
    )


def _validate(request_id: Any, params: dict[str, Any]) -> None:
    diagnostics: list[dict[str, Any]] = []
    for item in params.get("files") or []:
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


def main() -> int:
    for raw in iter(sys.stdin.buffer.readline, b""):
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            continue
        request_id = request.get("id")
        method = request.get("method")
        params = request.get("params") or {}
        if method == "hello":
            _result(request_id, _hello())
        elif method == "analyze":
            _analyze(request_id, params, stream=bool(params.get("stream")))
        elif method == "validate":
            _validate(request_id, params)
        elif method == "doctor":
            _result(
                request_id,
                {
                    "checks": [
                        {
                            "name": "python",
                            "ok": True,
                            "message": platform.python_version(),
                        }
                    ]
                },
            )
        elif method == "rows":
            _result(request_id, {"groups": {}})
        elif method == "shutdown":
            _result(request_id, {"ok": True})
            return 0
        else:
            _error(request_id, -32601, f"Method not found: {method}")
    return 0


if __name__ == "__main__":  # pragma: no cover - subprocess entrypoint
    raise SystemExit(main())
