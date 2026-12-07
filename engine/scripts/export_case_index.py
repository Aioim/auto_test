#!/usr/bin/env python3
"""导出前端用例索引：pytest 收集元数据 → desktop/src/features/cases/data/case-index.ts

为什么需要它
------------
用例管理页要展示的是「仓库里真实存在的 pytest 用例」，字段包括 allure 标签、
静态跳过条件、``yaml_data`` 数据绑定、定义行号与最近一次运行结果。这些只能从
pytest 的收集期拿到，手写不可维护。

用法
----
    cd engine
    .venv\\Scripts\\python scripts/export_case_index.py --run

参数
----
``--run``    额外执行一次套件（写临时 junit），把结果合并成 ``lastRun``。
``--junit``  改用已有的 junit 报告，不重新执行。
``--run-paths``  执行范围，默认 ``tests/unit tests/api``（e2e 依赖公网，不进快照）。
``--paths``  收集范围，默认 ``tests``。

产物
----
``desktop/src/features/cases/data/case-index.ts``（生成文件，勿手改）。
``desktop/src/features/cases/data/case-sources.ts``（生成文件，勿手改）：详情「源码」
要渲染完整 ``.py``，因此把被索引引用的测试文件原文与每个用例的行号范围一起导出。

源码快照与索引在同一次收集里生成，行号始终来自同一份 ``pytest`` 结果；不要绕过
``--run`` / ``--junit`` 单独刷新源码，否则列表行号会和源码高亮范围脱节。
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import inspect
import io
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ENGINE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ENGINE_ROOT.parent
DEFAULT_OUT = REPO_ROOT / "desktop/src/features/cases/data/case-index.ts"
DEFAULT_SOURCES_OUT = REPO_ROOT / "desktop/src/features/cases/data/case-sources.ts"
DEFAULT_PATHS = ("tests",)

#: 不进「标记」列的 marker：allure 标签单独提取；其余是 pytest 机制而不是用例分类。
EXCLUDED_MARKERS = frozenset(
    {
        "allure_label",
        "parametrize",
        "usefixtures",
        "skipif",
        "skip",
        "xfail",
        "filterwarnings",
        "timeout",
        "yaml_data",
    }
)

#: 生成物里附带的重新生成命令（文档与页面都可能展示）。
REGEN_COMMAND = (
    "cd engine && .venv\\Scripts\\python scripts/export_case_index.py --run"
)


@dataclass
class Collected:
    """一条 pytest 用例的静态元数据。"""

    row: dict[str, Any]
    module: str


class _Collector:
    """在 pytest 收集结束时抓取全部 item。"""

    def __init__(self) -> None:
        self.items: list[Any] = []

    def pytest_collection_finish(self, session: Any) -> None:  # noqa: ANN401 - pytest hook
        self.items = list(session.items)


def _collect(paths: tuple[str, ...]) -> tuple[list[Any], str]:
    """收集用例；返回 (items, pytest 版本)。

    刻意不传 ``--env``：``tests/unit/test_config.py`` 有一条用例断言 ``--env`` 选项
    默认为 None，显式传参会把它弄红。环境由仓库默认解析（``AUTOTEST_ENV`` / .env）。
    """
    import pytest

    collector = _Collector()
    args = [
        "--collect-only",
        "-q",
        "-p",
        "no:cacheprovider",
        *paths,
    ]
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(io.StringIO()):
        code = pytest.main(args, plugins=[collector])
    if code not in (0, 5):
        sys.stderr.write(buffer.getvalue())
        raise SystemExit(f"pytest 收集失败（exit code {code}）")
    return collector.items, pytest.__version__


def _rel_file(item: Any) -> str:  # noqa: ANN401 - pytest item
    """仓库内的相对路径。

    注意：item.location[0] 在本仓库会返回 ``..\\tests\\api\\x.py``（相对位置不可靠），
    只能用 ``item.path`` 再相对 engine 根目录换算。
    """
    path = Path(str(getattr(item, "path", None) or item.fspath)).resolve()
    return path.relative_to(ENGINE_ROOT).as_posix()


def _source_head(path: Path, start_line: int) -> tuple[int, list[str], list[str]]:
    """从 pytest 给出的起始行（装饰器行）向下找到 def 块。

    返回 (def 首行行号 1-based, 装饰器行列表, def 块各行原文)。location 的行号指向装饰器
    而非 def，因此必须扫描；多行签名要一直读到以 ``:`` 结尾的那行。
    """
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return start_line + 1, [], []

    index = max(0, start_line)
    limit = min(len(lines), index + 40)
    def_line = None
    while index < limit:
        if lines[index].lstrip().startswith("def "):
            def_line = index
            break
        index += 1
    if def_line is None:
        return start_line + 1, [], []

    decorators = [
        text.strip()
        for text in lines[max(0, start_line) : def_line]
        if text.strip().startswith("@")
    ]

    block: list[str] = []
    cursor = def_line
    while cursor < len(lines) and len(block) < 16:
        text = lines[cursor].rstrip()
        block.append(text)
        if text.endswith(":"):
            break
        cursor += 1
    return def_line + 1, decorators, block


def _display_name(item: Any) -> str | None:  # noqa: ANN401 - pytest item
    """allure 标题：``@allure.title`` 会在函数上留 ``__allure_display_name__``。"""
    obj = getattr(item, "obj", None)
    title = getattr(obj, "__allure_display_name__", None)
    if not isinstance(title, str) or not title.strip():
        return None

    callspec = getattr(item, "callspec", None)
    if callspec:
        for key, value in callspec.params.items():
            if isinstance(value, (str, int, float, bool)):
                title = title.replace("{" + key + "}", str(value))
    return title.strip()


def _labels(item: Any) -> tuple[str | None, str | None, str | None]:  # noqa: ANN401
    """allure 的 feature / story / severity 标签。"""
    found: dict[str, str] = {}
    for marker in item.iter_markers(name="allure_label"):
        label_type = marker.kwargs.get("label_type")
        if label_type and marker.args and label_type not in found:
            found[str(label_type)] = str(marker.args[0])
    return found.get("feature"), found.get("story"), found.get("severity")


def _static_skip(item: Any) -> dict[str, str] | None:  # noqa: ANN401
    """静态可判定的跳过（``skipif`` 条件已是布尔、或 ``skip`` marker）。

    条件写成字符串表达式时无法静态求值，这里跳过 —— 那类用例只能靠运行结果体现。
    """
    for marker in item.iter_markers(name="skipif"):
        args = list(marker.args)
        if args and args[0] is True:
            return {
                "reason": str(marker.kwargs.get("reason") or "skipif 条件成立"),
                "source": "skipif",
            }
    marker = item.get_closest_marker("skip")
    if marker is not None:
        return {
            "reason": str(marker.kwargs.get("reason") or "skip marker"),
            "source": "skip",
        }
    return None


def _data_binding(item: Any) -> dict[str, Any] | None:  # noqa: ANN401
    """``@pytest.mark.yaml_data(file=..., group=...)`` 绑定及其消费的字段。"""
    marker = item.get_closest_marker("yaml_data")
    if marker is None:
        return None
    callspec = getattr(item, "callspec", None)
    fields = sorted(callspec.params) if callspec else []
    return {
        "file": str(marker.kwargs.get("file") or ""),
        "group": str(marker.kwargs.get("group") or ""),
        "fields": fields,
    }


def _row_of(item: Any) -> Collected:  # noqa: ANN401 - pytest item
    file = _rel_file(item)
    path = ENGINE_ROOT / file
    start_line = int(item.location[1])
    line, decorators, def_block = _source_head(path, start_line)

    obj = getattr(item, "obj", None)
    func = getattr(item, "originalname", None) or item.name.split("[", 1)[0]
    param: str | None = None
    if item.name.startswith(f"{func}[") and item.name.endswith("]"):
        param = item.name[len(func) + 1 : -1]

    parent = item.parent
    class_name = parent.name if parent is not None and type(parent).__name__ == "Class" else None

    callspec = getattr(item, "callspec", None)
    param_keys = set(callspec.params) if callspec else set()
    fixtures = [
        name
        for name in getattr(item, "fixturenames", []) or []
        if name not in param_keys and name != "request" and not name.startswith("_")
    ]

    feature, story, severity = _labels(item)
    doc = inspect.getdoc(obj) if obj is not None else None
    doc_first = doc.strip().splitlines()[0].strip() if doc else None

    try:
        signature = str(inspect.signature(obj)) if obj is not None else "()"
    except (TypeError, ValueError):
        signature = "(...)"

    row: dict[str, Any] = {
        "id": item.nodeid,
        "file": file,
        "line": line,
        "defLine": def_block,
        "className": class_name,
        "func": func,
        "param": param,
        "title": _display_name(item) or doc_first or func,
        "doc": doc_first,
        "markers": sorted({m.name for m in item.iter_markers()} - EXCLUDED_MARKERS),
        "feature": feature,
        "story": story,
        "severity": severity,
        "skip": _static_skip(item),
        "data": _data_binding(item),
        "fixtures": fixtures,
        "decorators": decorators,
        "signature": signature,
        "lastRun": None,
    }
    module = file[: -len(".py")].replace("/", ".") if file.endswith(".py") else file
    return Collected(row=row, module=module)


def _result_for(
    results: dict[str, dict[str, Any]],
    module: str,
    row: dict[str, Any],
) -> dict[str, Any] | None:
    """在 junit 结果里找到这条用例。

    junitxml 的 ``classname`` 形如 ``tests.api.test_example.TestCreateUser``（模块 + 类），
    ``name`` 只含函数与参数。不同 pytest 版本的写法略有差异，这里按常见几种键依次尝试。
    """
    base = row["func"] if row["param"] is None else f"{row['func']}[{row['param']}]"
    class_name = row["className"]
    candidates = []
    if class_name:
        candidates.append(f"{module}.{class_name}::{base}")
        candidates.append(f"{module}::{class_name}.{base}")
    candidates.append(f"{module}::{base}")
    for key in candidates:
        found = results.get(key)
        if found is not None:
            return found
    return None


def _parse_junit(path: Path) -> dict[str, dict[str, Any]]:
    """junit XML → {classname::name: 结果}；键与 ``_junit_key`` 保持一致。"""
    results: dict[str, dict[str, Any]] = {}
    try:
        tree = ET.parse(path)
    except (OSError, ET.ParseError) as exc:
        sys.stderr.write(f"忽略无法解析的 junit 报告：{exc}\n")
        return results

    for case in tree.iter("testcase"):
        key = f"{case.get('classname') or ''}::{case.get('name') or ''}"
        state = "passed"
        message: str | None = None
        skipped = case.find("skipped")
        failure = case.find("failure")
        error = case.find("error")
        if skipped is not None:
            state = "skipped"
            message = skipped.get("message") or (skipped.text or "").strip() or None
        elif failure is not None:
            state = "failed"
            message = (failure.get("message") or "").strip() or None
        elif error is not None:
            state = "error"
            message = (error.get("message") or "").strip() or None
        try:
            duration = float(case.get("time") or 0) * 1000
        except ValueError:
            duration = 0
        results[key] = {
            "state": state,
            "durationMs": round(duration),
            "message": message[:400] if message else None,
        }
    return results


def _run_suite(paths: tuple[str, ...]) -> Path:
    """执行一次套件并返回 junit 路径。

    TEMP/TMP/TMPDIR 必须指向项目根之外：``utils.allure_attachment`` 只允许项目根内
    的附件路径，临时目录一旦落进 engine/，测试就会因为"路径在根内"而失败 —— 那是
    环境假象，不是用例缺陷。同时 Playwright 的临时 profile 也会落在同一个目录，
    放在仓库内会让浏览器启动失败、整批用例被 skip。
    """
    temp_root = REPO_ROOT / ".tmp" / "pytest-temp"
    temp_root.mkdir(parents=True, exist_ok=True)
    junit = temp_root / "junit.xml"
    if junit.exists():
        junit.unlink()

    env_vars = dict(os.environ)
    env_vars.update(
        TEMP=str(temp_root),
        TMP=str(temp_root),
        TMPDIR=str(temp_root),
        PYTHONIOENCODING="utf-8",
    )
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        f"--junitxml={junit}",
        *paths,
    ]
    print(f"运行套件：{' '.join(command)}")
    subprocess.run(command, cwd=ENGINE_ROOT, env=env_vars, check=False)
    return junit


def _definition_ranges(file: str, text: str) -> dict[str, tuple[int, int]]:
    """每个用例定义在文件里的行号范围（含装饰器）。

    键与前端 ``definitionKey()`` 一致：``file::Class::func`` / ``file::::func``。
    ``pytest`` 的 ``location`` 行号指向首个装饰器；这里直接用 AST 的 ``lineno``
    与 ``end_lineno``，前端据此把整段函数（而不是函数头）标出来。
    """
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return {}

    ranges: dict[str, tuple[int, int]] = {}

    def remember(class_name: str, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        starts = [node.lineno, *(item.lineno for item in node.decorator_list)]
        ranges[f"{file}::{class_name}::{node.name}"] = (
            min(starts),
            node.end_lineno or node.lineno,
        )

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            remember("", node)
        elif isinstance(node, ast.ClassDef):
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    remember(node.name, child)
    return ranges


def _source_snapshot(
    files: list[str],
) -> tuple[dict[str, str], dict[str, tuple[int, int]]]:
    """读取文件原文，并算出全部用例定义的行号范围。"""
    sources: dict[str, str] = {}
    ranges: dict[str, tuple[int, int]] = {}
    for file in files:
        try:
            text = (ENGINE_ROOT / file).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        sources[file] = text
        ranges.update(_definition_ranges(file, text))
    return sources, ranges


def _render_sources(
    sources: dict[str, str],
    ranges: dict[str, tuple[int, int]],
) -> str:
    """生成源码快照模块：文件原文 + 用例定义范围。"""
    header = [
        "// 由 engine/scripts/export_case_index.py 生成，请勿手改。",
        f"// 重新生成：{REGEN_COMMAND}",
        "// 详情「源码」渲染完整文件；CASE_DEF_RANGES 用来定位并高亮当前用例。",
        "",
        "export const CASE_SOURCES: Record<string, string> = {",
    ]
    body = [
        f"  {json.dumps(file, ensure_ascii=False)}: {json.dumps(text, ensure_ascii=False)},"
        for file, text in sources.items()
    ]
    ranges_block = [
        "}",
        "",
        "export const CASE_DEF_RANGES: Record<string, readonly [number, number]> = {",
        *[
            f"  {json.dumps(key, ensure_ascii=False)}: [{start}, {end}],"
            for key, (start, end) in sorted(ranges.items())
        ],
        "}",
        "",
    ]
    return "\n".join([*header, *body, *ranges_block])


def _write_sources(files: list[str], out: Path) -> tuple[int, int]:
    sources, ranges = _source_snapshot(files)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_render_sources(sources, ranges), encoding="utf-8")
    return len(sources), len(ranges)


# ---------------------------------------------------------------------------
# 对外复用接口
#
# `export_snapshot.py`（Tauri 刷新命令的数据源）与 `main()` 共用下面这些函数。
# 收集、行号、源码、lastRun 合并只能有一份实现：两处各写一遍，行号与源码、
# 快照与运行结果迟早会各说各话。
# ---------------------------------------------------------------------------


def collect_rows(
    paths: tuple[str, ...] = DEFAULT_PATHS,
) -> tuple[list[dict[str, Any]], list[str], str]:
    """收集用例，返回 (rows, modules, pytest 版本)；modules 与 rows 一一对应。"""
    os.chdir(ENGINE_ROOT)
    items, pytest_version = _collect(tuple(paths))
    if not items:
        raise SystemExit("没有收集到任何用例，检查 --paths 与工作目录")
    collected = [_row_of(item) for item in items]
    return (
        [entry.row for entry in collected],
        [entry.module for entry in collected],
        pytest_version,
    )


def merge_junit(rows: list[dict[str, Any]], modules: list[str], junit: Path) -> int:
    """把 junit 结果合并进 rows 的 lastRun；返回报告里的结果条数。"""
    if not junit.is_absolute():
        junit = (ENGINE_ROOT / junit).resolve()
    results = _parse_junit(junit)
    for row, module in zip(rows, modules, strict=True):
        row["lastRun"] = _result_for(results, module, row)
    return len(results)


def latest_junit() -> Path | None:
    """最近一次运行的 junit 报告；没有就返回 None。

    刷新不执行用例，只合并已有结果。默认运行会把报告写到 `.tmp/pytest-temp`，
    也兼容手动放到 `engine/output` 或 `engine/` 下的报告。
    """
    candidates = [
        REPO_ROOT / ".tmp" / "pytest-temp" / "junit.xml",
        ENGINE_ROOT / "output" / "junit.xml",
        ENGINE_ROOT / "junit.xml",
    ]
    existing = [path for path in candidates if path.is_file()]
    if not existing:
        return None
    return max(existing, key=lambda path: path.stat().st_mtime)


def carry_last_run(rows: list[dict[str, Any]], previous: list[dict[str, Any]]) -> int:
    """按 id 继承上一份快照的 lastRun，返回继承条数。

    刷新不执行用例；没有新 junit 时如果留空，一次刷新就会把「上次运行」全部抹掉，
    那是在制造信息丢失，不是刷新。
    """
    known = {row.get("id"): row.get("lastRun") for row in previous}
    carried = 0
    for row in rows:
        previous_run = known.get(row.get("id"))
        if row.get("lastRun") is None and previous_run:
            row["lastRun"] = previous_run
            carried += 1
    return carried


def read_sources(
    files: list[str],
) -> tuple[dict[str, str], dict[str, tuple[int, int]]]:
    """读取文件原文与用例定义行号范围（源码快照与索引必须同批产出）。"""
    return _source_snapshot(files)


def build_meta(
    rows: list[dict[str, Any]],
    pytest_version: str,
    *,
    has_run: bool,
) -> dict[str, Any]:
    """索引元信息；`generatedAt` 每次刷新都会变，内容 hash 不包含它。"""
    files = sorted({row["file"] for row in rows})
    return {
        "generatedAt": _now(),
        "env": os.environ.get("AUTOTEST_ENV", "beta"),
        "fileCount": len(files),
        "caseCount": len(rows),
        "pytest": pytest_version,
        "command": REGEN_COMMAND,
        "hasRun": has_run,
    }


def now_iso() -> str:
    """当前时间（带时区）；整包快照的 `generatedAt` 用同一份格式。"""
    return _now()


def _render(rows: list[dict[str, Any]], meta: dict[str, Any]) -> str:
    """生成 TypeScript 索引文件。

    ``CASE_ROWS`` 显式标注 ``CaseRow[]``：否则 tsc 会把 532 个字面量推断成巨型元组。
    每条用例一行，便于 diff。
    """
    header = [
        "// 由 engine/scripts/export_case_index.py 生成，请勿手改。",
        f"// 重新生成：{REGEN_COMMAND}",
        "",
        'import type { CaseRow } from "../types"',
        "",
        f"export const CASE_INDEX_META = {json.dumps(meta, ensure_ascii=False, indent=2)} as const",
        "",
        "export const CASE_ROWS: CaseRow[] = [",
    ]
    body = [f"  {json.dumps(row, ensure_ascii=False)}," for row in rows]
    return "\n".join([*header, *body, "]", ""])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导出用例索引到前端快照")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--paths", nargs="+", default=list(DEFAULT_PATHS))
    parser.add_argument(
        "--run-paths",
        nargs="+",
        default=["tests/unit", "tests/api"],
        help="执行范围；e2e 依赖公网，默认排除",
    )
    parser.add_argument("--run", action="store_true", help="执行一次套件以填充 lastRun")
    parser.add_argument("--junit", type=Path, default=None, help="使用已有 junit 报告")
    parser.add_argument(
        "--sources-out",
        type=Path,
        default=DEFAULT_SOURCES_OUT,
        help="源码快照（case-sources.ts）输出路径",
    )
    args = parser.parse_args(argv)

    paths = tuple(args.paths)

    rows, modules, pytest_version = collect_rows(paths)

    junit: Path | None = args.junit
    if junit is None and args.run:
        junit = _run_suite(tuple(args.run_paths))

    result_count = 0
    if junit is not None:
        result_count = merge_junit(rows, modules, junit)

    files = sorted({row["file"] for row in rows})
    static_skips = sum(1 for row in rows if row["skip"])
    observed_skips = sum(1 for row in rows if (row["lastRun"] or {}).get("state") == "skipped")
    failures = sum(
        1 for row in rows if (row["lastRun"] or {}).get("state") in ("failed", "error")
    )

    meta = build_meta(rows, pytest_version, has_run=bool(result_count))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(_render(rows, meta), encoding="utf-8")

    print(
        f"cases={len(rows)} files={len(files)} static_skip={static_skips} "
        f"observed_skip={observed_skips} failed={failures} lastRun={result_count}"
    )
    print(f"写入 {args.out.relative_to(REPO_ROOT).as_posix()}")

    source_count, def_count = _write_sources(files, args.sources_out)
    print(f"sources={source_count} definitions={def_count}")
    print(f"写入 {args.sources_out.relative_to(REPO_ROOT).as_posix()}")
    return 0


def _now() -> str:
    from datetime import datetime

    return datetime.now().astimezone().isoformat(timespec="seconds")


if __name__ == "__main__":
    raise SystemExit(main())
