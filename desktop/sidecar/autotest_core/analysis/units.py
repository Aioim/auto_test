"""Validation of analyzed units and their payloads.

The host never trusts an adapter's JSON: every unit that enters the projection
passes through this module first. Validation is intentionally independent of
the transport (it takes plain ``dict`` values), so the same checks run for a
non-streaming response, a streamed batch, and conformance fixtures.

Contract (design doc 4.2 / 4.3 / 6.4):

* unit ``kind`` is ``case`` or ``data``;
* ``uri`` is ``file:<project-relative POSIX>`` or ``virtual:<engine id>``;
* ``version`` identifies the payload revision (1..64 chars);
* ``case.key`` is unique across the whole analysis;
* ``data`` group ids are unique and ``source.uri`` is a valid URI.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, NoReturn

__all__ = [
    "DATA_FORMATS",
    "DIAGNOSTIC_SEVERITIES",
    "ISSUE_LEVELS",
    "UnitError",
    "validate_analyze_result",
    "validate_batch",
    "validate_case_unit",
    "validate_data_unit",
    "validate_diagnostic",
    "validate_unit",
]

DATA_FORMATS = frozenset({"yaml", "csv", "json", "db", "inline"})
GROUP_FORMS = frozenset({"list", "mapping"})
DIAGNOSTIC_SEVERITIES = frozenset({"error", "warning", "info", "hint"})
ISSUE_LEVELS = frozenset({"info", "warn", "error"})
#: A data group cannot be referenced by more test functions than this; the cap
#: keeps one malformed adapter from shipping an unbounded unit.
MAX_BINDINGS_PER_GROUP = 2000

_URI_PREFIXES = ("file:", "virtual:")
_DRIVE_RE = re.compile(r"^[a-zA-Z]:")


class UnitError(ValueError):
    """An adapter produced a unit that violates the host contract."""

    code = "E_ENGINE_SCHEMA"

    def __init__(self, message: str, *, field_name: str | None = None) -> None:
        self.message = message
        self.field_name = field_name
        super().__init__(message)

    def as_data(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "stage": "units",
            "message": self.message,
            **({"field": self.field_name} if self.field_name else {}),
        }


def _fail(message: str, field_name: str | None = None) -> NoReturn:
    raise UnitError(message, field_name=field_name)


def _object(value: Any, field_name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        _fail(f"{field_name} 必须是对象", field_name)
    return value


def _string(
    value: Any,
    field_name: str,
    *,
    max_len: int = 4096,
    allow_empty: bool = False,
) -> str:
    if not isinstance(value, str):
        _fail(f"{field_name} 必须是字符串", field_name)
    if not allow_empty and not value.strip():
        _fail(f"{field_name} 不能为空", field_name)
    if len(value) > max_len:
        _fail(f"{field_name} 过长（>{max_len}）", field_name)
    return value


def _optional_string(value: Any, field_name: str, *, max_len: int = 4096) -> str | None:
    if value is None:
        return None
    return _string(value, field_name, max_len=max_len, allow_empty=True)


def _string_list(value: Any, field_name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        _fail(f"{field_name} 必须是字符串数组", field_name)
    result: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            _fail(f"{field_name}[{index}] 必须是非空字符串", f"{field_name}[{index}]")
        result.append(item)
    return tuple(result)


def _non_negative_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        _fail(f"{field_name} 必须是非负整数", field_name)
    return value


def _relative_file_path(path: str, field_name: str) -> str:
    if not path:
        _fail(f"{field_name} 不能为空", field_name)
    if "\\" in path:
        _fail(f"{field_name} 必须使用 POSIX 分隔符", field_name)
    if path.startswith("/") or _DRIVE_RE.match(path):
        _fail(f"{field_name} 必须是项目相对路径", field_name)
    parts = path.split("/")
    if any(part == ".." for part in parts):
        _fail(f"{field_name} 不能包含 ..", field_name)
    return path


def parse_uri(uri: Any, field_name: str) -> tuple[str, str]:
    """Split and validate a data URI; returns ``(scheme, value)``."""
    text = _string(uri, field_name, max_len=1024)
    for prefix in _URI_PREFIXES:
        if text.startswith(prefix):
            value = text[len(prefix) :]
            if prefix == "file:":
                return "file", _relative_file_path(value, field_name)
            if not value or value.startswith("/") or ".." in value.split("/"):
                _fail(f"{field_name} 的 virtual id 非法", field_name)
            return "virtual", value
    _fail(
        f"{field_name} 必须以 file: 或 virtual: 开头",
        field_name,
    )
    raise AssertionError("unreachable")  # pragma: no cover


def validate_locator(value: Any, field_name: str) -> dict[str, Any]:
    locator = _object(value, field_name)
    uri = _relative_file_path(
        _string(locator.get("uri"), f"{field_name}.uri", max_len=1024),
        f"{field_name}.uri",
    )
    line = 0
    if locator.get("line") is not None:
        line = _non_negative_int(locator["line"], f"{field_name}.line")
    end_line = line
    if locator.get("endLine") is not None:
        end_line = _non_negative_int(locator["endLine"], f"{field_name}.endLine")
        if end_line < line:
            _fail(f"{field_name}.endLine 不能小于 line", f"{field_name}.endLine")
    return {"uri": uri, "line": line, "endLine": end_line}


def validate_case(payload: Any, field_name: str) -> dict[str, Any]:
    """Validate one Case object from a ``case`` unit payload."""
    case = _object(payload, field_name)
    key = _string(case.get("key"), f"{field_name}.key", max_len=1024)
    title = _string(case.get("title"), f"{field_name}.title", max_len=4096)
    locator = validate_locator(case["locator"], f"{field_name}.locator") if "locator" in case else None
    result_keys = _string_list(case.get("resultKeys"), f"{field_name}.resultKeys")
    run_target = _optional_string(case.get("runTarget"), f"{field_name}.runTarget", max_len=1024)
    traits = case.get("traits", {})
    if traits is None:
        traits = {}
    traits = dict(_object(traits, f"{field_name}.traits"))
    return {
        "key": key,
        "title": title,
        "locator": locator,
        "resultKeys": list(result_keys),
        "runTarget": run_target,
        "traits": traits,
    }


def validate_data_group(payload: Any, field_name: str) -> dict[str, Any]:
    group = _object(payload, field_name)
    group_id = _string(group.get("id"), f"{field_name}.id", max_len=1024)
    name = _string(group.get("name"), f"{field_name}.name", max_len=512)
    source = _object(group.get("source"), f"{field_name}.source")
    scheme, value = parse_uri(source.get("uri"), f"{field_name}.source.uri")
    fmt = _string(source.get("format"), f"{field_name}.source.format", max_len=16)
    if fmt not in DATA_FORMATS:
        _fail(f"{field_name}.source.format 非法：{fmt}", f"{field_name}.source.format")
    ranges: list[dict[str, int]] = []
    raw_ranges = source.get("ranges")
    if raw_ranges is not None:
        if not isinstance(raw_ranges, list):
            _fail(f"{field_name}.source.ranges 必须是数组", f"{field_name}.source.ranges")
        for index, item in enumerate(raw_ranges):
            range_field = f"{field_name}.source.ranges[{index}]"
            entry = _object(item, range_field)
            start = _non_negative_int(entry.get("startLine"), f"{range_field}.startLine")
            end = _non_negative_int(entry.get("endLine"), f"{range_field}.endLine")
            if end < start:
                _fail(f"{range_field}.endLine 不能小于 startLine", f"{range_field}.endLine")
            ranges.append({"startLine": start, "endLine": end})
    columns: list[dict[str, Any]] = []
    raw_columns = group.get("columns", [])
    if raw_columns is not None:
        if not isinstance(raw_columns, list):
            _fail(f"{field_name}.columns 必须是数组", f"{field_name}.columns")
        for index, item in enumerate(raw_columns):
            column_field = f"{field_name}.columns[{index}]"
            column = _object(item, column_field)
            columns.append(
                {
                    "name": _string(column.get("name"), f"{column_field}.name", max_len=256),
                    "type": _string(
                        column.get("type", "string"),
                        f"{column_field}.type",
                        max_len=64,
                    ),
                    "secret": bool(column.get("secret", False)),
                }
            )
    row_count = 0
    if group.get("rowCount") is not None:
        row_count = _non_negative_int(group["rowCount"], f"{field_name}.rowCount")
    labels = group.get("labels", {})
    if labels is None:
        labels = {}
    labels = dict(_object(labels, f"{field_name}.labels"))
    # ``desc``/``form`` are display hints from the engine; they are optional
    # because not every data source has a notion of either.
    desc = ""
    if group.get("desc") is not None:
        desc = _string(
            group["desc"],
            f"{field_name}.desc",
            max_len=4096,
            allow_empty=True,
        )
    form = "mapping"
    if group.get("form") is not None:
        form = _string(group["form"], f"{field_name}.form", max_len=16)
        if form not in GROUP_FORMS:
            _fail(f"{field_name}.form 非法：{form}", f"{field_name}.form")
    issues: list[dict[str, Any]] = []
    raw_issues = group.get("issues", [])
    if raw_issues is not None:
        if not isinstance(raw_issues, list):
            _fail(f"{field_name}.issues 必须是数组", f"{field_name}.issues")
        for index, item in enumerate(raw_issues):
            issue_field = f"{field_name}.issues[{index}]"
            issue = _object(item, issue_field)
            level = _string(issue.get("level", "warn"), f"{issue_field}.level", max_len=16)
            if level not in ISSUE_LEVELS:
                _fail(f"{issue_field}.level 非法：{level}", f"{issue_field}.level")
            issues.append(
                {
                    "code": _string(issue.get("code"), f"{issue_field}.code", max_len=128),
                    "level": level,
                    "message": _string(
                        issue.get("message"),
                        f"{issue_field}.message",
                        max_len=4096,
                    ),
                }
            )
    bindings: list[dict[str, Any]] = []
    raw_bindings = group.get("bindings", [])
    if raw_bindings is not None:
        if not isinstance(raw_bindings, list):
            _fail(f"{field_name}.bindings 必须是数组", f"{field_name}.bindings")
        if len(raw_bindings) > MAX_BINDINGS_PER_GROUP:
            _fail(
                f"{field_name}.bindings 最多 {MAX_BINDINGS_PER_GROUP} 条",
                f"{field_name}.bindings",
            )
        for index, item in enumerate(raw_bindings):
            binding_field = f"{field_name}.bindings[{index}]"
            binding = _object(item, binding_field)
            bindings.append(
                {
                    "testFile": _relative_file_path(
                        _string(
                            binding.get("testFile"),
                            f"{binding_field}.testFile",
                            max_len=1024,
                        ),
                        f"{binding_field}.testFile",
                    ),
                    "className": _optional_string(
                        binding.get("className"),
                        f"{binding_field}.className",
                        max_len=512,
                    )
                    or "",
                    "testName": _string(
                        binding.get("testName"),
                        f"{binding_field}.testName",
                        max_len=512,
                    ),
                    "markerLine": _non_negative_int(
                        binding.get("markerLine", 0),
                        f"{binding_field}.markerLine",
                    ),
                    "params": list(
                        _string_list(binding.get("params"), f"{binding_field}.params")
                    ),
                    "fixtures": list(
                        _string_list(
                            binding.get("fixtures"), f"{binding_field}.fixtures"
                        )
                    ),
                }
            )
    return {
        "id": group_id,
        "name": name,
        "source": {
            "uri": f"{scheme}:{value}",
            "format": fmt,
            **({"ranges": ranges} if ranges else {}),
        },
        "columns": columns,
        "rowCount": row_count,
        "labels": labels,
        "issues": issues,
        "desc": desc,
        "form": form,
        "bindings": bindings,
    }


def validate_diagnostic(value: Any, field_name: str) -> dict[str, Any]:
    diagnostic = _object(value, field_name)
    severity = _string(
        diagnostic.get("severity"), f"{field_name}.severity", max_len=16
    )
    if severity not in DIAGNOSTIC_SEVERITIES:
        _fail(
            f"{field_name}.severity 非法：{severity}",
            f"{field_name}.severity",
        )
    line = _non_negative_int(diagnostic.get("line", 0), f"{field_name}.line")
    column = 0
    if diagnostic.get("column") is not None:
        column = _non_negative_int(diagnostic["column"], f"{field_name}.column")
    return {
        "uri": _relative_file_path(
            _string(diagnostic.get("uri"), f"{field_name}.uri", max_len=1024),
            f"{field_name}.uri",
        ),
        "line": line,
        "column": column,
        "severity": severity,
        "code": _string(diagnostic.get("code"), f"{field_name}.code", max_len=128),
        "message": _string(
            diagnostic.get("message"),
            f"{field_name}.message",
            max_len=4096,
        ),
    }


def validate_unit(
    value: Any,
    *,
    field_name: str = "unit",
    seen_keys: set[str] | None = None,
    seen_group_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Validate one unit and return a normalized copy."""
    unit = _object(value, field_name)
    kind = _string(unit.get("kind"), f"{field_name}.kind", max_len=16)
    if kind not in ("case", "data"):
        _fail(f"{field_name}.kind 非法：{kind}", f"{field_name}.kind")
    uri = _string(unit.get("uri"), f"{field_name}.uri", max_len=1024)
    scheme, uri_value = parse_uri(uri, f"{field_name}.uri")
    version = _string(unit.get("version"), f"{field_name}.version", max_len=64)
    inputs = _string_list(unit.get("inputs"), f"{field_name}.inputs")
    payload = _object(unit.get("payload"), f"{field_name}.payload")
    result: dict[str, Any] = {
        "kind": kind,
        "uri": f"{scheme}:{uri_value}",
        "version": version,
        "inputs": list(inputs),
        "payload": {},
    }
    if kind == "case":
        if scheme != "file":
            _fail(f"{field_name}.uri 的 case 单位必须是 file: 路径", f"{field_name}.uri")
        raw_cases = payload.get("cases")
        if not isinstance(raw_cases, list):
            _fail(f"{field_name}.payload.cases 必须是数组", f"{field_name}.payload.cases")
        seen = seen_keys if seen_keys is not None else set()
        cases: list[dict[str, Any]] = []
        for index, raw_case in enumerate(raw_cases):
            case = validate_case(raw_case, f"{field_name}.payload.cases[{index}]")
            if case["key"] in seen:
                _fail(
                    f"用例 key 重复：{case['key']}",
                    f"{field_name}.payload.cases[{index}].key",
                )
            seen.add(case["key"])
            cases.append(case)
        result["payload"] = {"cases": cases}
    else:
        raw_groups = payload.get("groups")
        if not isinstance(raw_groups, list):
            _fail(f"{field_name}.payload.groups 必须是数组", f"{field_name}.payload.groups")
        seen = seen_group_ids if seen_group_ids is not None else set()
        groups: list[dict[str, Any]] = []
        for index, raw_group in enumerate(raw_groups):
            group = validate_data_group(raw_group, f"{field_name}.payload.groups[{index}]")
            if group["id"] in seen:
                _fail(
                    f"数据组 id 重复：{group['id']}",
                    f"{field_name}.payload.groups[{index}].id",
                )
            seen.add(group["id"])
            groups.append(group)
        result["payload"] = {"groups": groups}
    return result


