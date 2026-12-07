#!/usr/bin/env python3
"""扫描测试数据 YAML，导出「测试数据」页需要的 group 结构。

为什么需要它
------------
页面上的一个数据组 = 一个 YAML 顶层 key（pytest 参数化的最小单位）。要展示
字段契约、参数行、校验结果，以及「哪个测试函数引用了这组数据」，必须真的读
YAML 和测试源码；之前这份索引是手写在 `test-data-index.ts` 里的快照，改一次
YAML 就要同步改一次 TS，漏改不会报错，只会让页面说谎。

用法
----
    cd engine
    .venv\\Scripts\\python scripts/export_test_data.py --out ../.tmp/groups.json

产物
----
默认输出 JSON（`{"groups": [...], "files": {...}, "warnings": [...]}`），供
`export_snapshot.py` 组装整包快照。`issues` 不在本脚本计算：字段一致性、
参数覆盖、明文凭据这些规则在 `desktop/src/features/catalog/lib/data-issues.ts`，
派生逻辑只留一份。
"""

from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path
from typing import Any

import yaml

ENGINE_ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT = ENGINE_ROOT / "test_data/test_cases"
META_FILE = ENGINE_ROOT / "test_data/group-meta.yaml"
CASE_ROOT = ENGINE_ROOT / "tests"

#: 编辑器留下的副本 / 临时文件。不跳过会让同一个 group 出现两次，绑定关系随之歧义。
SKIP_MARKERS = ("副本", " - Copy", "~$", ".bak")
#: 隐藏文件（`.DS_Store` 之类）与 Office 临时锁文件。
SKIP_PREFIXES = (".", "~$")

#: 测试函数里不来自 YAML 的固定参数。
IMPLICIT_PARAMS = frozenset({"self", "cls", "request"})

VALID_SOURCES = ("beta", "alpha", "prod")


