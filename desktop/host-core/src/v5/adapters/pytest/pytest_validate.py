#!/usr/bin/env python3
"""V5 lightweight text validation for editor buffers.

Python buffers are compiled (never imported or executed). YAML buffers are
parsed with the same pinned provider used by semantic analysis; JSON uses the
stdlib parser. The result contains only syntax diagnostics.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from semantic import data as data_provider


def _diagnostic(
    code: str,
    message: str,
    *,
    line: int = 0,
    column: int = 0,
    severity: str = "error",
) -> dict[str, Any]:
    return {
        "code": code,
        "message": message,
        "line": max(0, int(line or 0)),
        "column": max(0, int(column or 0)),
        "severity": severity,
    }


def _kind(path: str) -> str:
    lower = path.lower()
    if lower.endswith(".py"):
        return "python"
    if lower.endswith(".yaml") or lower.endswith(".yml"):
        return "yaml"
    if lower.endswith(".json"):
        return "json"
    return "text"


def _validate_python(path: str, text: str) -> list[dict[str, Any]]:
    try:
        compile(text, path, "exec")
    except SyntaxError as exc:
        return [
            _diagnostic(
                "PY_SYNTAX",
                str(exc.msg or exc),
                line=exc.lineno or 0,
                column=exc.offset or 0,
            )
        ]
    except ValueError as exc:
        return [_diagnostic("PY_SYNTAX", str(exc))]
    except Exception as exc:  # compile must never take down the UI
        return [_diagnostic("PY_SYNTAX", str(exc))]
    return []


def _yaml_error(exc: BaseException) -> dict[str, Any]:
    mark = getattr(exc, "problem_mark", None)
    if mark is not None:
        problem = getattr(exc, "problem", None) or str(exc).splitlines()[0]
        return _diagnostic(
            "YAML_SYNTAX",
            str(problem),
            line=(mark.line or 0) + 1,
            column=(mark.column or 0) + 1,
        )
    line = getattr(exc, "line", None)
    message = str(exc).splitlines()[0] if str(exc) else "YAML 解析失败"
    return _diagnostic("YAML_SYNTAX", message, line=line or 0)


def _validate_yaml(text: str) -> list[dict[str, Any]]:
    try:
        parsed = data_provider._load(text)
    except data_provider._YAML_ERROR as exc:
        return [_yaml_error(exc)]
    except Exception as exc:
        return [_diagnostic("YAML_SYNTAX", str(exc))]
    if parsed is None:
        return [
            _diagnostic(
                "YAML_EMPTY",
                "YAML 内容为空；数据组至少有非空内容。",
                severity="warning",
            )
        ]
    if not isinstance(parsed, dict):
        return [
            _diagnostic(
                "YAML_TOP_LEVEL",
                "YAML 顶层不是 mapping，无法按数据组解析。",
            )
        ]
    return []


def _validate_json(text: str) -> list[dict[str, Any]]:
    try:
        json.loads(text)
    except json.JSONDecodeError as exc:
        return [
            _diagnostic(
                "JSON_SYNTAX",
                str(exc.msg or exc),
                line=exc.lineno,
                column=exc.colno,
            )
        ]
    except Exception as exc:
        return [_diagnostic("JSON_SYNTAX", str(exc))]
    return []


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: pytest_validate.py <config.json>", file=sys.stderr)
        return 2
    config = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig"))
    path = str(config.get("path") or "")
    text = str(config.get("text") or "")
    kind = str(config.get("kind") or _kind(path))
    if kind == "python":
        diagnostics = _validate_python(path, text)
    elif kind == "yaml":
        diagnostics = _validate_yaml(text)
    elif kind == "json":
        diagnostics = _validate_json(text)
    else:
        diagnostics = []
    output = Path(str(config["output"]))
    result = {
        "schemaVersion": 1,
        "path": path,
        "kind": kind,
        "diagnostics": diagnostics,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".tmp")
    temporary.write_text(
        json.dumps(result, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    os.replace(temporary, output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
