"""Engine manifest v2 (``autotest.engine.yaml``).

The manifest is the only engine knowledge the host has before spawning code:
language profile, how to run tests, how to analyze results, which project roots
may be edited, and how to watch files. It is validated **strictly**: unknown
fields are rejected so a typo cannot silently disable behaviour, and every
placeholder in a command template is scoped (``{target}`` may not appear in the
base ``argv``, ``{resultsDir}`` may not appear in ``targets.argv``).

Capabilities are not declared; they are derived from the structure of the
manifest (design doc 5.2), so the two can never contradict each other.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..errors import RpcError
from ..protocol.version import ProtocolVersion
from . import yaml_min

__all__ = [
    "CAPABILITIES",
    "DEFAULT_JOIN",
    "MANIFEST_FILE",
    "SCHEMA_VERSION",
    "AdapterSpec",
    "AnalysisSpec",
    "AuthoringRoot",
    "AuthoringSpec",
    "CreateSpec",
    "EngineManifest",
    "EnvSpec",
    "ExecutionSpec",
    "FilterSpec",
    "IntegritySpec",
    "LanguageSpec",
    "ManifestError",
    "ResultsSpec",
    "RuntimeSpec",
    "TargetsSpec",
    "ToolProbe",
    "ValidateSpec",
    "WatchSpec",
    "load_manifest",
    "load_manifest_text",
    "parse_manifest",
]

MANIFEST_FILE = "autotest.engine.yaml"
SCHEMA_VERSION = 2

#: Derived capability vocabulary (design doc 5.2).
CAPABILITIES: frozenset[str] = frozenset(
    {"run", "results", "cases", "data", "edit", "validate", "create"}
)

KINDS: frozenset[str] = frozenset({"builtin", "installed", "project"})
ROOT_KINDS: frozenset[str] = frozenset({"code", "testCase", "testData"})
EXECUTION_MODES: frozenset[str] = frozenset({"command", "adapter", "none"})
TARGET_MODES: frozenset[str] = frozenset({"file", "case"})
RESULT_FORMATS: frozenset[str] = frozenset({"junit", "allure", "ctrf"})
CLEAN_MODES: frozenset[str] = frozenset({"none", "run"})
ARTIFACT_MODES: frozenset[str] = frozenset({"copy", "reference"})
VALIDATE_LEVELS: frozenset[str] = frozenset({"syntax", "collect", "none"})
PROVIDES: frozenset[str] = frozenset({"cases", "data"})

DEFAULT_JOIN: tuple[str, ...] = ("key", "resultKeys", "title")
DEFAULT_RETENTION_RUNS = 50
DEFAULT_RETENTION_BYTES = 2 * 1024 * 1024 * 1024
DEFAULT_MAX_ANALYZE_MS = 120_000

#: Placeholder scopes. A token used outside its scope fails validation.
BASE_TOKENS: frozenset[str] = frozenset({"resultsDir", "projectRoot", "python"})
TARGET_TOKENS: frozenset[str] = frozenset({"target", "targets"})
VALUE_TOKENS: frozenset[str] = frozenset({"value"})

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")
_TOKEN_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
_FILTER_RE = re.compile(r"^[a-z][a-zA-Z0-9_-]{0,31}$")
_PLACEHOLDER_RE = re.compile(r"\{([^{}]*)\}")
_EXTENSION_RE = re.compile(r"^\.[A-Za-z0-9_+.-]{1,15}$")

_TOP_KEYS = frozenset(
    {
        "schemaVersion",
        "id",
        "name",
        "version",
        "kind",
        "protocol",
        "language",
        "runtime",
        "execution",
        "analysis",
        "authoring",
        "watch",
        "integrity",
    }
)
_LANGUAGE_KEYS = frozenset({"id", "extensions", "testPatterns", "dataPatterns"})
_RUNTIME_KEYS = frozenset({"kind", "tools", "env"})
_TOOL_KEYS = frozenset({"name", "probe", "minVersion"})
_EXECUTION_KEYS = frozenset(
    {"mode", "cwd", "argv", "targets", "filters", "env", "results"}
)
_TARGETS_KEYS = frozenset({"mode", "argv", "join", "default"})
_ENV_KEYS = frozenset({"argv"})
_RESULTS_KEYS = frozenset({"format", "dir", "clean", "artifacts", "retention", "join"})
_RETENTION_KEYS = frozenset({"maxRuns", "maxBytes"})
_ANALYSIS_KEYS = frozenset(
    {"adapter", "provides", "schema", "globalInputs", "extensions", "maxAnalyzeMs"}
)
_ADAPTER_KEYS = frozenset({"command", "cwd", "env"})
_AUTHORING_KEYS = frozenset({"roots", "validate", "create"})
_ROOT_KEYS = frozenset({"rootKind", "include", "exclude"})
_VALIDATE_KEYS = frozenset({"level", "timeoutSec"})
_CREATE_KEYS = frozenset({"id", "name", "template", "target", "rootKind", "fields"})
_FIELD_KEYS = frozenset({"name", "type", "required", "default", "label", "help"})
_WATCH_KEYS = frozenset({"extensions", "ignore"})
_INTEGRITY_KEYS = frozenset({"files"})

_MISSING = object()


class ManifestError(ValueError):
    """A manifest is missing, unreadable or does not match the v2 schema."""

    code = "E_ENGINE_SCHEMA"

    def __init__(
        self,
        message: str,
        *,
        path: Path | None = None,
        field_name: str | None = None,
    ) -> None:
        self.message = message
        self.path = path
        self.field_name = field_name
        super().__init__(message)

    def as_data(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "stage": "manifest",
            "message": self.message,
            "detail": str(self.path) if self.path else None,
            **({"field": self.field_name} if self.field_name else {}),
        }


# ---------------------------------------------------------------------------
# Spec dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LanguageSpec:
    id: str
    extensions: tuple[str, ...] = ()
    test_patterns: tuple[str, ...] = ()
    data_patterns: tuple[str, ...] = ()


@dataclass(frozen=True)
class ToolProbe:
    name: str
    probe: tuple[str, ...]
    min_version: str | None = None


@dataclass(frozen=True)
class RuntimeSpec:
    kind: str
    tools: tuple[ToolProbe, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class AdapterSpec:
    command: tuple[str, ...]
    cwd: str = "."
    env: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class AnalysisSpec:
    adapter: AdapterSpec | None
    provides: tuple[str, ...] = ()
    schema: int = 1
    global_inputs: tuple[str, ...] = ()
    extensions: tuple[str, ...] = ()
    max_analyze_ms: int = DEFAULT_MAX_ANALYZE_MS


@dataclass(frozen=True)
class TargetsSpec:
    mode: str
    argv: tuple[str, ...]
    join: str = ","
    default: tuple[str, ...] = ()


@dataclass(frozen=True)
class FilterSpec:
    name: str
    argv: tuple[str, ...]


@dataclass(frozen=True)
class EnvSpec:
    argv: tuple[str, ...] = ()


@dataclass(frozen=True)
class ResultsSpec:
    format: str
    dir: str
    clean: str = "run"
    artifacts: str = "copy"
    max_runs: int = DEFAULT_RETENTION_RUNS
    max_bytes: int = DEFAULT_RETENTION_BYTES
    join: tuple[str, ...] = DEFAULT_JOIN


@dataclass(frozen=True)
class ExecutionSpec:
    mode: str = "none"
    cwd: str = "."
    argv: tuple[str, ...] = ()
    targets: TargetsSpec | None = None
    filters: tuple[FilterSpec, ...] = ()
    env: EnvSpec = field(default_factory=EnvSpec)
    results: ResultsSpec | None = None


@dataclass(frozen=True)
class AuthoringRoot:
    root_kind: str
    include: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()


@dataclass(frozen=True)
class ValidateSpec:
    #: ``none`` unless the manifest opts in; ``validate`` is an explicit promise.
    level: str = "none"
    timeout_sec: float = 10.0


@dataclass(frozen=True)
class CreateField:
    name: str
    type: str = "string"
    required: bool = False
    default: Any = None
    label: str | None = None
    help: str | None = None


@dataclass(frozen=True)
class CreateSpec:
    id: str
    name: str
    template: str
    target: str
    root_kind: str = "testCase"
    fields: tuple[CreateField, ...] = ()


@dataclass(frozen=True)
class AuthoringSpec:
    roots: tuple[AuthoringRoot, ...] = ()
    validate: ValidateSpec = field(default_factory=ValidateSpec)
    create: tuple[CreateSpec, ...] = ()


@dataclass(frozen=True)
class WatchSpec:
    extensions: tuple[str, ...] = ()
    ignore: tuple[str, ...] = ()


@dataclass(frozen=True)
class IntegritySpec:
    files: str | None = None


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _fail(
    message: str,
    *,
    field_name: str | None = None,
    path: Path | None = None,
) -> None:
    raise ManifestError(message, field_name=field_name, path=path)


def _mapping(value: Any, field_name: str, *, path: Path | None = None) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        _fail(
            f"{field_name} 必须是对象",
            field_name=field_name,
            path=path,
        )
    return value


def _check_keys(
    value: Mapping[str, Any],
    allowed: frozenset[str],
    field_name: str,
    *,
    path: Path | None = None,
) -> None:
    unknown = sorted(set(value) - allowed)
    if unknown:
        unknown_field = f"{field_name}.{unknown[0]}" if field_name else unknown[0]
        _fail(
            f"{field_name or '清单'} 包含未知字段：{', '.join(unknown)}",
            field_name=unknown_field,
            path=path,
        )


def _required(value: Mapping[str, Any], key: str, field_name: str, *, path: Path | None) -> Any:
    if key not in value or value[key] is None:
        _fail(
            f"缺少必填字段 {field_name}.{key}",
            field_name=f"{field_name}.{key}",
            path=path,
        )
    return value[key]


def _string(
    value: Any,
    field_name: str,
    *,
    path: Path | None = None,
    min_len: int = 1,
    max_len: int = 4096,
    pattern: re.Pattern[str] | None = None,
    default: Any = _MISSING,
) -> str:
    if value is _MISSING:
        if default is _MISSING:
            _fail(f"缺少字段 {field_name}", field_name=field_name, path=path)
        return default
    if not isinstance(value, str):
        _fail(f"{field_name} 必须是字符串", field_name=field_name, path=path)
    text = value.strip()
    if len(text) < min_len:
        _fail(f"{field_name} 不能为空", field_name=field_name, path=path)
    if len(text) > max_len:
        _fail(f"{field_name} 过长（>{max_len}）", field_name=field_name, path=path)
    if pattern is not None and not pattern.match(text):
        _fail(
            f"{field_name} 格式非法：{text!r}",
            field_name=field_name,
            path=path,
        )
    return text


def _positive_int(
    value: Any,
    field_name: str,
    *,
    path: Path | None = None,
    default: Any = _MISSING,
    maximum: int | None = None,
) -> int:
    if value is _MISSING:
        if default is _MISSING:
            _fail(f"缺少字段 {field_name}", field_name=field_name, path=path)
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        _fail(f"{field_name} 必须是正整数", field_name=field_name, path=path)
    if maximum is not None and value > maximum:
        _fail(f"{field_name} 超过上限 {maximum}", field_name=field_name, path=path)
    return value


def _string_list(
    value: Any,
    field_name: str,
    *,
    path: Path | None = None,
    default: tuple[str, ...] = (),
    pattern: re.Pattern[str] | None = None,
    unique: bool = False,
    allow_empty: bool = True,
) -> tuple[str, ...]:
    if value is _MISSING or value is None:
        return default
    if not isinstance(value, list):
        _fail(f"{field_name} 必须是数组", field_name=field_name, path=path)
    items: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str):
            _fail(
                f"{field_name}[{index}] 必须是字符串",
                field_name=f"{field_name}[{index}]",
                path=path,
            )
        text = item.strip()
        if not text:
            _fail(
                f"{field_name}[{index}] 不能为空",
                field_name=f"{field_name}[{index}]",
                path=path,
            )
        if pattern is not None and not pattern.match(text):
            _fail(
                f"{field_name}[{index}] 格式非法：{text!r}",
                field_name=f"{field_name}[{index}]",
                path=path,
            )
        items.append(text)
    if not allow_empty and not items:
        _fail(f"{field_name} 不能为空数组", field_name=field_name, path=path)
    if unique and len(set(items)) != len(items):
        _fail(f"{field_name} 存在重复项", field_name=field_name, path=path)
    return tuple(items)


def _string_map(
    value: Any,
    field_name: str,
    *,
    path: Path | None = None,
) -> Mapping[str, str]:
    if value is _MISSING or value is None:
        return {}
    data = _mapping(value, field_name, path=path)
    result: dict[str, str] = {}
    for key, item in data.items():
        if not isinstance(key, str) or not key.strip():
            _fail(f"{field_name} 的键必须是非空字符串", field_name=field_name, path=path)
        if not isinstance(item, str):
            _fail(
                f"{field_name}.{key} 必须是字符串",
                field_name=f"{field_name}.{key}",
                path=path,
            )
        result[key] = item
    return result


def _relative_path(value: Any, field_name: str, *, path: Path | None = None) -> str:
    """A project/engine-relative POSIX path: no drive, no ``..``, no ``\\``."""
    text = _string(value, field_name, path=path)
    if "\\" in text:
        _fail(
            f"{field_name} 必须使用 POSIX 分隔符 /",
            field_name=field_name,
            path=path,
        )
    if text.startswith("/") or re.match(r"^[a-zA-Z]:", text):
        _fail(f"{field_name} 必须是相对路径", field_name=field_name, path=path)
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        _fail(f"{field_name} 不能包含 ..", field_name=field_name, path=path)
    return "/".join(parts) or "."


def _argv(
    value: Any,
    field_name: str,
    *,
    path: Path | None = None,
    allowed_tokens: frozenset[str],
    required: bool = True,
) -> tuple[str, ...]:
    if value is _MISSING or value is None:
        if required:
            _fail(f"缺少字段 {field_name}", field_name=field_name, path=path)
        return ()
    if not isinstance(value, list):
        _fail(f"{field_name} 必须是字符串数组", field_name=field_name, path=path)
    argv: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str):
            _fail(
                f"{field_name}[{index}] 必须是字符串",
                field_name=f"{field_name}[{index}]",
                path=path,
            )
        _check_placeholders(
            item,
            f"{field_name}[{index}]",
            allowed_tokens=allowed_tokens,
            path=path,
        )
        argv.append(item)
    if not argv:
        if required:
            _fail(f"{field_name} 不能为空数组", field_name=field_name, path=path)
        return ()
    if not argv[0]:
        _fail(f"{field_name}[0] 不能为空", field_name=f"{field_name}[0]", path=path)
    return tuple(argv)


def _check_placeholders(
    text: str,
    field_name: str,
    *,
    allowed_tokens: frozenset[str],
    path: Path | None = None,
) -> None:
    for match in _PLACEHOLDER_RE.finditer(text):
        token = match.group(1)
        if token not in allowed_tokens:
            allowed = ", ".join(sorted(allowed_tokens)) or "（无）"
            _fail(
                f"{field_name} 使用了越界占位符 {{{token}}}；允许：{allowed}",
                field_name=field_name,
                path=path,
            )
    # A lone brace is almost always a typo in a template; reject it early.
    stripped = _PLACEHOLDER_RE.sub("", text)
    if "{" in stripped or "}" in stripped:
        _fail(
            f"{field_name} 含有不成对的占位符花括号",
            field_name=field_name,
            path=path,
        )


# ---------------------------------------------------------------------------
# Section parsers
# ---------------------------------------------------------------------------


def _parse_language(value: Any, *, path: Path | None) -> LanguageSpec:
    data = _mapping(value, "language", path=path)
    _check_keys(data, _LANGUAGE_KEYS, "language", path=path)
    language_id = _string(
        _required(data, "id", "language", path=path),
        "language.id",
        path=path,
        max_len=64,
        pattern=_TOKEN_RE,
    )
    extensions = _string_list(
        data.get("extensions", _MISSING),
        "language.extensions",
        path=path,
        pattern=_EXTENSION_RE,
        unique=True,
    )
    test_patterns = _string_list(
        data.get("testPatterns", _MISSING),
        "language.testPatterns",
        path=path,
    )
    data_patterns = _string_list(
        data.get("dataPatterns", _MISSING),
        "language.dataPatterns",
        path=path,
    )
    return LanguageSpec(
        id=language_id,
        extensions=extensions,
        test_patterns=test_patterns,
        data_patterns=data_patterns,
    )


def _parse_runtime(value: Any, *, path: Path | None) -> RuntimeSpec:
    data = _mapping(value, "runtime", path=path)
    _check_keys(data, _RUNTIME_KEYS, "runtime", path=path)
    kind = _string(
        _required(data, "kind", "runtime", path=path),
        "runtime.kind",
        path=path,
        pattern=_TOKEN_RE,
    )
    tools: list[ToolProbe] = []
    raw_tools = data.get("tools", _MISSING)
    if raw_tools is not _MISSING and raw_tools is not None:
        if not isinstance(raw_tools, list):
            _fail("runtime.tools 必须是数组", field_name="runtime.tools", path=path)
        for index, item in enumerate(raw_tools):
            field_name = f"runtime.tools[{index}]"
            tool = _mapping(item, field_name, path=path)
            _check_keys(tool, _TOOL_KEYS, field_name, path=path)
            name = _string(
                _required(tool, "name", field_name, path=path),
                f"{field_name}.name",
                path=path,
            )
            probe = _argv(
                _required(tool, "probe", field_name, path=path),
                f"{field_name}.probe",
                path=path,
                allowed_tokens=frozenset({"python"}),
            )
            min_version = None
            if tool.get("minVersion") is not None:
                min_version = _string(
                    tool.get("minVersion"),
                    f"{field_name}.minVersion",
                    path=path,
                    max_len=64,
                )
            tools.append(ToolProbe(name=name, probe=probe, min_version=min_version))
    return RuntimeSpec(
        kind=kind,
        tools=tuple(tools),
        env=_string_map(data.get("env", _MISSING), "runtime.env", path=path),
    )


def _parse_adapter(value: Any, field_name: str, *, path: Path | None) -> AdapterSpec:
    data = _mapping(value, field_name, path=path)
    _check_keys(data, _ADAPTER_KEYS, field_name, path=path)
    command = _argv(
        _required(data, "command", field_name, path=path),
        f"{field_name}.command",
        path=path,
        allowed_tokens=frozenset({"python"}),
    )
    cwd = "."
    if "cwd" in data and data["cwd"] is not None:
        cwd = _relative_path(data["cwd"], f"{field_name}.cwd", path=path)
    return AdapterSpec(
        command=command,
        cwd=cwd,
        env=_string_map(data.get("env", _MISSING), f"{field_name}.env", path=path),
    )


def _parse_targets(value: Any, *, path: Path | None) -> TargetsSpec:
    data = _mapping(value, "execution.targets", path=path)
    _check_keys(data, _TARGETS_KEYS, "execution.targets", path=path)
    mode = _string(
        _required(data, "mode", "execution.targets", path=path),
        "execution.targets.mode",
        path=path,
    )
    if mode not in TARGET_MODES:
        _fail(
            f"execution.targets.mode 非法：{mode}",
            field_name="execution.targets.mode",
            path=path,
        )
    join = ","
    if data.get("join") is not None:
        join = _string(
            data["join"],
            "execution.targets.join",
            path=path,
            max_len=16,
        )
    default = _string_list(
        data.get("default", _MISSING),
        "execution.targets.default",
        path=path,
    )
    return TargetsSpec(
        mode=mode,
        argv=_argv(
            _required(data, "argv", "execution.targets", path=path),
            "execution.targets.argv",
            path=path,
            allowed_tokens=TARGET_TOKENS,
        ),
        join=join,
        default=default,
    )


def _parse_filters(value: Any, *, path: Path | None) -> tuple[FilterSpec, ...]:
    data = _mapping(value, "execution.filters", path=path)
    filters: list[FilterSpec] = []
    for key, item in data.items():
        field_name = f"execution.filters.{key}"
        if not isinstance(key, str) or not _FILTER_RE.match(key):
            _fail(
                f"{field_name} 名称非法",
                field_name=field_name,
                path=path,
            )
        filters.append(
            FilterSpec(
                name=key,
                argv=_argv(
                    item,
                    field_name,
                    path=path,
                    allowed_tokens=VALUE_TOKENS,
                ),
            )
        )
    # Declaration order is meaningful: it is the order the flags are appended
    # to the command line. YAML mappings preserve it in the parser.
    return tuple(filters)


def _parse_env(value: Any, *, path: Path | None) -> EnvSpec:
    data = _mapping(value, "execution.env", path=path)
    _check_keys(data, _ENV_KEYS, "execution.env", path=path)
    return EnvSpec(
        argv=_argv(
            data.get("argv", _MISSING),
            "execution.env.argv",
            path=path,
            allowed_tokens=VALUE_TOKENS,
            required=False,
        )
    )


def _parse_results(value: Any, *, path: Path | None) -> ResultsSpec:
    data = _mapping(value, "execution.results", path=path)
    _check_keys(data, _RESULTS_KEYS, "execution.results", path=path)
    fmt = _string(
        _required(data, "format", "execution.results", path=path),
        "execution.results.format",
        path=path,
    )
    if fmt not in RESULT_FORMATS:
        _fail(
            f"execution.results.format 非法：{fmt}",
            field_name="execution.results.format",
            path=path,
        )
    dir_value = _relative_path(
        _required(data, "dir", "execution.results", path=path),
        "execution.results.dir",
        path=path,
    )
    clean = "run"
    if data.get("clean") is not None:
        clean = _string(data["clean"], "execution.results.clean", path=path)
        if clean not in CLEAN_MODES:
            _fail(
                f"execution.results.clean 非法：{clean}",
                field_name="execution.results.clean",
                path=path,
            )
    artifacts = "copy"
    if data.get("artifacts") is not None:
        artifacts = _string(data["artifacts"], "execution.results.artifacts", path=path)
        if artifacts not in ARTIFACT_MODES:
            _fail(
                f"execution.results.artifacts 非法：{artifacts}",
                field_name="execution.results.artifacts",
                path=path,
            )
    max_runs = DEFAULT_RETENTION_RUNS
    max_bytes = DEFAULT_RETENTION_BYTES
    retention = data.get("retention", _MISSING)
    if retention is not _MISSING and retention is not None:
        retention_map = _mapping(retention, "execution.results.retention", path=path)
        _check_keys(
            retention_map,
            _RETENTION_KEYS,
            "execution.results.retention",
            path=path,
        )
        max_runs = _positive_int(
            retention_map.get("maxRuns", _MISSING),
            "execution.results.retention.maxRuns",
            path=path,
            default=max_runs,
        )
        max_bytes = _positive_int(
            retention_map.get("maxBytes", _MISSING),
            "execution.results.retention.maxBytes",
            path=path,
            default=max_bytes,
        )
    join = DEFAULT_JOIN
    if data.get("join", _MISSING) is not _MISSING:
        raw_join = data.get("join")
        if not isinstance(raw_join, list) or not raw_join:
            _fail(
                "execution.results.join 必须是非空数组",
                field_name="execution.results.join",
                path=path,
            )
        parsed = _string_list(
            raw_join,
            "execution.results.join",
            path=path,
            unique=True,
        )
        allowed = {"key", "resultKeys", "title"}
        for index, item in enumerate(parsed):
            if item not in allowed:
                _fail(
                    f"execution.results.join 含有未知项：{item}",
                    field_name=f"execution.results.join[{index}]",
                    path=path,
                )
        join = parsed
    return ResultsSpec(
        format=fmt,
        dir=dir_value,
        clean=clean,
        artifacts=artifacts,
        max_runs=max_runs,
        max_bytes=max_bytes,
        join=join,
    )


def _parse_execution(value: Any, *, path: Path | None) -> ExecutionSpec:
    if value is None or value is _MISSING:
        return ExecutionSpec()
    data = _mapping(value, "execution", path=path)
    _check_keys(data, _EXECUTION_KEYS, "execution", path=path)
    mode = "none"
    if data.get("mode") is not None:
        mode = _string(data["mode"], "execution.mode", path=path)
        if mode not in EXECUTION_MODES:
            _fail(
                f"execution.mode 非法：{mode}",
                field_name="execution.mode",
                path=path,
            )
    cwd = "."
    if data.get("cwd") is not None:
        cwd = _relative_path(data["cwd"], "execution.cwd", path=path)
    argv = _argv(
        data.get("argv", _MISSING),
        "execution.argv",
        path=path,
        allowed_tokens=BASE_TOKENS,
        required=mode == "command",
    )
    targets = None
    if data.get("targets", _MISSING) is not _MISSING and data.get("targets") is not None:
        if mode == "none":
            _fail(
                "execution.mode 为 none 时不能声明 targets",
                field_name="execution.targets",
                path=path,
            )
        targets = _parse_targets(data["targets"], path=path)
    filters: tuple[FilterSpec, ...] = ()
    if data.get("filters", _MISSING) is not _MISSING and data.get("filters") is not None:
        if mode == "none":
            _fail(
                "execution.mode 为 none 时不能声明 filters",
                field_name="execution.filters",
                path=path,
            )
        filters = _parse_filters(data["filters"], path=path)
    env = EnvSpec()
    if data.get("env", _MISSING) is not _MISSING and data.get("env") is not None:
        if mode == "none":
            _fail(
                "execution.mode 为 none 时不能声明 env",
                field_name="execution.env",
                path=path,
            )
        env = _parse_env(data["env"], path=path)
    results = None
    if data.get("results", _MISSING) is not _MISSING and data.get("results") is not None:
        results = _parse_results(data["results"], path=path)
    return ExecutionSpec(
        mode=mode,
        cwd=cwd,
        argv=argv,
        targets=targets,
        filters=filters,
        env=env,
        results=results,
    )


def _parse_analysis(value: Any, *, path: Path | None) -> AnalysisSpec | None:
    if value is None or value is _MISSING:
        return None
    data = _mapping(value, "analysis", path=path)
    _check_keys(data, _ANALYSIS_KEYS, "analysis", path=path)
    adapter = None
    if data.get("adapter", _MISSING) is not _MISSING and data.get("adapter") is not None:
        adapter = _parse_adapter(data["adapter"], "analysis.adapter", path=path)
    provides = _string_list(
        data.get("provides", _MISSING),
        "analysis.provides",
        path=path,
        unique=True,
    )
    for index, item in enumerate(provides):
        if item not in PROVIDES:
            _fail(
                f"analysis.provides 含有未知项：{item}",
                field_name=f"analysis.provides[{index}]",
                path=path,
            )
    if provides and adapter is None:
        _fail(
            "analysis.provides 非空时必须提供 analysis.adapter",
            field_name="analysis.adapter",
            path=path,
        )
    schema_value = _positive_int(
        data.get("schema", _MISSING),
        "analysis.schema",
        path=path,
        default=1,
    )
    global_inputs = _string_list(
        data.get("globalInputs", _MISSING),
        "analysis.globalInputs",
        path=path,
    )
    extensions = _string_list(
        data.get("extensions", _MISSING),
        "analysis.extensions",
        path=path,
        pattern=_EXTENSION_RE,
        unique=True,
    )
    max_analyze_ms = _positive_int(
        data.get("maxAnalyzeMs", _MISSING),
        "analysis.maxAnalyzeMs",
        path=path,
        default=DEFAULT_MAX_ANALYZE_MS,
    )
    return AnalysisSpec(
        adapter=adapter,
        provides=provides,
        schema=schema_value,
        global_inputs=global_inputs,
        extensions=extensions,
        max_analyze_ms=max_analyze_ms,
    )


def _parse_authoring(value: Any, *, path: Path | None) -> AuthoringSpec:
    if value is None or value is _MISSING:
        return AuthoringSpec()
    data = _mapping(value, "authoring", path=path)
    _check_keys(data, _AUTHORING_KEYS, "authoring", path=path)
    roots: list[AuthoringRoot] = []
    raw_roots = data.get("roots", _MISSING)
    if raw_roots is not _MISSING and raw_roots is not None:
        if not isinstance(raw_roots, list):
            _fail("authoring.roots 必须是数组", field_name="authoring.roots", path=path)
        for index, item in enumerate(raw_roots):
            field_name = f"authoring.roots[{index}]"
            root = _mapping(item, field_name, path=path)
            _check_keys(root, _ROOT_KEYS, field_name, path=path)
            root_kind = _string(
                _required(root, "rootKind", field_name, path=path),
                f"{field_name}.rootKind",
                path=path,
            )
            if root_kind not in ROOT_KINDS:
                _fail(
                    f"{field_name}.rootKind 非法：{root_kind}",
                    field_name=f"{field_name}.rootKind",
                    path=path,
                )
            roots.append(
                AuthoringRoot(
                    root_kind=root_kind,
                    include=_string_list(
                        root.get("include", _MISSING),
                        f"{field_name}.include",
                        path=path,
                    ),
                    exclude=_string_list(
                        root.get("exclude", _MISSING),
                        f"{field_name}.exclude",
                        path=path,
                    ),
                )
            )
    validate = ValidateSpec()
    if data.get("validate", _MISSING) is not _MISSING and data.get("validate") is not None:
        raw_validate = _mapping(data["validate"], "authoring.validate", path=path)
        _check_keys(raw_validate, _VALIDATE_KEYS, "authoring.validate", path=path)
        level = "syntax"
        if raw_validate.get("level") is not None:
            level = _string(
                raw_validate["level"],
                "authoring.validate.level",
                path=path,
            )
        if level not in VALIDATE_LEVELS:
            _fail(
                f"authoring.validate.level 非法：{level}",
                field_name="authoring.validate.level",
                path=path,
            )
        timeout = 10.0
        if raw_validate.get("timeoutSec") is not None:
            timeout = raw_validate["timeoutSec"]
            if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
                _fail(
                    "authoring.validate.timeoutSec 必须是正数",
                    field_name="authoring.validate.timeoutSec",
                    path=path,
                )
        validate = ValidateSpec(level=level, timeout_sec=float(timeout))
    create: list[CreateSpec] = []
    raw_create = data.get("create", _MISSING)
    if raw_create is not _MISSING and raw_create is not None:
        if not isinstance(raw_create, list):
            _fail("authoring.create 必须是数组", field_name="authoring.create", path=path)
        for index, item in enumerate(raw_create):
            field_name = f"authoring.create[{index}]"
            entry = _mapping(item, field_name, path=path)
            _check_keys(entry, _CREATE_KEYS, field_name, path=path)
            create_id = _string(
                _required(entry, "id", field_name, path=path),
                f"{field_name}.id",
                path=path,
                pattern=_ID_RE,
            )
            name = _string(
                entry.get("name", create_id),
                f"{field_name}.name",
                path=path,
                max_len=128,
            )
            template = _relative_path(
                _required(entry, "template", field_name, path=path),
                f"{field_name}.template",
                path=path,
            )
            target = _relative_path(
                _required(entry, "target", field_name, path=path),
                f"{field_name}.target",
                path=path,
            )
            root_kind = "testCase"
            if entry.get("rootKind") is not None:
                root_kind = _string(
                    entry["rootKind"],
                    f"{field_name}.rootKind",
                    path=path,
                )
                if root_kind not in ROOT_KINDS:
                    _fail(
                        f"{field_name}.rootKind 非法：{root_kind}",
                        field_name=f"{field_name}.rootKind",
                        path=path,
                    )
            fields: list[CreateField] = []
            raw_fields = entry.get("fields", _MISSING)
            if raw_fields is not _MISSING and raw_fields is not None:
                if not isinstance(raw_fields, list):
                    _fail(
                        f"{field_name}.fields 必须是数组",
                        field_name=f"{field_name}.fields",
                        path=path,
                    )
                for field_index, raw_field in enumerate(raw_fields):
                    field_path = f"{field_name}.fields[{field_index}]"
                    field_map = _mapping(raw_field, field_path, path=path)
                    _check_keys(field_map, _FIELD_KEYS, field_path, path=path)
                    fields.append(
                        CreateField(
                            name=_string(
                                _required(field_map, "name", field_path, path=path),
                                f"{field_path}.name",
                                path=path,
                            ),
                            type=_string(
                                field_map.get("type", "string"),
                                f"{field_path}.type",
                                path=path,
                            ),
                            required=bool(field_map.get("required", False)),
                            default=field_map.get("default"),
                            label=(
                                _string(
                                    field_map["label"],
                                    f"{field_path}.label",
                                    path=path,
                                )
                                if field_map.get("label") is not None
                                else None
                            ),
                            help=(
                                _string(
                                    field_map["help"],
                                    f"{field_path}.help",
                                    path=path,
                                )
                                if field_map.get("help") is not None
                                else None
                            ),
                        )
                    )
            create.append(
                CreateSpec(
                    id=create_id,
                    name=name,
                    template=template,
                    target=target,
                    root_kind=root_kind,
                    fields=tuple(fields),
                )
            )
    return AuthoringSpec(roots=tuple(roots), validate=validate, create=tuple(create))


def _parse_watch(value: Any, *, path: Path | None) -> WatchSpec:
    if value is None or value is _MISSING:
        return WatchSpec()
    data = _mapping(value, "watch", path=path)
    _check_keys(data, _WATCH_KEYS, "watch", path=path)
    return WatchSpec(
        extensions=_string_list(
            data.get("extensions", _MISSING),
            "watch.extensions",
            path=path,
            pattern=_EXTENSION_RE,
            unique=True,
        ),
        ignore=_string_list(
            data.get("ignore", _MISSING),
            "watch.ignore",
            path=path,
        ),
    )


def _parse_integrity(value: Any, *, path: Path | None) -> IntegritySpec:
    if value is None or value is _MISSING:
        return IntegritySpec()
    data = _mapping(value, "integrity", path=path)
    _check_keys(data, _INTEGRITY_KEYS, "integrity", path=path)
    files = None
    if data.get("files") is not None:
        files = _relative_path(data["files"], "integrity.files", path=path)
    return IntegritySpec(files=files)


# ---------------------------------------------------------------------------
# Manifest
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EngineManifest:
    path: Path
    schema_version: int
    id: str
    name: str
    version: str
    kind: str
    protocol: ProtocolVersion
    language: LanguageSpec
    runtime: RuntimeSpec
    execution: ExecutionSpec
    analysis: AnalysisSpec | None
    authoring: AuthoringSpec
    watch: WatchSpec
    integrity: IntegritySpec

    @property
    def root(self) -> Path:
        """The manifest directory (the engine package root)."""
        return self.path.parent

    # -- capabilities -----------------------------------------------------
    @property
    def capabilities(self) -> frozenset[str]:
        available = self.available
        return frozenset(name for name, enabled in available.items() if enabled)

    @property
    def available(self) -> dict[str, bool]:
        """Derived capabilities (design doc 5.2). Never declared by hand."""
        has_analyzer = self.analysis is not None and self.analysis.adapter is not None
        provides = set(self.analysis.provides) if self.analysis is not None else set()
        return {
            "run": self.execution.mode != "none",
            "results": self.execution.results is not None,
            "cases": has_analyzer and "cases" in provides,
            "data": has_analyzer and "data" in provides,
            "edit": bool(self.authoring.roots),
            "validate": (
                has_analyzer and self.authoring.validate.level != "none"
            ),
            "create": bool(self.authoring.create),
        }

    def has(self, capability: str) -> bool:
        return self.available.get(capability, False)

    def profile(self, *, trusted: bool) -> str:
        """The UI's editing gate: ``readonly`` / ``runner`` / ``authoring`` / ``full``.

        An untrusted engine is read-only regardless of what it declares; ``edit``
        already requires ``authoring.roots``, so this is the single definition
        every payload (``engine.list``, ``project.info``, ``ping``) shares.
        """
        if not trusted:
            return "readonly"
        available = self.available
        if available["run"] and available["edit"]:
            return "full"
        if available["edit"]:
            return "authoring"
        if available["run"]:
            return "runner"
        return "readonly"

    # -- paths ------------------------------------------------------------
    def adapter_cwd(self) -> Path:
        if self.analysis is None or self.analysis.adapter is None:
            raise ManifestError(
                "清单没有声明 analysis.adapter",
                path=self.path,
                field_name="analysis.adapter",
            )
        return (self.root / self.analysis.adapter.cwd).resolve()

    def execution_cwd(self, project_root: Path) -> Path:
        return (project_root / self.execution.cwd).resolve()

    def results_dir(self, project_root: Path) -> Path | None:
        if self.execution.results is None:
            return None
        return (project_root / self.execution.results.dir).resolve()

    def adapter_entry_path(self) -> Path | None:
        """Best-effort adapter entry file, for trust hashing."""
        if self.analysis is None or self.analysis.adapter is None:
            return None
        command = list(self.analysis.adapter.command)
        cwd = self.adapter_cwd()
        bases = [cwd, self.root]
        suffixes = (
            ".py",
            ".js",
            ".mjs",
            ".cjs",
            ".ts",
            ".go",
            ".jar",
            ".sh",
            ".cmd",
            ".bat",
            ".exe",
        )
        for token in command[1:]:
            if token.endswith(suffixes):
                for base in bases:
                    candidate = (base / token).resolve()
                    if candidate.is_file():
                        return candidate
        if "-m" in command:
            index = command.index("-m")
            if index + 1 < len(command):
                relative = command[index + 1].replace(".", "/") + ".py"
                for base in bases:
                    candidate = (base / relative).resolve()
                    if candidate.is_file():
                        return candidate
        first = command[0]
        if not Path(first).is_absolute():
            for base in bases:
                candidate = (base / first).resolve()
                if candidate.is_file():
                    return candidate
        return None

    def adapter_entry_hash(self) -> str | None:
        entry = self.adapter_entry_path()
        if entry is None:
            return None
        return _sha256_file(entry)

    def manifest_hash(self) -> str:
        return _sha256_file(self.path)

    def integrity_hash(self) -> str | None:
        """Aggregate hash of the files listed in ``integrity.files``.

        ``None`` means "not declared or unreadable"; callers that require an
        integrity file treat unreadable as a mismatch.
        """
        if not self.integrity.files:
            return None
        sums = self.root / self.integrity.files
        if not sums.is_file():
            return None
        try:
            text = sums.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        digest = hashlib.sha256()
        entries = 0
        missing = 0
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split(None, 1)
            if len(parts) != 2:
                continue
            expected = parts[0].lower()
            relative = parts[1].strip().lstrip("*").strip()
            if not relative:
                continue
            entries += 1
            target = self.root / relative
            try:
                actual = hashlib.sha256(target.read_bytes()).hexdigest()
            except OSError:
                actual = "missing"
                missing += 1
            digest.update(f"{expected}  {relative}  {actual}\n".encode())
        digest.update(f"entries={entries} missing={missing}".encode())
        return digest.hexdigest()[:16]

    # -- lifecycle --------------------------------------------------------
    def require_protocol(self) -> ProtocolVersion:
        """Validate the declared major against the host (raises ``E_ENGINE_PROTOCOL``)."""
        if self.protocol.major != 2:
            from ..protocol.version import protocol_error

            raise protocol_error(
                "引擎清单协议主版本不受支持（需要 2.x）",
                detail=f"{self.path} 声明 {self.protocol}",
            )
        return self.protocol

    def describe(self) -> dict[str, Any]:
        return {
            "schemaVersion": self.schema_version,
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "kind": self.kind,
            "protocol": str(self.protocol),
            "root": str(self.root),
            "language": {
                "id": self.language.id,
                "extensions": list(self.language.extensions),
                "testPatterns": list(self.language.test_patterns),
                "dataPatterns": list(self.language.data_patterns),
            },
            "runtime": {
                "kind": self.runtime.kind,
                "tools": [
                    {
                        "name": tool.name,
                        "probe": list(tool.probe),
                        **({"minVersion": tool.min_version} if tool.min_version else {}),
                    }
                    for tool in self.runtime.tools
                ],
                "env": dict(self.runtime.env),
            },
            "execution": _describe_execution(self.execution),
            "analysis": _describe_analysis(self.analysis),
            "authoring": {
                "roots": [
                    {
                        "rootKind": root.root_kind,
                        "include": list(root.include),
                        "exclude": list(root.exclude),
                    }
                    for root in self.authoring.roots
                ],
                "validate": {
                    "level": self.authoring.validate.level,
                    "timeoutSec": self.authoring.validate.timeout_sec,
                },
                "create": [_describe_create(create) for create in self.authoring.create],
            },
            "watch": {
                "extensions": list(self.watch.extensions),
                "ignore": list(self.watch.ignore),
            },
            "integrity": {"files": self.integrity.files},
            "available": self.available,
            "capabilities": sorted(self.capabilities),
        }


def _describe_execution(execution: ExecutionSpec) -> dict[str, Any]:
    return {
        "mode": execution.mode,
        "cwd": execution.cwd,
        "argv": list(execution.argv),
        "targets": (
            {
                "mode": execution.targets.mode,
                "argv": list(execution.targets.argv),
                "join": execution.targets.join,
                "default": list(execution.targets.default),
            }
            if execution.targets is not None
            else None
        ),
        "filters": {item.name: list(item.argv) for item in execution.filters},
        "env": {"argv": list(execution.env.argv)},
        "results": (
            {
                "format": execution.results.format,
                "dir": execution.results.dir,
                "clean": execution.results.clean,
                "artifacts": execution.results.artifacts,
                "retention": {
                    "maxRuns": execution.results.max_runs,
                    "maxBytes": execution.results.max_bytes,
                },
                "join": list(execution.results.join),
            }
            if execution.results is not None
            else None
        ),
    }


def _describe_create(create: CreateSpec) -> dict[str, Any]:
    """The new-case form is rendered from the manifest, so fields must reach the UI."""
    return {
        "id": create.id,
        "name": create.name,
        "template": create.template,
        "target": create.target,
        "rootKind": create.root_kind,
        "fields": [
            {
                "name": item.name,
                "type": item.type,
                "required": item.required,
                **({"default": item.default} if item.default is not None else {}),
                **({"label": item.label} if item.label else {}),
                **({"help": item.help} if item.help else {}),
            }
            for item in create.fields
        ],
    }


def _describe_analysis(analysis: AnalysisSpec | None) -> dict[str, Any] | None:
    if analysis is None:
        return None
    return {
        "adapter": (
            {
                "command": list(analysis.adapter.command),
                "cwd": analysis.adapter.cwd,
                "env": dict(analysis.adapter.env),
            }
            if analysis.adapter is not None
            else None
        ),
        "provides": list(analysis.provides),
        "schema": analysis.schema,
        "globalInputs": list(analysis.global_inputs),
        "extensions": list(analysis.extensions),
        "maxAnalyzeMs": analysis.max_analyze_ms,
    }


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def parse_manifest(data: Any, *, path: Path | None = None) -> EngineManifest:
    """Validate an already-parsed manifest mapping."""
    if not isinstance(data, Mapping):
        _fail("引擎清单必须是对象", path=path)
    _check_keys(data, _TOP_KEYS, "", path=path)
    schema_version = _required(data, "schemaVersion", "", path=path)
    if schema_version != SCHEMA_VERSION:
        _fail(
            f"引擎清单 schemaVersion 必须为 {SCHEMA_VERSION}",
            field_name="schemaVersion",
            path=path,
        )
    engine_id = _string(
        _required(data, "id", "", path=path),
        "id",
        path=path,
        pattern=_ID_RE,
    )
    name = _string(data.get("name", _MISSING), "name", path=path, default=engine_id)
    version = _string(data.get("version", _MISSING), "version", path=path, default="0.0.0")
    kind = _string(
        _required(data, "kind", "", path=path),
        "kind",
        path=path,
    )
    if kind not in KINDS:
        _fail(f"kind 非法：{kind}", field_name="kind", path=path)
    raw_protocol = _required(data, "protocol", "", path=path)
    try:
        protocol = ProtocolVersion.parse(raw_protocol, field="protocol")
    except RpcError as error:
        raise ManifestError(
            "protocol 必须是 major.minor 字符串",
            field_name="protocol",
            path=path,
        ) from error
    if protocol.major != 2:
        _fail(
            "protocol 主版本必须为 2",
            field_name="protocol",
            path=path,
        )
    language = _parse_language(
        _required(data, "language", "", path=path), path=path
    )
    runtime = _parse_runtime(_required(data, "runtime", "", path=path), path=path)
    execution = _parse_execution(data.get("execution", _MISSING), path=path)
    analysis = _parse_analysis(data.get("analysis", _MISSING), path=path)
    authoring = _parse_authoring(data.get("authoring", _MISSING), path=path)
    watch = _parse_watch(data.get("watch", _MISSING), path=path)
    integrity = _parse_integrity(data.get("integrity", _MISSING), path=path)
    return EngineManifest(
        path=path or Path(MANIFEST_FILE),
        schema_version=SCHEMA_VERSION,
        id=engine_id,
        name=name,
        version=version,
        kind=kind,
        protocol=protocol,
        language=language,
        runtime=runtime,
        execution=execution,
        analysis=analysis,
        authoring=authoring,
        watch=watch,
        integrity=integrity,
    )


def load_manifest_text(text: str, *, path: Path | None = None) -> EngineManifest:
    try:
        data = yaml_min.loads(text)
    except yaml_min.YamlError as error:
        raise ManifestError(
            f"引擎清单不是合法 YAML：{error}",
            path=path,
        ) from error
    return parse_manifest(data, path=path)


def load_manifest(path: str | Path) -> EngineManifest:
    target = Path(path)
    if target.is_dir():
        target = target / MANIFEST_FILE
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ManifestError(
            f"无法读取引擎清单：{error}",
            path=target,
        ) from error
    return load_manifest_text(text, path=target)
