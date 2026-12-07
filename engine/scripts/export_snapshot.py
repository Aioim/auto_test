#!/usr/bin/env python3
"""导出整包只读快照：用例 + 源码 + 测试数据 + Git → 单个 JSON。

给桌面端的 `reload_snapshot` 命令用。与 `export_case_index.py` 的区别只有一点：
那个脚本把结果写成 TS 生成文件（构建产物），这个脚本把结果写成 JSON（运行时
数据）。**刷新不能回写 `desktop/src/**` 下的生成文件**——写 TS 会触发 Vite 整页
重载，用户刚设好的筛选、选中、分栏全部丢失，正好与「重新加载」的目的相反。

用法
----
    cd engine
    .venv\\Scripts\\python scripts/export_snapshot.py --json-out ../.tmp/snap.json

产物
----
``--json-out`` 指定的 JSON：

    {version, generatedAt, cases: {meta, rows, sources, ranges},
     data: {groups, files}, git: {repo, files}, warnings: [...]}

失败时同一个文件写成 ``{"error": {code, stage, message, detail}}`` 并以非 0 退出，
调用方（Rust 命令）据此区分「扫描失败」与「JSON 坏了」。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import export_case_index as cases_mod
import export_git_status as git_mod
import export_test_data as data_mod

REPO_ROOT = cases_mod.REPO_ROOT
ENGINE_ROOT = cases_mod.ENGINE_ROOT

#: 刷新不执行用例，lastRun 只能来自 junit 或上一份快照。上一份快照的缓存放在
#: engine 的 `.tmp`（已被 .gitignore 忽略），与 Rust 命令的临时文件同目录，
#: 避免一次刷新把运行结果全抹掉、也避免两处 `.tmp` 各自堆积。
LAST_RUN_CACHE = ENGINE_ROOT / ".tmp" / "snapshot-last-run.json"
#: 旧版本写在仓库根 `.tmp` 下；只读一次做迁移，之后统一写 ENGINE_ROOT。
LEGACY_LAST_RUN_CACHE = REPO_ROOT / ".tmp" / "snapshot-last-run.json"


def _load_last_run_cache() -> list[dict[str, Any]]:
    for path in (LAST_RUN_CACHE, LEGACY_LAST_RUN_CACHE):
        if not path.is_file():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        rows = payload.get("rows") if isinstance(payload, dict) else None
        return [row for row in rows or [] if isinstance(row, dict)]
    return []


def _save_last_run_cache(rows: list[dict[str, Any]]) -> None:
    light = [{"id": row["id"], "lastRun": row["lastRun"]} for row in rows if row.get("lastRun")]
    try:
        LAST_RUN_CACHE.parent.mkdir(parents=True, exist_ok=True)
        LAST_RUN_CACHE.write_text(
            json.dumps({"rows": light}, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        # 缓存写不进去只影响「下次刷新能否继承 lastRun」，不该让整次刷新失败。
        pass


def build_cases() -> dict[str, Any]:
    """收集用例 + 源码 + 最近一次运行结果。"""
    rows, modules, pytest_version = cases_mod.collect_rows()

    junit = cases_mod.latest_junit()
    result_count = cases_mod.merge_junit(rows, modules, junit) if junit else 0
    carried = cases_mod.carry_last_run(rows, _load_last_run_cache())

    files = sorted({row["file"] for row in rows})
    sources, ranges = cases_mod.read_sources(files)
    meta = cases_mod.build_meta(
        rows,
        pytest_version,
        has_run=bool(result_count) or carried > 0,
    )
    return {
        "meta": meta,
        "rows": rows,
        "sources": sources,
        "ranges": {key: list(value) for key, value in ranges.items()},
    }


def build_data() -> dict[str, Any]:
    groups, files, warnings = data_mod.scan_groups()
    return {"groups": groups, "files": files, "warnings": warnings}


def build_git() -> dict[str, Any]:
    index = git_mod.collect(
        REPO_ROOT,
        git_mod.DEFAULT_CASE_ROOT,
        git_mod.DEFAULT_DATA_ROOT,
        history_limit=10,
    )
    return {"repo": index["repo"], "files": index["files"]}


def _without_timestamps(node: Any) -> Any:
    """递归剔除 `generatedAt`：只有时间变化不算新版本。"""
    if isinstance(node, dict):
        return {key: _without_timestamps(value) for key, value in node.items() if key != "generatedAt"}
    if isinstance(node, list):
        return [_without_timestamps(item) for item in node]
    return node


def content_version(payload: dict[str, Any]) -> str:
    """内容 hash。

    **除时间戳外的全部字段**都参与：早先只取 cases.rows / data / git，导致
    `cases.meta` 与 `warnings` 变化时 version 不变，`since` 短路会让前端收到
    「已是最新」，扫描期新出现的告警被静默吞掉。这里改成白名单式排除，
    新增字段默认参与哈希，不会再漏。
    """
    basis = {key: value for key, value in payload.items() if key not in ("version", "unchanged")}
    blob = json.dumps(
        _without_timestamps(basis),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def build_snapshot() -> dict[str, Any]:
    cases = build_cases()
    data = build_data()
    payload: dict[str, Any] = {
        "generatedAt": cases_mod.now_iso(),
        "cases": cases,
        "data": {"groups": data["groups"], "files": data["files"]},
        "git": build_git(),
        "warnings": data["warnings"],
    }
    payload["version"] = content_version(payload)
    return payload


def _write_error(out: Path, code: str, stage: str, message: str, detail: str | None) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {"error": {"code": code, "stage": stage, "message": message, "detail": detail}},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导出整包快照 JSON（只读，不写源码树）")
    parser.add_argument("--json-out", type=Path, required=True)
    parser.add_argument(
        "--scope",
        default="all",
        choices=["all"],
        help="预留：页面只会请求 all；部分刷新会破坏用例与数据的绑定一致性",
    )
    args = parser.parse_args(argv)

    try:
        payload = build_snapshot()
    except SystemExit as exc:
        # `collect_rows` 在收集为空时用 SystemExit 表达；转成结构化错误，
        # 否则 Rust 侧只能看到「exit 1 + 空文件」。
        message = str(exc.code) if exc.code not in (0, None) else "未收集到任何用例"
        _write_error(args.json_out, "E_PARSE", "collect", message, "pytest 收集结果为空")
        return 1
    except Exception as exc:  # noqa: BLE001 - 进程边界必须兜住全部异常
        code, stage = data_mod.classify(exc)
        _write_error(args.json_out, code, stage, str(exc) or type(exc).__name__, repr(exc))
        return 1

    _save_last_run_cache(payload["cases"]["rows"])

    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    cases = payload["cases"]
    print(
        f"cases={len(cases['rows'])} files={len(cases['sources'])} "
        f"groups={len(payload['data']['groups'])} warnings={len(payload['warnings'])} "
        f"version={payload['version']}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
