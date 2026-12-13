#!/usr/bin/env python3
"""Reference Go analyzer for the v2 protocol (static, no Go toolchain).

The adapter reads ``*_test.go`` with a small lexical scan instead of invoking
the Go toolchain. That keeps analysis available on machines without Go and
never executes project code; the trade-off is that dynamic subtests
(``t.Run(name, ...)`` with a non-literal name) are not expanded.

Naming follows ``gotestsum`` JUnit output:

* ``classname`` is the Go package import path (from ``go.mod`` plus the
  directory, e.g. ``example.com/demo/pkg/user``);
* ``name`` is ``TestFoo`` or ``TestFoo/sub`` for a literal subtest.

Every case therefore carries ``resultKeys: ["junit:<pkg>#<name>"]``. A future
toolchain-backed analyzer can switch to ``go list -json`` + ``go/parser``
without changing the host contract.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

PROTOCOL = {"major": 2, "minor": 1}
ENGINE = {"id": "go-junit", "version": "1.0.0"}
FEATURES = ["stream-analyze"]
CAPABILITIES = ["analyze", "validate"]
LIMITS = {"maxAnalyzeMs": 120_000}

SKIP_DIRS = frozenset({"vendor", ".git", "testdata", "node_modules", ".idea", "build", "dist"})

_PACKAGE_RE = re.compile(r"^\s*package\s+([A-Za-z_][A-Za-z0-9_]*)\s*$")
_FUNC_RE = re.compile(r"^func\s+(Test[A-Za-z0-9_]*)\s*\(")
_RUN_RE = re.compile(r"\.Run\(\s*\"([^\"]+)\"")
_MODULE_RE = re.compile(r"^\s*module\s+(\S+)\s*$")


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
    return Path((params.get("options") or {}).get("projectRoot") or ".").resolve()


def _relative(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _module_info(root: Path) -> tuple[str, Path]:
    current = root
    for _ in range(20):
        candidate = current / "go.mod"
        if candidate.is_file():
            try:
                for line in candidate.read_text(encoding="utf-8", errors="replace").splitlines():
                    match = _MODULE_RE.match(line)
                    if match:
                        return match.group(1), current
            except OSError:
                break
        if current.parent == current:
            break
        current = current.parent
    return "", root


def _package_path(root: Path, path: Path, module: str, module_root: Path) -> str:
    try:
        relative = path.parent.resolve().relative_to(module_root).as_posix()
    except ValueError:
        relative = path.parent.name
    if module:
        return module if relative in ("", ".") else f"{module}/{relative}"
    return relative if relative not in ("", ".") else path.parent.name


def _test_files(root: Path, params: dict[str, Any]) -> list[Path]:
    files: list[Path] = []
    seen: set[str] = set()
    for entry in params.get("roots") or []:
        if entry.get("kind") != "testCase":
            continue
        base = (root / str(entry.get("path") or ".")).resolve()
        candidates = [base] if base.is_file() else (sorted(base.rglob("*_test.go")) if base.is_dir() else [])
        for path in candidates:
            if not path.name.endswith("_test.go"):
                continue
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            relative = _relative(root, path)
            if relative in seen:
                continue
            seen.add(relative)
            files.append(path)
    return files


# ---------------------------------------------------------------------------
# Lexical test extraction
# ---------------------------------------------------------------------------


def _analyze_file(root: Path, path: Path, module: str, module_root: Path) -> dict[str, Any] | None:
    relative = _relative(root, path)
    try:
        text = path.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")
    except OSError:
        return None
    lines = text.splitlines()
    package_path = _package_path(root, path, module, module_root)
    cases: list[dict[str, Any]] = []
    index = 0
    while index < len(lines):
        match = _FUNC_RE.match(lines[index])
        if not match:
            index += 1
            continue
        name = match.group(1)
        start = index + 1
        end = _block_end(lines, index)
        cases.append(
            _case(
                relative,
                package_path,
                name,
                line=start,
                end_line=end,
                title=name,
                qualname=name,
            )
        )
        for offset in range(index, min(end, len(lines))):
            sub = _RUN_RE.search(lines[offset])
            if not sub:
                continue
            sub_name = f"{name}/{sub.group(1)}"
            cases.append(
                _case(
                    relative,
                    package_path,
                    sub_name,
                    line=offset + 1,
                    end_line=offset + 1,
                    title=sub_name,
                    qualname=sub_name,
                )
            )
        index = end
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    return {
        "kind": "case",
        "uri": f"file:{relative}",
        "version": digest,
        "inputs": [relative],
        "payload": {"cases": cases},
    }


def _block_end(lines: list[str], start: int) -> int:
    depth = 0
    opened = False
    for index in range(start, len(lines)):
        for char in lines[index]:
            if char == "{":
                depth += 1
                opened = True
            elif char == "}":
                depth -= 1
        if opened and depth <= 0:
            return index + 1
    return len(lines)


def _case(
    relative: str,
    package_path: str,
    name: str,
    *,
    line: int,
    end_line: int,
    title: str,
    qualname: str,
) -> dict[str, Any]:
    return {
        "key": f"{relative}::{qualname}",
        "title": title,
        "locator": {"uri": relative, "line": line, "endLine": max(line, end_line)},
        "resultKeys": [f"junit:{package_path}#{name}"],
        "runTarget": f"{relative}::{qualname}",
        "traits": {
            "framework": "go-test",
            "suite": [package_path],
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
    module, module_root = _module_info(root)
    units: list[dict[str, Any]] = []
    stale: list[str] = []
    if mode == "files":
        for relative in [str(item) for item in params.get("files") or []]:
            path = (root / relative).resolve()
            unit = (
                _analyze_file(root, path, module, module_root)
                if path.is_file() and path.name.endswith("_test.go")
                else None
            )
            if unit is None:
                stale.append(relative)
            else:
                units.append(unit)
    else:
        for path in _test_files(root, params):
            unit = _analyze_file(root, path, module, module_root)
            if unit is not None:
                units.append(unit)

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
            "meta": {"generator": "go-static", "module": module},
        },
    )


def _validate(request_id: Any, params: dict[str, Any]) -> None:
    diagnostics: list[dict[str, Any]] = []
    for item in params.get("files") or []:
        uri = str(item.get("uri") or "")
        text = str(item.get("text") or "")
        problem = _syntax_problem(text)
        if problem is not None:
            line, message = problem
            diagnostics.append(
                {
                    "uri": uri,
                    "line": line,
                    "column": 1,
                    "severity": "error",
                    "code": "GO_SYNTAX",
                    "message": message,
                }
            )
    _result(request_id, {"diagnostics": diagnostics})


def _syntax_problem(text: str) -> tuple[int, str] | None:
    depth = 0
    line_of_open = 1
    has_package = False
    for number, line in enumerate(text.splitlines(), start=1):
        if _PACKAGE_RE.match(line):
            has_package = True
        for char in line:
            if char == "{":
                if depth == 0:
                    line_of_open = number
                depth += 1
            elif char == "}":
                depth -= 1
                if depth < 0:
                    return number, "unexpected '}'"
    if not has_package:
        return 1, "missing package clause"
    if depth != 0:
        return line_of_open, "unbalanced braces"
    return None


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
            found = shutil.which("go")
            _result(
                request_id,
                {
                    "checks": [
                        {
                            "name": "go",
                            "ok": found is not None,
                            "message": found or "go 不在 PATH（静态分析仍可用）",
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