def validate_case_unit(value: Any, *, field_name: str = "unit") -> dict[str, Any]:
    unit = validate_unit(value, field_name=field_name)
    if unit["kind"] != "case":
        _fail(f"{field_name}.kind 必须是 case", f"{field_name}.kind")
    return unit


def validate_data_unit(value: Any, *, field_name: str = "unit") -> dict[str, Any]:
    unit = validate_unit(value, field_name=field_name)
    if unit["kind"] != "data":
        _fail(f"{field_name}.kind 必须是 data", f"{field_name}.kind")
    return unit


def validate_batch(
    value: Any,
    *,
    field_name: str = "batch",
    seen_keys: set[str] | None = None,
    seen_group_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Validate one ``analyze.batch`` payload."""
    batch = _object(value, field_name)
    analysis_id = _string(batch.get("analysisId"), f"{field_name}.analysisId", max_len=128)
    seq = _non_negative_int(batch.get("seq"), f"{field_name}.seq")
    raw_units = batch.get("units", [])
    if not isinstance(raw_units, list):
        _fail(f"{field_name}.units 必须是数组", f"{field_name}.units")
    keys = seen_keys if seen_keys is not None else set()
    groups_seen = seen_group_ids if seen_group_ids is not None else set()
    units = [
        validate_unit(
            item,
            field_name=f"{field_name}.units[{index}]",
            seen_keys=keys,
            seen_group_ids=groups_seen,
        )
        for index, item in enumerate(raw_units)
    ]
    diagnostics = _diagnostics(batch.get("diagnostics", []), f"{field_name}.diagnostics")
    return {
        "analysisId": analysis_id,
        "seq": seq,
        "units": units,
        "diagnostics": diagnostics,
    }


def _diagnostics(value: Any, field_name: str) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list):
        _fail(f"{field_name} 必须是数组", field_name)
    return [
        validate_diagnostic(item, f"{field_name}[{index}]")
        for index, item in enumerate(value)
    ]


def validate_analyze_result(
    value: Any,
    *,
    field_name: str = "analyze",
    seen_keys: set[str] | None = None,
    seen_group_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Validate a non-streaming ``analyze`` response."""
    result = _object(value, field_name)
    raw_units = result.get("units")
    if not isinstance(raw_units, list):
        _fail(f"{field_name}.units 必须是数组", f"{field_name}.units")
    keys = seen_keys if seen_keys is not None else set()
    groups_seen = seen_group_ids if seen_group_ids is not None else set()
    units = [
        validate_unit(
            item,
            field_name=f"{field_name}.units[{index}]",
            seen_keys=keys,
            seen_group_ids=groups_seen,
        )
        for index, item in enumerate(raw_units)
    ]
    stale = _string_list(result.get("stale"), f"{field_name}.stale")
    meta = result.get("meta", {})
    if meta is None:
        meta = {}
    meta = dict(_object(meta, f"{field_name}.meta"))
    return {
        "units": units,
        "diagnostics": _diagnostics(
            result.get("diagnostics", []), f"{field_name}.diagnostics"
        ),
        "stale": list(stale),
        "meta": meta,
    }