class TestDataError(RuntimeError):
    """扫描失败；由调用方决定降级为 warning 还是整体失败。"""

    def __init__(self, code: str, message: str, detail: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.detail = detail


def _read_text(path: Path) -> str:
    """读文本并去掉 BOM：`yaml.safe_load` 遇到 `\\ufeff` 会直接抛 ScannerError。"""
    return path.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")


def is_copy(path: Path) -> bool:
    """是否为副本 / 临时文件。"""
    name = path.name
    if name.startswith(SKIP_PREFIXES):
        return True
    return any(marker in name for marker in SKIP_MARKERS)


def load_meta(path: Path = META_FILE) -> dict[str, dict[str, Any]]:
    """人工元信息（desc / sources）；文件不存在时返回空表，不算错误。"""
    if not path.is_file():
        return {}
    raw = yaml.safe_load(_read_text(path)) or {}
    if not isinstance(raw, dict):
        return {}
    meta: dict[str, dict[str, Any]] = {}
    for key, value in raw.items():
        if isinstance(value, dict):
            meta[str(key)] = value
    return meta


def _yaml_data_marker(
    node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
) -> tuple[dict[str, str], int] | None:
    """从装饰器里取 `@pytest.mark.yaml_data(file=..., group=...)`。"""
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
    """函数参数名（按声明顺序，去掉 self / cls / request）。"""
    args = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
    return [arg.arg for arg in args if arg.arg not in IMPLICIT_PARAMS]


def scan_bindings(case_root: Path = CASE_ROOT) -> dict[str, list[dict[str, Any]]]:
    """扫描测试源码里的 yaml_data 绑定，按 `file#group` 归组。

    marker 可以打在类上（一个类里多个测试函数共用一组数据）或函数上。
    `params` / `fixtures` 的划分由调用方用 group 字段做：这里只给完整签名。
    """
    index: dict[str, list[dict[str, Any]]] = {}
    for path in sorted(case_root.rglob("test_*.py")):
        try:
            tree = ast.parse(_read_text(path))
        except SyntaxError:
            # 语法错误的测试文件不阻断数据扫描；用例索引那边会单独报出来。
            continue
        test_file = path.relative_to(ENGINE_ROOT).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            marker = _yaml_data_marker(node)
            if marker is None:
                continue
            payload, marker_line = marker
            if isinstance(node, ast.ClassDef):
                targets = [
                    child
                    for child in node.body
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                ]
                class_name = node.name
            else:
                targets = [node]
                class_name = ""
            for target in targets:
                if not target.name.startswith("test_"):
                    continue
                index.setdefault(f"{payload['file']}#{payload['group']}", []).append(
                    {
                        "testFile": test_file,
                        "className": class_name,
                        "testName": target.name,
                        "markerLine": marker_line,
                        "signature": _signature_of(target),
                    }
                )
    return index


def _rows_of(group: str, value: Any) -> tuple[str, list[dict[str, Any]]]:
    """YAML 顶层值 → (form, rows)。

    `list` 是标准形态；单条 `mapping` 会被加载器归一成 1 行参数，这里保持一致。
    """
    if isinstance(value, dict):
        return "mapping", [value]
    if isinstance(value, list):
        rows = [row for row in value if isinstance(row, dict)]
        return "list", rows
    raise TestDataError(
        "E_PARSE",
        f"数据组 {group} 既不是 list 也不是 mapping",
        f"实际类型：{type(value).__name__}",
    )


def _to_bindings(
    seeds: list[dict[str, Any]],
    fields: list[str],
) -> list[dict[str, Any]]:
    """签名 → params / fixtures：YAML 提供的是字段，其余是 fixture。"""
    declared = set(fields)
    bindings: list[dict[str, Any]] = []
    for seed in seeds:
        signature = seed["signature"]
        bindings.append(
            {
                "testFile": seed["testFile"],
                "className": seed["className"],
                "testName": seed["testName"],
                "markerLine": seed["markerLine"],
                "params": [name for name in signature if name in declared],
                "fixtures": [name for name in signature if name not in declared],
            }
        )
    return bindings


def scan_groups(
    data_root: Path = DATA_ROOT,
    *,
    bindings: dict[str, list[dict[str, Any]]] | None = None,
    meta: dict[str, dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, str], list[dict[str, str]]]:
    """扫描目录，返回 (groups, files, warnings)。

    单个文件解析失败只记 warning 并跳过该文件：一个坏 YAML 不该让整页数据打不开。
    """
    bindings = scan_bindings() if bindings is None else bindings
    meta = load_meta() if meta is None else meta

    groups: list[dict[str, Any]] = []
    files: dict[str, str] = {}
    warnings: list[dict[str, str]] = []

    for path in sorted(data_root.rglob("*.yaml")):
        if is_copy(path):
            warnings.append(
                {
                    "code": "skipped-copy",
                    "level": "warn",
                    "message": f"跳过副本文件 {path.relative_to(data_root).as_posix()}",
                }
            )
            continue
        relative = path.relative_to(data_root).as_posix()
        try:
            text = _read_text(path)
            parsed = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            warnings.append(
                {
                    "code": "yaml-syntax",
                    "level": "error",
                    "message": f"{relative} 解析失败：{_yaml_error(exc)}",
                }
            )
            continue
        except OSError as exc:
            warnings.append(
                {
                    "code": "yaml-syntax",
                    "level": "error",
                    "message": f"{relative} 读取失败：{exc}",
                }
            )
            continue

        if parsed is None:
            warnings.append(
                {
                    "code": "empty-group",
                    "level": "warn",
                    "message": f"{relative} 是空文件",
                }
            )
            continue
        if not isinstance(parsed, dict):
            warnings.append(
                {
                    "code": "yaml-syntax",
                    "level": "error",
                    "message": f"{relative} 顶层不是 mapping，无法按 group 解析",
                }
            )
            continue

        files[relative] = text
        for position, (name, value) in enumerate(parsed.items(), start=1):
            group_id = f"{relative}#{name}"
            try:
                form, rows = _rows_of(str(name), value)
            except TestDataError as exc:
                warnings.append(
                    {"code": exc.code, "level": "error", "message": f"{group_id}：{exc}"}
                )
                continue
            fields = list(rows[0].keys()) if rows else []
            seed_meta = meta.get(group_id, {})
            sources = [
                source
                for source in seed_meta.get("sources") or []
                if source in VALID_SOURCES
            ]
            if not sources:
                warnings.append(
                    {
                        "code": "missing-identity",
                        "level": "warn",
                        "message": f"{group_id} 未在 group-meta.yaml 声明来源，只出现在「全部来源」",
                    }
                )
            groups.append(
                {
                    "file": relative,
                    "group": str(name),
                    "position": position,
                    "form": form,
                    "desc": str(seed_meta.get("desc") or (rows[0].get("desc") if rows else "") or ""),
                    "rows": rows,
                    "fields": fields,
                    "bindings": _to_bindings(bindings.get(group_id, []), fields),
                    "sources": sources,
                }
            )

    orphan = sorted(set(bindings) - {f"{group['file']}#{group['group']}" for group in groups})
    for group_id in orphan:
        warnings.append(
            {
                "code": "unknown-group",
                "level": "error",
                "message": f"{group_id} 被测试引用，但 YAML 里找不到这个 group",
            }
        )
    return groups, files, warnings


def _yaml_error(exc: yaml.YAMLError) -> str:
    """把 PyYAML 的异常压成一行可读文本（含行号）。"""
    mark = getattr(exc, "problem_mark", None)
    problem = getattr(exc, "problem", None) or str(exc).splitlines()[0]
    if mark is None:
        return problem
    return f"第 {mark.line + 1} 行第 {mark.column + 1} 列：{problem}"


def classify(exc: BaseException) -> tuple[str, str]:
    """异常 → (错误码, 阶段)，供整包导出透传给前端。"""
    if isinstance(exc, TestDataError):
        return exc.code, "parse"
    if isinstance(exc, yaml.YAMLError):
        return "E_PARSE", "parse"
    if isinstance(exc, OSError):
        return "E_IO", "collect"
    return "E_IO", "collect"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="扫描测试数据 YAML 导出 group 结构")
    parser.add_argument("--data-root", type=Path, default=DATA_ROOT)
    parser.add_argument("--out", type=Path, default=None, help="输出 JSON；缺省打印到 stdout")
    args = parser.parse_args(argv)

    groups, files, warnings = scan_groups(args.data_root)
    payload = {"groups": groups, "files": files, "warnings": warnings}
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.out is None:
        print(text)
    else:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        rows = sum(len(group["rows"]) for group in groups)
        print(f"files={len(files)} groups={len(groups)} rows={rows} warnings={len(warnings)}")
        print(f"写入 {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
