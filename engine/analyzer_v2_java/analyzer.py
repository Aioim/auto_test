#!/usr/bin/env python3
"""Reference Java analyzer for the v2 protocol (static, no JUnit runtime).

The adapter scans ``src/test/java`` sources for JUnit 5 annotations instead of
starting a JVM. It produces Surefire-compatible keys:

* ``classname`` = fully-qualified class (``com.acme.UserTest``);
* ``name`` = method name; parameterized invocations arrive as
  ``testCreate(int)[1]`` from the report and join through the title heuristic.

``runTarget`` is ``com.acme.UserTest#testCreate`` so
``execution.targets.mode: case`` can pass ``-Dtest=<targets>`` to Maven.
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
ENGINE = {"id": "java-junit5", "version": "1.0.0"}
FEATURES = ["stream-analyze"]
CAPABILITIES = ["analyze", "validate"]
LIMITS = {"maxAnalyzeMs": 120_000}

SKIP_DIRS = frozenset({".git", "target", "build", ".idea", "node_modules", "out"})

_PACKAGE_RE = re.compile(r"^\s*package\s+([A-Za-z_][\w.]*)\s*;")
_CLASS_RE = re.compile(
    r"\b(?:public\s+|final\s+|abstract\s+|sealed\s+|non-sealed\s+)*"
    r"(?:class|record|interface|enum)\s+([A-Za-z_]\w*)"
)
_METHOD_RE = re.compile(
    r"^\s*(?:(?:public|protected|private|static|final|synchronized|native|abstract|default)\s+)*"
    r"(?:<[^>]+>\s*)?[\w$<>\[\], ?.]+\s+([A-Za-z_]\w*)\s*\("
)
_TEST_ANNOTATIONS = ("@Test", "@ParameterizedTest", "@RepeatedTest", "@TestFactory")
_TAG_RE = re.compile(r'@Tag\s*\(\s*"([^"]+)"')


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


def _project_root(params: dict[str, Any]) -> Path:
    return Path((params.get("options") or {}).get("projectRoot") or ".").resolve()


def _relative(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _test_files(root: Path, params: dict[str, Any]) -> list[Path]:
    files: list[Path] = []
    seen: set[str] = set()
    for entry in params.get("roots") or []:
        if entry.get("kind") != "testCase":
            continue
        base = (root / str(entry.get("path") or ".")).resolve()
        candidates = [base] if base.is_file() else (sorted(base.rglob("*.java")) if base.is_dir() else [])
        for path in candidates:
            if path.suffix != ".java":
                continue
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            relative = _relative(root, path)
            if relative in seen:
                continue
            seen.add(relative)
            files.append(path)
    return files


def _analyze_file(root: Path, path: Path) -> dict[str, Any] | None:
    relative = _relative(root, path)
    try:
        text = path.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")
    except OSError:
        return None
    lines = text.splitlines()
    package = next(
        (match.group(1) for line in lines if (match := _PACKAGE_RE.match(line))),
        "",
    )
    cases: list[dict[str, Any]] = []
    current_class = ""
    pending_test = False
    pending_tags: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if any(annotation in line for annotation in _TEST_ANNOTATIONS):
            pending_test = True
        pending_tags.extend(_TAG_RE.findall(line))
        class_match = _CLASS_RE.search(line)
        if class_match:
            current_class = class_match.group(1)
            index += 1
            continue
        method_match = _METHOD_RE.match(line)
        if method_match and pending_test and current_class:
            method = method_match.group(1)
            end = _block_end(lines, index)
            fqcn = f"{package}.{current_class}" if package else current_class
            cases.append(
                _case(
                    relative,
                    fqcn,
                    method,
                    package=package,
                    line=index + 1,
                    end_line=end,
                    tags=list(dict.fromkeys(pending_tags)),
                )
            )
            pending_test = False
            pending_tags = []
            index = end
            continue
        if line.strip() and not line.strip().startswith(("//", "*", "/*", "@")):
            pending_tags = pending_tags if pending_test else []
        index += 1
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
    fqcn: str,
    method: str,
    *,
    package: str,
    line: int,
    end_line: int,
    tags: list[str],
) -> dict[str, Any]:
    return {
        "key": f"{relative}::{fqcn.rsplit('.', 1)[-1]}.{method}",
        "title": method,
        "locator": {"uri": relative, "line": line, "endLine": max(line, end_line)},
        "resultKeys": [
            f"junit:{fqcn}#{method}",
            f"allure:{fqcn}.{method}",
        ],
        "runTarget": f"{fqcn}#{method}",
        "traits": {
            "framework": "junit5",
            "suite": [package] if package else [],
            "tags": tags,
            "params": [],
            "dataRefs": [],
            "skip": None,
        },
    }


def _analyze(request_id: Any, params: dict[str, Any], *, stream: bool) -> None:
    analysis_id = str(params.get("analysisId") or "an-0")
    mode = str(params.get("mode") or "all")
    root = _project_root(params)
    units: list[dict[str, Any]] = []
    stale: list[str] = []
    if mode == "files":
        for relative in [str(item) for item in params.get("files") or []]:
            path = (root / relative).resolve()
            unit = _analyze_file(root, path) if path.is_file() and path.suffix == ".java" else None
            if unit is None:
                stale.append(relative)
            else:
                units.append(unit)
    else:
        for path in _test_files(root, params):
            unit = _analyze_file(root, path)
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
            "meta": {"generator": "java-static"},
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
                    "code": "JAVA_SYNTAX",
                    "message": message,
                }
            )
    _result(request_id, {"diagnostics": diagnostics})


def _syntax_problem(text: str) -> tuple[int, str] | None:
    depth = 0
    line_of_open = 1
    has_type = False
    for number, line in enumerate(text.splitlines(), start=1):
        if _CLASS_RE.search(line):
            has_type = True
        for char in line:
            if char == "{":
                if depth == 0:
                    line_of_open = number
                depth += 1
            elif char == "}":
                depth -= 1
                if depth < 0:
                    return number, "unexpected '}'"
    if not has_type:
        return 1, "missing class declaration"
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
            found = shutil.which("java")
            _result(
                request_id,
                {
                    "checks": [
                        {
                            "name": "java",
                            "ok": found is not None,
                            "message": found or "java 不在 PATH（静态分析仍可用）",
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
