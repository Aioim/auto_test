"""Host-owned built-in pytest capabilities for V5 projects.

Released next to the other adapter scripts and loaded by ``pytest_runner.py``
and the semantic collector through ``AUTOTEST_V5_BUILTIN_PLUGIN``. It provides
the ``yaml_data`` marker so a project created by V5 (or opened without a
framework conftest) can run data-driven tests with the same semantics the
semantic providers index:

* ``@pytest.mark.yaml_data(file="x.yaml", group="g")`` parametrizes a test
  from a group inside the project data root;
* ``${VAR}`` / ``${VAR:-default}`` placeholders are resolved at collection
  time; ``ENC[...]`` is delegated to the project's ``security.decrypt_value``
  when present;
* row-level ``_skip`` / ``_xfail`` / ``_xfail_strict`` / ``_severity`` become
  marks and ``desc`` becomes the case title.

The module intentionally depends only on pytest plus the bundled
``semantic/yaml_min.py`` subset parser (PyYAML is used when installed, matching
``semantic.data``). It never imports project modules except the optional
``security`` decrypt helper.
"""

from __future__ import annotations

import importlib.util
import os
import re
import sys
from pathlib import Path
from typing import Any

import pytest

#: YAML fields starting with ``_`` are row metadata, never test parameters.
_METADATA_PREFIX = "_"
_ALLOWED_SEVERITIES = frozenset({"blocker", "critical", "normal", "minor", "trivial"})
_DEFAULT_DATA_CANDIDATES = (
    "test_data/test_cases",
    "test_data",
    "data",
    "testdata",
    "fixtures",
)
_MAX_YAML_BYTES = 10 * 1024 * 1024

_PLACEHOLDER_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
_ENC_RE = re.compile(r"^ENC\[.*\]$", re.S)
_ID_SAFE_RE = re.compile(r"[^a-zA-Z0-9_]")
_ID_COLLAPSE_RE = re.compile(r"_+")

#: Parameters pytest owns and refuses to parametrize.
_RESERVED_PARAM_NAMES = frozenset(
    {
        "request",
        "cache",
        "capsys",
        "capfd",
        "capteesys",
        "caplog",
        "monkeypatch",
        "recwarn",
        "tmp_path",
        "tmp_path_factory",
        "pytestconfig",
        "record_property",
        "record_xml_attribute",
        "record_testsuite_property",
    }
)

_BUILTIN_MARKERS = (
    ("yaml_data", "YAML 数据驱动：@pytest.mark.yaml_data(file='x.yaml', group='g')"),
    ("smoke", "冒烟测试"),
    ("regression", "回归测试"),
    ("api", "API 测试"),
    ("ui", "UI 测试"),
    ("e2e", "端到端测试"),
    ("slow", "慢速测试"),
    ("allure_label", "标签兼容标记：allure_label(value, label_type='severity')"),
)


class _YamlDataError(ValueError):
    """A yaml_data binding or its YAML file is invalid."""


