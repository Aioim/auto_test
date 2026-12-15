#!/usr/bin/env python3
"""V5 built-in pytest semantic analysis.

This script is released into the state adapters directory and runs with the
project runtime. It uses the same pinned semantic providers as the old analysis
code, but has no engine manifest or engine root. Collection is dynamic (pytest
collect-only) with AST facts; data groups come from YAML data files.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from semantic import cases as case_provider
from semantic import data as data_provider
from semantic.cases import CollectionError
from semantic.model import PROVIDER_VERSIONS, json_safe


def _diagnostic(uri: str, code: str, message: str, severity: str = "error") -> dict[str, Any]:
    return {
        "uri": uri,
        "line": 0,
        "column": 0,
        "severity": severity,
        "code": code,
        "message": message,
    }


def _warning_diagnostic(uri: str, issue: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(issue, dict):
        return None
    message = str(issue.get("message") or "")
    if not message:
        return None
    level = str(issue.get("level") or "")
    severity = "error" if level == "error" else "warning"
    return {
        "uri": uri,
        "line": 0,
        "column": 0,
        "severity": severity,
        "code": str(issue.get("code") or "SEMANTIC_WARNING"),
        "message": message,
    }


def _meta_file(project_root: Path, data_root: str) -> str:
    """Locate group-meta.yaml the same way the legacy data bridge did."""
    data_path = Path(data_root)
    candidates = [
        data_path.parent / "group-meta.yaml",
        data_path / "group-meta.yaml",
        Path("group-meta.yaml"),
    ]
    for candidate in candidates:
        if (project_root / candidate).is_file():
            return candidate.as_posix()
    return (data_path.parent / "group-meta.yaml").as_posix()


def _binding_file_key(file: str, group: str, data_root: str) -> str:
    """Canonical ``<data-root-relative file>#<group>`` key for bindings.

    The marker's ``file=`` is resolved relative to the project data root at
    runtime, while data units carry project-relative paths. Normalizing both
    sides to the data root keeps valid bindings from being reported missing.
    """
    normalized = file.replace("\\", "/")
    root = Path(data_root).as_posix().strip("/")
    if root and root != "." and normalized.startswith(root + "/"):
        normalized = normalized[len(root) + 1 :]
    return f"{normalized}#{group}"


def _binding_index(case_units: list[Any], data_root: str) -> dict[str, list[dict[str, Any]]]:
    index: dict[str, list[dict[str, Any]]] = {}
    for unit in case_units:
        payload = getattr(unit, "payload", None) or {}
        seeds = payload.get("bindings") if isinstance(payload, dict) else None
        for seed in seeds or []:
            if not isinstance(seed, dict):
                continue
            file = str(seed.get("file") or "")
            group = str(seed.get("group") or "")
            if file and group:
                key = _binding_file_key(file, group, data_root)
                index.setdefault(key, []).append(seed)
    return index


def _binding_diagnostics(
    bindings: dict[str, list[dict[str, Any]]],
    data_files: list[dict[str, Any]],
    data_root: str,
) -> list[dict[str, Any]]:
    available: set[str] = set()
    for file in data_files:
        for group in file.get("groups") or []:
            group_id = group.get("id") if isinstance(group, dict) else None
            if not group_id:
                continue
            path_part, separator, name = str(group_id).partition("#")
            if separator:
                available.add(_binding_file_key(path_part, name, data_root))
            else:
                available.add(str(group_id))
    diagnostics: list[dict[str, Any]] = []
    for key, seeds in bindings.items():
        if key in available:
            continue
        for seed in seeds:
            test_file = str(seed.get("testFile") or "")
            test_name = ".".join(
                part
                for part in [
                    str(seed.get("className") or ""),
                    str(seed.get("testName") or ""),
                ]
                if part
            )
            label = f"（{test_name}）" if test_name else ""
            diagnostics.append(
                {
                    "uri": f"file:{test_file}",
                    "line": int(seed.get("markerLine") or 0),
                    "column": 0,
                    "severity": "error",
                    "code": "BINDING_GROUP",
                    "message": f"yaml_data 绑定的数据组不存在：{key}{label}",
                }
            )
    return diagnostics


_SECRET_KEYS = frozenset(
    {
        "password",
        "passwd",
        "pwd",
        "secret",
        "token",
        "access_token",
        "api_key",
        "apikey",
        "private_key",
    }
)


def _is_secret_key(name: str) -> bool:
    return name.lower() in _SECRET_KEYS


def _filled(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict)):
        return bool(value)
    return True


def _secret_paths(value: Any, prefix: str = "") -> list[str]:
    paths: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if _is_secret_key(str(key)) and _filled(child):
                paths.append(path)
            elif isinstance(child, (dict, list, tuple)):
                paths.extend(_secret_paths(child, path))
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            path = f"{prefix}.{index}" if prefix else str(index)
            if isinstance(child, (dict, list, tuple)):
                paths.extend(_secret_paths(child, path))
    return paths


def _row_label(row: dict[str, Any], group_name: str, index: int) -> str:
    label = row.get("desc") or row.get("id")
    return str(label).strip() if label else f"{group_name}_{index}"


def _group_issues(
    group_name: str,
    fields: list[str],
    rows: list[dict[str, Any]],
    mapped_bindings: list[dict[str, Any]],
    secret_paths: list[str],
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    if not rows:
        issues.append(
            {
                "code": "empty-group",
                "level": "error",
                "message": "group 为空；yaml_data 不允许空组。",
            }
        )
    for index, row in enumerate(rows):
        keys = list(row.keys())
        missing = [field for field in fields if field not in keys]
        extra = [field for field in keys if field not in fields]
        if missing or extra:
            detail = []
            if missing:
                detail.append(f"缺 {', '.join(missing)}")
            if extra:
                detail.append(f"多 {', '.join(extra)}")
            issues.append(
                {
                    "code": "field-mismatch",
                    "level": "error",
                    "message": (
                        f"第 {index + 1} 行（{_row_label(row, group_name, index)}）"
                        f"字段与首行不一致（{'；'.join(detail)}）"
                    ),
                    "row": index,
                }
            )
    if mapped_bindings:
        used = {
            item
            for binding in mapped_bindings
            for item in binding.get("params") or []
        }
        for field in fields:
            if field not in used:
                issues.append(
                    {
                        "code": "unused-field",
                        "level": "warn",
                        "message": f"测试函数没有参数 {field}，该字段会被静默忽略",
                    }
                )
    if secret_paths:
        issues.append(
            {
                "code": "plaintext-secret",
                "level": "warn",
                "message": (
                    f"明文凭据：{'、'.join(secret_paths)}；"
                    "建议改用 secret 引用，避免把演示写法带进真实数据"
                ),
            }
        )
    if fields and "desc" not in fields and "id" not in fields:
        issues.append(
            {
                "code": "missing-identity",
                "level": "warn",
                "message": "缺少 desc / id；pytest case id 会退化为 group_序号，失败后不好定位",
            }
        )
    return issues


def _map_data(
    data_units: list[Any],
    *,
    data_root: str,
    meta: dict[str, Any],
    bindings: dict[str, list[dict[str, Any]]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    files: list[dict[str, Any]] = []
    rows_out: dict[str, Any] = {}
    for unit in data_units:
        relative = str(getattr(unit, "uri", "") or "")
        payload = getattr(unit, "payload", None) or {}
        raw_groups = payload.get("groups") if isinstance(payload, dict) else None
        if not isinstance(raw_groups, list):
            continue
        try:
            data_relative = Path(relative).relative_to(Path(data_root)).as_posix()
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
            columns = [
                {
                    "name": field,
                    "type": "string",
                    "secret": _is_secret_key(field),
                }
                for field in fields
            ]
            rows_out[group_id] = {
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
            mapped_bindings = []
            for seed in bindings.get(f"{data_relative}#{name}", []):
                signature = [
                    str(item)
                    for item in seed.get("signature") or []
                    if isinstance(item, str)
                ]
                provided = set(signature)
                mapped_bindings.append(
                    {
                        "testFile": str(seed.get("testFile") or ""),
                        "className": str(seed.get("className") or ""),
                        "testName": str(seed.get("testName") or ""),
                        "markerLine": int(seed.get("markerLine") or 0),
                        "params": [item for item in signature if item in fields_set],
                        "fixtures": [item for item in signature if item not in fields_set],
                        "unusedFields": [
                            field for field in fields if field not in provided
                        ],
                    }
                )
            secrets: list[str] = []
            for row in rows:
                for path in _secret_paths(row):
                    if path not in secrets:
                        secrets.append(path)
            issues = _group_issues(
                name,
                fields,
                rows,
                mapped_bindings,
                secrets,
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
                    "bindings": mapped_bindings,
                    "issues": issues,
                    "issuesReady": True,
                    "secretPaths": secrets,
                }
            )
        files.append(
            {
                "uri": f"file:{relative}",
                "version": str(getattr(unit, "version", "") or ""),
                "inputs": list(getattr(unit, "inputs", ()) or ()),
                "groups": groups,
            }
        )
    return files, rows_out


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: pytest_analyze.py <config.json>", file=sys.stderr)
        return 2
    config_path = Path(sys.argv[1])
    config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    project_root = Path(str(config["projectRoot"])).resolve()
    cache_root = Path(str(config["cacheRoot"])).resolve()
    output = Path(str(config["output"]))
    paths = [str(item) for item in config.get("paths") or []]
    if not paths:
        paths = ["."]
    data_root = str(config.get("dataRoot") or "test_data/test_cases")
    meta_file = _meta_file(project_root, data_root)
    mode = str(config.get("mode") or "all")
    files = [str(item) for item in config.get("files") or [] if isinstance(item, str)]
    if config.get("env"):
        os.environ["AUTOTEST_ENV"] = str(config["env"])

    diagnostics: list[dict[str, Any]] = []
    case_units: list[Any] = []
    case_meta: dict[str, Any] = {}
    case_warnings: list[dict[str, Any]] = []
    try:
        case_units, case_meta, case_warnings = case_provider.compute(
            project_root,
            cache_root=cache_root,
            mode=mode,
            files=[item for item in files if item.endswith(".py")],
            options={"paths": tuple(paths)},
        )
    except CollectionError as exc:
        diagnostics.append(_diagnostic(paths[0], "PY_COLLECT", str(exc)))
    except Exception as exc:  # analysis failure must not kill the application
        diagnostics.append(_diagnostic(paths[0], "PY_ANALYZE", f"{exc}"))

    data_units: list[Any] = []
    data_warnings: list[dict[str, Any]] = []
    meta_unit: Any = None
    meta_warnings: list[dict[str, Any]] = []
    try:
        data_units, _data_meta, data_warnings = data_provider.compute(
            project_root,
            cache_root=cache_root,
            mode=mode,
            files=[item for item in files if not item.endswith(".py")],
            options={"dataRoot": data_root, "metaFile": meta_file},
        )
        meta_unit, meta_warnings = data_provider.compute_meta(
            project_root,
            cache_root=cache_root,
            options={"dataRoot": data_root, "metaFile": meta_file},
        )
    except Exception as exc:  # data failure must not hide collected cases
        diagnostics.append(_diagnostic(data_root, "YAML_ANALYZE", f"{exc}"))

    for issue in case_warnings:
        mapped = _warning_diagnostic(paths[0], issue)
        if mapped:
            diagnostics.append(mapped)
    for unit in case_units:
        for issue in getattr(unit, "warnings", ()) or ():
            mapped = _warning_diagnostic(str(getattr(unit, "uri", "") or ""), issue)
            if mapped:
                diagnostics.append(mapped)
    for issue in data_warnings:
        mapped = _warning_diagnostic(data_root, issue)
        if mapped:
            diagnostics.append(mapped)
    for issue in meta_warnings:
        mapped = _warning_diagnostic("group-meta.yaml", issue)
        if mapped:
            diagnostics.append(mapped)
    for unit in data_units:
        for issue in getattr(unit, "warnings", ()) or ():
            mapped = _warning_diagnostic(str(getattr(unit, "uri", "") or ""), issue)
            if mapped:
                diagnostics.append(mapped)

    bindings = _binding_index(case_units, data_root)
    meta_payload = {}
    if meta_unit is not None and isinstance(getattr(meta_unit, "payload", None), dict):
        meta_payload = meta_unit.payload.get("meta") or {}
    data_files, rows = _map_data(
        data_units,
        data_root=data_root,
        meta=meta_payload if isinstance(meta_payload, dict) else {},
        bindings=bindings,
    )
    diagnostics.extend(_binding_diagnostics(bindings, data_files, data_root))
    case_files = []
    for unit in case_units:
        payload = getattr(unit, "payload", None) or {}
        case_files.append(
            {
                "uri": f"file:{unit.uri}",
                "version": str(getattr(unit, "version", "") or ""),
                "inputs": list(getattr(unit, "inputs", ()) or ()),
                "cases": payload.get("cases") if isinstance(payload, dict) else [],
                "bindings": payload.get("bindings") if isinstance(payload, dict) else [],
            }
        )

    result = {
        "schemaVersion": 1,
        "generatedAt": __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc
        ).isoformat(),
        "projectRoot": str(project_root),
        "paths": paths,
        "dataRoot": data_root,
        "metaFile": meta_file,
        "pytestVersion": case_meta.get("pytest"),
        "env": case_meta.get("env"),
        "providerVersions": PROVIDER_VERSIONS,
        "caseFiles": case_files,
        "dataFiles": data_files,
        "rows": rows,
        "diagnostics": diagnostics,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".tmp")
    temporary.write_text(
        json.dumps(json_safe(result), ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    os.replace(temporary, output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