def _load_yaml_min():
    path = Path(__file__).resolve().parent / "semantic" / "yaml_min.py"
    spec = importlib.util.spec_from_file_location("_autotest_v5_yaml_min", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"unable to load bundled yaml_min: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("_autotest_v5_yaml_min", module)
    spec.loader.exec_module(module)
    return module


try:  # PyYAML matches semantic.data when the project has it installed.
    import yaml as _pyyaml
except Exception:  # noqa: BLE001 - a broken PyYAML falls back to the subset.
    _pyyaml = None

if _pyyaml is not None:
    _YAML_LOADER = getattr(_pyyaml, "CSafeLoader", _pyyaml.SafeLoader)
    _YAML_BACKEND = "pyyaml"

    def _parse_yaml(text: str) -> Any:
        return _pyyaml.load(text, Loader=_YAML_LOADER)

else:
    _yaml_min = _load_yaml_min()
    _YAML_BACKEND = "subset"

    def _parse_yaml(text: str) -> Any:
        return _yaml_min.loads(text)


#: nodeid (``file::test[case_id]``) -> YAML row ``desc``.
_CASE_TITLES: dict[str, str] = {}
#: (resolved path, mtime_ns, size) -> parsed groups.
_YAML_CACHE: dict[tuple[str, int, int], dict[str, list[dict[str, Any]]]] = {}


def pytest_configure(config):
    for name, description in _BUILTIN_MARKERS:
        config.addinivalue_line("markers", f"{name}: {description}")
    _CASE_TITLES.clear()


def _diagnostic_mode() -> bool:
    return os.environ.get("AUTOTEST_V5_YAML_DIAGNOSTIC") == "1"


def _data_root(config) -> Path:
    raw = os.environ.get("AUTOTEST_V5_DATA_ROOT", "").strip()
    if raw:
        path = Path(raw)
        if not path.is_absolute():
            path = Path(str(getattr(config, "rootpath", os.getcwd()))) / path
        return path
    cwd = Path(os.getcwd())
    root = Path(str(getattr(config, "rootpath", cwd)))
    for base in (cwd, root):
        for candidate in _DEFAULT_DATA_CANDIDATES:
            path = base / candidate
            if path.is_dir():
                return path
    return cwd / "test_data/test_cases"


def _resolve_yaml_path(data_root: Path, file_name: Any) -> Path:
    if not isinstance(file_name, str) or not file_name.strip():
        raise _YamlDataError("yaml_data 缺少 file 参数（正确用法：file='xxx.yaml', group='yyy'）")
    base = data_root.resolve()
    target = (base / file_name).resolve()
    try:
        inside = target.is_relative_to(base)
    except AttributeError:  # pragma: no cover - Python < 3.9
        inside = str(target).startswith(str(base) + os.sep)
    if not inside:
        raise _YamlDataError(
            f"非法的文件路径（路径遍历尝试）：'{file_name}'；数据文件必须位于 {base} 内"
        )
    if not target.is_file():
        raise _YamlDataError(f"YAML 数据文件不存在：{target}（请检查 marker 的 file=...）")
    return target


def _normalize_groups(raw: Any, path: Path) -> dict[str, list[dict[str, Any]]]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise _YamlDataError(
            f"YAML 根必须是字典，当前类型：{type(raw).__name__}（文件：{path}）"
        )
    normalized: dict[str, list[dict[str, Any]]] = {}
    for name, value in raw.items():
        if isinstance(value, dict):
            if not value:
                raise _YamlDataError(f"组 '{name}' 不能为空字典（文件：{path}）")
            normalized[str(name)] = [value]
        elif isinstance(value, list):
            if not value:
                raise _YamlDataError(f"组 '{name}' 不能为空列表（文件：{path}）")
            rows: list[dict[str, Any]] = []
            for index, item in enumerate(value):
                if not isinstance(item, dict) or not item:
                    raise _YamlDataError(
                        f"组 '{name}' 的第 {index + 1} 行必须是非空字典（文件：{path}）"
                    )
                rows.append(item)
            normalized[str(name)] = rows
        else:
            raise _YamlDataError(
                f"组 '{name}' 的值必须是字典或字典列表，当前类型：{type(value).__name__}（文件：{path}）"
            )
    return normalized


def _load_yaml_file(path: Path) -> dict[str, list[dict[str, Any]]]:
    try:
        info = path.stat()
    except OSError as exc:
        raise _YamlDataError(f"无法读取 YAML 数据文件 {path}：{exc}") from exc
    if info.st_size > _MAX_YAML_BYTES:
        raise _YamlDataError(f"YAML 数据文件过大（>{_MAX_YAML_BYTES} 字节）：{path}")
    key = (str(path), info.st_mtime_ns, info.st_size)
    cached = _YAML_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise _YamlDataError(f"YAML 数据文件读取失败（需 UTF-8）：{path}：{exc}") from exc
    try:
        parsed = _parse_yaml(text)
    except Exception as exc:  # noqa: BLE001 - normalize parser errors.
        raise _YamlDataError(f"YAML 语法错误（{path}）：{exc}") from exc
    normalized = _normalize_groups(parsed, path)
    # Keep the cache bounded; runs touch a handful of files.
    if len(_YAML_CACHE) >= 128:
        _YAML_CACHE.clear()
    _YAML_CACHE[key] = normalized
    return normalized


def _resolve_string(value: str) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        default = match.group(2)
        resolved = os.environ.get(name)
        if resolved is not None:
            return resolved
        if default is not None:
            return default
        raise _YamlDataError(
            f"YAML 数据占位符 ${{{name}}} 无法解析：环境变量中不存在该键，"
            f"且未提供默认值 ${{{name}:-...}}"
        )

    text = _PLACEHOLDER_RE.sub(replace, value)
    if _ENC_RE.match(text.strip()):
        try:
            from security import decrypt_value  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001
            raise _YamlDataError(
                "YAML 数据中的 ENC[...] 需要项目提供 security.decrypt_value 才能解密；"
                "可改用 ${VAR} 环境变量占位符"
            ) from exc
        try:
            return str(decrypt_value(text.strip()))
        except Exception as exc:  # noqa: BLE001
            raise _YamlDataError(f"YAML 数据中的 ENC[...] 解密失败：{exc}") from exc
    return text


def _resolve_value(value: Any) -> Any:
    if isinstance(value, str):
        return _resolve_string(value)
    if isinstance(value, list):
        return [_resolve_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _resolve_value(item) for key, item in value.items()}
    return value


def _resolve_case(case: dict[str, Any]) -> dict[str, Any]:
    return {key: _resolve_value(value) for key, value in case.items()}


def _case_marks(case: dict[str, Any]) -> list[Any]:
    marks: list[Any] = []
    skip = case.get("_skip")
    if skip:
        reason = skip if isinstance(skip, str) else "YAML _skip"
        marks.append(pytest.mark.skip(reason=reason))
    xfail = case.get("_xfail")
    if xfail:
        reason = xfail if isinstance(xfail, str) else "YAML _xfail"
        strict = bool(case.get("_xfail_strict", True))
        marks.append(pytest.mark.xfail(reason=reason, strict=strict))
    severity = case.get("_severity")
    if severity:
        normalized = str(severity).lower()
        if normalized not in _ALLOWED_SEVERITIES:
            raise _YamlDataError(
                f"用例的 _severity 非法：{severity}；可选 {sorted(_ALLOWED_SEVERITIES)}"
            )
        marks.append(pytest.mark.allure_label(normalized, label_type="severity"))
    return marks


def _case_id(case: dict[str, Any], group_name: str, index: int) -> str:
    raw = (
        str(case.get("id", ""))
        or str(case.get("name", ""))
        or str(case.get("desc", ""))
        or f"{group_name}_{index}"
    )
    case_id = _ID_SAFE_RE.sub("_", raw)
    case_id = _ID_COLLAPSE_RE.sub("_", case_id).strip("_")
    if not case_id or not case_id[0].isalpha():
        case_id = f"{group_name}_{index}"
    return case_id


def _param_names(metafunc, first_case: dict[str, Any]) -> list[str]:
    yaml_fields = {
        key for key in first_case.keys() if isinstance(key, str) and not key.startswith(_METADATA_PREFIX)
    }
    if not yaml_fields:
        raise _YamlDataError("YAML 用例缺少可用字段（不能只有 _ 开头的元数据）")
    param_names = [
        name
        for name in metafunc.fixturenames
        if name in yaml_fields and name not in _RESERVED_PARAM_NAMES
    ]
    if not param_names:
        raise _YamlDataError(
            "测试函数参数与 YAML 字段无匹配\n"
            f"  YAML 字段：{sorted(yaml_fields)}\n"
            f"  测试参数：{sorted(set(metafunc.fixturenames))}\n"
            "  要求：测试函数参数名必须与 YAML 字段名完全一致"
        )
    return param_names


def _mark_unavailable(metafunc, reason: str) -> None:
    """Diagnostic mode: keep collection alive with one skipped placeholder.

    Semantic analysis still needs the file to collect so it can report
    ``BINDING_GROUP`` / YAML diagnostics instead of a generic collection error.
    Runtime mode never uses this path; there the binding fails loudly.
    """
    metafunc.definition.add_marker(pytest.mark.skip(reason=reason))
    fixturenames = list(metafunc.fixturenames)
    if not fixturenames:
        return
    known = set((getattr(metafunc, "_arg2fixturedefs", None) or {}).keys())
    uncovered = [
        name
        for name in fixturenames
        if name not in known and name not in _RESERVED_PARAM_NAMES
    ]
    if uncovered:
        metafunc.parametrize(
            ",".join(uncovered),
            [tuple(None for _ in uncovered)],
        )


def _fail(metafunc, message: str) -> None:
    if _diagnostic_mode():
        _mark_unavailable(metafunc, message)
        return
    raise pytest.UsageError(
        f"[YAML数据错误] in {metafunc.definition.nodeid}\n{message}"
    )


def pytest_generate_tests(metafunc):
    marker = metafunc.definition.get_closest_marker("yaml_data")
    if marker is None:
        return
    if "params" in marker.kwargs:
        _fail(
            metafunc,
            "@pytest.mark.yaml_data 不支持 'params' 参数；测试函数参数名必须与 YAML 字段名完全一致",
        )
        return
    try:
        file_name = marker.kwargs["file"]
        group_name = str(marker.kwargs["group"])
    except KeyError as exc:
        _fail(
            metafunc,
            f"@pytest.mark.yaml_data 缺少必需参数 {exc}\n"
            "  正确用法：@pytest.mark.yaml_data(file='xxx.yaml', group='yyy')",
        )
        return
    try:
        data_root = _data_root(metafunc.config)
        yaml_path = _resolve_yaml_path(data_root, file_name)
        groups = _load_yaml_file(yaml_path)
    except _YamlDataError as exc:
        _fail(metafunc, str(exc))
        return
    if group_name not in groups:
        _fail(
            metafunc,
            f"YAML 中不存在用例组 '{group_name}'，可用组：{list(groups.keys())}"
            "（请检查 marker 的 group=...）",
        )
        return
    cases = groups[group_name]
    if not cases:
        _fail(metafunc, f"用例组 '{group_name}' 为空（不允许空组）")
        return
    try:
        cases = [_resolve_case(case) for case in cases]
        param_names = _param_names(metafunc, cases[0])
    except _YamlDataError as exc:
        _fail(metafunc, str(exc))
        return

    param_values: list[Any] = []
    param_ids: list[str] = []
    used_ids: set[str] = set()
    for index, case in enumerate(cases):
        missing = [field for field in param_names if field not in case]
        if missing:
            label = case.get("desc") or case.get("id") or f"{group_name}_{index}"
            _fail(
                metafunc,
                f"用例 {index}（{label}）缺少字段 {missing}；同一组内所有用例必须字段一致",
            )
            return
        try:
            marks = _case_marks(case)
        except _YamlDataError as exc:
            _fail(metafunc, str(exc))
            return
        case_id = _case_id(case, group_name, index)
        if case_id in used_ids:
            suffix = 2
            while f"{case_id}_{suffix}" in used_ids:
                suffix += 1
            case_id = f"{case_id}_{suffix}"
        used_ids.add(case_id)
        if len(case_id) > 100:
            case_id = case_id[:97] + "..."
        values = tuple(case[name] for name in param_names)
        # pytest treats a tuple as ONE value for a single argname; pass the
        # scalar directly so one-field groups arrive as a plain value. For
        # multi-argument parametrize, pytest.param needs the values unpacked.
        value: Any = values[0] if len(param_names) == 1 else values
        desc = str(case.get("desc") or "").strip()
        if desc:
            _CASE_TITLES[f"{metafunc.definition.nodeid}[{case_id}]"] = desc
        if marks:
            if len(param_names) == 1:
                param = pytest.param(value, marks=marks)
            else:
                param = pytest.param(*values, marks=marks)
        else:
            param = value
        param_values.append(param)
        param_ids.append(case_id)

    metafunc.parametrize(",".join(param_names), param_values, ids=param_ids, scope="function")


def pytest_collection_modifyitems(items):
    for item in items:
        title = _CASE_TITLES.get(getattr(item, "nodeid", ""))
        if title:
            try:
                setattr(item, "_autotest_title", title)
            except Exception:  # pragma: no cover - defensive against item types
                pass
