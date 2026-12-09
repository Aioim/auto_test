#!/usr/bin/env python3
"""导出「运行中心」数据：把 Allure 结果聚合成运行记录。

为什么需要它
------------
运行中心和用例页不一样：用例页的 ``lastRun`` 是「每条用例最近一次结果」，
没有运行边界、起止时间、套件分布与跳过原因。Allure 的 ``*-result.json`` 恰好
带着每条用例的 start/stop、status、statusDetails、attachments 与标签，按时间
聚合后就是一次真实运行的全部事实。这里只做**只读聚合**，不执行用例、不修改
``output/allure-results``。

聚合规则
--------
Allure 没有 run_id。按「结果文件开始时间」排序后，相邻两条的开始时间间隔超过
``--gap-seconds``（默认 600 秒）就视为新的一次运行。这条规则会写进产物的
``notes``，页面照实展示，不把猜测说成事实。

用法
----
    cd engine
    .venv\\Scripts\\python scripts/export_run_index.py
    .venv\\Scripts\\python scripts/export_run_index.py --json-out ../.tmp/runs.json

产物
----
不再生成编译期快照；``--json-out`` 写一份 JSON 供排查，运行时数据由
``scripts/semantic/runs.py`` 直接复用 :func:`build_index`。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ENGINE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ENGINE_ROOT.parent
DEFAULT_RESULTS_DIR = ENGINE_ROOT / "output" / "allure-results"

DEFAULT_GAP_SECONDS = 600
DEFAULT_MAX_RUNS = 20
#: 单条文本字段的截断上限：详情要能看，但整包快照不能因为一个超长 trace 爆掉。
#: 页面要替代 Allure 详情，错误信息与 trace 必须基本完整；上限只防极端情况。
MESSAGE_LIMIT = 8_000
TRACE_LIMIT = 16_000
STDOUT_LIMIT = 4_000
DESCRIPTION_LIMIT = 4_000
PARAM_VALUE_LIMIT = 500
MAX_PARAMS = 32
MAX_LINKS = 20
STEP_NAME_LIMIT = 300
MAX_STEP_DEPTH = 8
MAX_STEPS_PER_CASE = 200
#: 文本 / JSON 附件内联上限：单条与整次运行各一档，超出记 `truncated` / `omitted`。
ATTACH_TEXT_LIMIT = 64_000
ATTACH_TOTAL_LIMIT = 2_000_000


def _iso(ms: int | float | None) -> str | None:
    """Allure 的 epoch 毫秒 → 带本地时区偏移的 ISO 时间。

    ``datetime.fromtimestamp`` 本身就会在越界时间戳上抛
    ``OSError``/``OverflowError``（Windows 对个别历史时间戳更会报 errno 22），
    它必须在 try 里——旧实现只包住了 ``astimezone()``，一条坏时间戳就能让
    整包导出失败。完全无法表示时返回 None。
    """
    if not ms:
        return None
    try:
        moment = datetime.fromtimestamp(float(ms) / 1000)
    except (OSError, OverflowError, ValueError, TypeError):
        return None
    try:
        return moment.astimezone().isoformat(timespec="seconds")
    except (OSError, OverflowError, ValueError):
        return moment.replace(tzinfo=UTC).isoformat(timespec="seconds")


def _text(value: Any, limit: int) -> tuple[str | None, bool]:
    """把字段收成字符串并截断；返回值第二项表示是否发生截断。"""
    if value is None:
        return None, False
    if not isinstance(value, str):
        value = str(value)
    value = value.strip()
    if not value:
        return None, False
    if len(value) <= limit:
        return value, False
    return value[:limit] + "\n…（已截断）", True


def _labels(result: dict[str, Any]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for label in result.get("labels") or []:
        if isinstance(label, dict) and isinstance(label.get("name"), str):
            mapping.setdefault(label["name"], str(label.get("value", "")))
    return mapping


def _case_file(result: dict[str, Any]) -> str:
    """从 titlePath 里取到 ``*.py`` 为止，得到仓库相对路径。"""
    prefix: list[str] = []
    for part in result.get("titlePath") or []:
        if not isinstance(part, str):
            continue
        prefix.append(part)
        if part.endswith(".py"):
            return "/".join(prefix)

    # 兜底：fullName = tests.api.test_example.TestAuth#test_x，
    # 用 package 标签（tests.api.test_example）还原文件路径。
    labels = _labels(result)
    package = labels.get("package") or ""
    if package:
        return package.replace(".", "/") + ".py"
    suite = labels.get("suite") or ""
    return suite + ".py" if suite else "unknown.py"


def _case_classes(result: dict[str, Any]) -> list[str]:
    """titlePath 里 ``*.py`` 之后的元素是类名（可能有多层）。"""
    seen_file = False
    classes: list[str] = []
    for part in result.get("titlePath") or []:
        if not isinstance(part, str):
            continue
        if seen_file:
            classes.append(part)
        elif part.endswith(".py"):
            seen_file = True
    return classes


def _case_id(result: dict[str, Any], case_file: str) -> str:
    full_name = str(result.get("fullName") or "")
    func = full_name.split("#", 1)[1] if "#" in full_name else str(result.get("name") or "unknown")
    nodeid = "::".join([case_file, *_case_classes(result), func])
    params = result.get("parameters") or []
    if params:
        parts = []
        for param in params:
            if not isinstance(param, dict):
                continue
            value = str(param.get("value") or "")
            if len(value) > 80:
                value = value[:77] + "..."
            parts.append(f"{param.get('name')}={value}")
        nodeid = f"{nodeid}[{','.join(parts)}]"
    return nodeid


def _read_stdout(results_dir: Path, attachments: list[dict[str, Any]]) -> tuple[str | None, bool]:
    """拼接 stdout 文本附件；非文本附件只登记元数据，不读内容。"""
    chunks: list[str] = []
    truncated = False
    root = results_dir.resolve()
    for attachment in attachments:
        name = str(attachment.get("name") or "").lower()
        mime = str(attachment.get("type") or "")
        source = attachment.get("source")
        if name != "stdout" or not mime.startswith("text/") or not isinstance(source, str):
            continue
        candidate = (results_dir / source).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            continue
        try:
            raw = candidate.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        chunks.append(raw)
    if not chunks:
        return None, False
    text = "\n".join(chunks).strip()
    if len(text) > STDOUT_LIMIT:
        text = text[-STDOUT_LIMIT:]
        truncated = True
    return text, truncated


def _attachment_kind(mime: str) -> str:
    """附件展示方式：文本 / JSON / 图片 / 其它二进制。"""
    if mime.startswith("text/"):
        return "text"
    if mime == "application/json" or mime.endswith("+json"):
        return "json"
    if mime.startswith("image/"):
        return "image"
    return "binary"


def _attachment_payload(
    results_dir: Path,
    attachment: dict[str, Any],
    budget: list[int],
) -> dict[str, Any]:
    """附件元信息 + 可内联的文本内容。

    图片与其它二进制不内联：它们可能很大（e2e 截图），页面对图片按需调用
    ``run.attachment`` 读原文件，投影因此不会被 base64 撑大。
    文本 / JSON 内联，且受单条与整次运行两级上限约束，截断／跳过都写在字段里。
    """
    name = str(attachment.get("name") or "attachment")
    mime = str(attachment.get("type") or "application/octet-stream")
    kind = _attachment_kind(mime)
    raw_source = attachment.get("source")
    source = str(raw_source) if isinstance(raw_source, str) else ""
    size = 0
    text: str | None = None
    truncated = False
    omitted = False

    # source 只接受结果目录下的单个文件名：不跟 `..`、不跟子目录。
    if source and Path(source).name == source:
        try:
            size = (results_dir / source).stat().st_size
        except OSError:
            size = 0
        if kind in {"text", "json"}:
            if budget[0] <= 0:
                omitted = True
            else:
                try:
                    raw = (results_dir / source).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    raw = ""
                limit = min(ATTACH_TEXT_LIMIT, budget[0])
                if len(raw) > limit:
                    raw = raw[:limit]
                    truncated = True
                text = raw
                budget[0] -= len(raw)
    return {
        "name": name,
        "type": mime,
        "size": size,
        "source": source,
        "kind": kind,
        "text": text,
        "truncated": truncated,
        "omitted": omitted,
    }


def _params_payload(values: Any) -> list[dict[str, str]]:
    params: list[dict[str, str]] = []
    for param in (values or [])[:MAX_PARAMS]:
        if not isinstance(param, dict):
            continue
        value, _ = _text(param.get("value"), PARAM_VALUE_LIMIT)
        params.append({"name": str(param.get("name") or ""), "value": value or ""})
    return params


def _status_details(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _step_payload(
    step: dict[str, Any],
    results_dir: Path,
    budget: list[int],
    counter: list[int],
    depth: int = 0,
) -> dict[str, Any] | None:
    """Allure 的 step 可以无限嵌套；超过深度 / 条数上限就停止，不伪造节点。"""
    if depth > MAX_STEP_DEPTH or counter[0] >= MAX_STEPS_PER_CASE:
        return None
    counter[0] += 1
    start = int(step.get("start") or 0)
    stop = int(step.get("stop") or start)
    details = _status_details(step.get("statusDetails"))
    children = [
        payload
        for child in (step.get("steps") or [])
        if isinstance(child, dict)
        for payload in [_step_payload(child, results_dir, budget, counter, depth + 1)]
        if payload is not None
    ]
    return {
        "name": _text(step.get("name"), STEP_NAME_LIMIT)[0] or "",
        "status": str(step.get("status") or "unknown"),
        "startedAt": _iso(start) or "",
        "durationMs": max(0, stop - start),
        "message": _text(details.get("message"), MESSAGE_LIMIT)[0],
        "parameters": _params_payload(step.get("parameters")),
        "attachments": [
            _attachment_payload(results_dir, item, budget)
            for item in (step.get("attachments") or [])
            if isinstance(item, dict)
        ],
        "steps": children,
    }


def _fixture_payload(
    kind: str,
    fixture: dict[str, Any],
    results_dir: Path,
    budget: list[int],
) -> dict[str, Any]:
    """前置 / 后置：来自 container.json 的 befores / afters。"""
    start = int(fixture.get("start") or 0)
    stop = int(fixture.get("stop") or start)
    details = _status_details(fixture.get("statusDetails"))
    counter = [0]
    return {
        "kind": kind,
        "name": _text(fixture.get("name"), STEP_NAME_LIMIT)[0] or "",
        "status": str(fixture.get("status") or "unknown"),
        "startedAt": _iso(start) or "",
        "durationMs": max(0, stop - start),
        "message": _text(details.get("message"), MESSAGE_LIMIT)[0],
        "attachments": [
            _attachment_payload(results_dir, item, budget)
            for item in (fixture.get("attachments") or [])
            if isinstance(item, dict)
        ],
        "steps": [
            payload
            for child in (fixture.get("steps") or [])
            if isinstance(child, dict)
            for payload in [_step_payload(child, results_dir, budget, counter)]
            if payload is not None
        ],
    }


def _fixtures_by_child(
    containers: list[dict[str, Any]],
) -> dict[str, list[tuple[str, dict[str, Any]]]]:
    """container.children 是 result 的 uuid：把每个 fixture 挂到它覆盖的用例上。"""
    mapping: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
    for container in containers:
        entries: list[tuple[str, dict[str, Any]]] = []
        for kind, key in (("before", "befores"), ("after", "afters")):
            for item in container.get(key) or []:
                if isinstance(item, dict):
                    entries.append((kind, item))
        if not entries:
            continue
        for child in container.get("children") or []:
            if isinstance(child, str):
                mapping[child].extend(entries)
    return mapping


def read_results(results_dir: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """读取全部 result.json；坏文件跳过并记一条 note，不阻塞整包导出。"""
    notes: list[str] = []
    results: list[dict[str, Any]] = []
    broken = 0
    for path in sorted(results_dir.glob("*-result.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            broken += 1
            continue
        if not isinstance(payload, dict):
            broken += 1
            continue
        payload["_file"] = path.name
        results.append(payload)
    if broken:
        notes.append(f"{broken} 个 Allure 结果文件无法解析，已跳过。")
    return results, notes


def read_containers(results_dir: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """读取 container.json（setup / teardown）；坏文件跳过并记一条 note。"""
    notes: list[str] = []
    containers: list[dict[str, Any]] = []
    broken = 0
    for path in sorted(results_dir.glob("*-container.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            broken += 1
            continue
        if not isinstance(payload, dict):
            broken += 1
            continue
        containers.append(payload)
    if broken:
        notes.append(f"{broken} 个 Allure container 文件无法解析，已跳过。")
    return containers, notes


# ---------------------------------------------------------------------------
# 聚合
# ---------------------------------------------------------------------------
def group_runs(results: list[dict[str, Any]], gap_seconds: int) -> list[list[dict[str, Any]]]:
    """按开始时间把结果分成运行；相邻结果间隔超过 gap 就开一组。"""
    ordered = sorted(results, key=lambda item: int(item.get("start") or 0))
    runs: list[list[dict[str, Any]]] = []
    max_stop = 0
    gap_ms = gap_seconds * 1000
    for result in ordered:
        start = int(result.get("start") or 0)
        stop = int(result.get("stop") or start)
        if not runs or start - max_stop > gap_ms:
            runs.append([result])
            max_stop = stop
            continue
        runs[-1].append(result)
        max_stop = max(max_stop, stop)
    return runs


def _environment(results_dir: Path) -> str | None:
    """Allure 的 environment.properties（本仓库的 conftest 目前没写，页面会显示未记录）。"""
    path = results_dir / "environment.properties"
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None
    for line in raw.splitlines():
        if "=" not in line or line.lstrip().startswith("#"):
            continue
        key, value = line.split("=", 1)
        if key.strip().lower() in {"env", "environment", "autotest_env"} and value.strip():
            return value.strip()
    return None


def _root_of(file: str) -> str:
    parts = Path(file).parts
    if len(parts) >= 2 and parts[0] == "tests":
        return "/".join(parts[:2])
    return str(Path(file).parent).replace("\\", "/")


def _duration_delta(ms: int) -> timedelta:
    return timedelta(milliseconds=max(0, ms))


def _run_label(cases: list[dict[str, Any]]) -> str:
    """按用例数从多到少列出运行涉及的目录，例如 tests/unit + tests/api。"""
    counts: dict[str, int] = defaultdict(int)
    for case in cases:
        counts[_root_of(case["file"])] += 1
    roots = sorted(counts, key=lambda root: (-counts[root], root))
    if not roots:
        return "pytest"
    if len(roots) > 3:
        return " + ".join(roots[:3]) + f" +{len(roots) - 3}"
    return " + ".join(roots)


def _case_payload(
    result: dict[str, Any],
    results_dir: Path,
    fixtures: list[tuple[str, dict[str, Any]]],
    budget: list[int],
) -> dict[str, Any]:
    labels = _labels(result)
    details = _status_details(result.get("statusDetails"))
    attachments = [
        _attachment_payload(results_dir, item, budget)
        for item in (result.get("attachments") or [])
        if isinstance(item, dict)
    ]
    step_counter = [0]
    steps = [
        payload
        for step in (result.get("steps") or [])
        if isinstance(step, dict)
        for payload in [_step_payload(step, results_dir, budget, step_counter)]
        if payload is not None
    ]
    stdout, stdout_truncated = _read_stdout(results_dir, result.get("attachments") or [])
    message, message_truncated = _text(details.get("message"), MESSAGE_LIMIT)
    trace, trace_truncated = _text(details.get("trace"), TRACE_LIMIT)
    description, _ = _text(result.get("description"), DESCRIPTION_LIMIT)
    start = int(result.get("start") or 0)
    stop = int(result.get("stop") or start)
    case_file = _case_file(result)
    return {
        "id": _case_id(result, case_file),
        "name": str(result.get("name") or "unknown"),
        "title": str(result.get("name") or ""),
        "fullName": str(result.get("fullName") or ""),
        "historyId": str(result.get("historyId") or "") or None,
        "file": case_file,
        "suite": labels.get("suite") or Path(case_file).stem,
        "parentSuite": labels.get("parentSuite"),
        "subSuite": labels.get("subSuite"),
        "status": str(result.get("status") or "unknown"),
        "severity": labels.get("severity"),
        "owner": labels.get("owner"),
        "epic": labels.get("epic"),
        "description": description,
        "durationMs": max(0, stop - start),
        "startedAt": _iso(start) or "",
        "message": message,
        "messageTruncated": message_truncated,
        "trace": trace,
        "traceTruncated": trace_truncated,
        "stdout": stdout,
        "stdoutTruncated": stdout_truncated,
        "attachments": attachments,
        "steps": steps,
        "fixtures": [_fixture_payload(kind, item, results_dir, budget) for kind, item in fixtures],
        "params": _params_payload(result.get("parameters")),
        "links": [
            {
                "name": str(link.get("name") or ""),
                "url": str(link.get("url") or ""),
                "type": str(link.get("type") or "") or None,
            }
            for link in (result.get("links") or [])[:MAX_LINKS]
            if isinstance(link, dict) and link.get("url")
        ],
        "tags": sorted({str(label.get("value")) for label in result.get("labels") or [] if label.get("name") == "tag"}),
        "feature": labels.get("feature"),
        "story": labels.get("story"),
        "layer": labels.get("layer"),
        "thread": labels.get("thread"),
        "fileSource": str(result.get("_file") or ""),
    }


def _suite_payload(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for case in cases:
        grouped[case["suite"]].append(case)
    suites: list[dict[str, Any]] = []
    for name, items in grouped.items():
        statuses = [item["status"] for item in items]
        started = [item["startedAt"] for item in items if item["startedAt"]]
        # 套件耗时取墙钟跨度：并行执行时单条耗时之和会明显大于真实运行时间。
        span_ms = 0
        if started:
            try:
                first = datetime.fromisoformat(min(started))
                last_stop = max(
                    datetime.fromisoformat(item["startedAt"]) + _duration_delta(item["durationMs"])
                    for item in items
                    if item["startedAt"]
                )
                span_ms = max(0, int((last_stop - first).total_seconds() * 1000))
            except ValueError:
                span_ms = max((int(item.get("durationMs") or 0) for item in items), default=0)
        suites.append(
            {
                "name": name,
                "total": len(items),
                "passed": statuses.count("passed"),
                "failed": statuses.count("failed") + statuses.count("broken"),
                "skipped": statuses.count("skipped"),
                "durationMs": span_ms,
                "startedAt": min(started) if started else "",
            }
        )
    suites.sort(key=lambda item: (-item["total"], item["name"]))
    return suites


def _iter_attachments(case: dict[str, Any]) -> list[dict[str, Any]]:
    """用例 + 步骤 + 前置/后置里的全部附件（Allure 的产物统计口径）。"""
    found: list[dict[str, Any]] = list(case.get("attachments") or [])

    def walk_steps(steps: list[dict[str, Any]]) -> None:
        for step in steps:
            found.extend(step.get("attachments") or [])
            walk_steps(step.get("steps") or [])

    walk_steps(case.get("steps") or [])
    for fixture in case.get("fixtures") or []:
        found.extend(fixture.get("attachments") or [])
        walk_steps(fixture.get("steps") or [])
    return found


def build_run(
    results: list[dict[str, Any]],
    containers: list[dict[str, Any]],
    results_dir: Path,
    *,
    index: int,
    env: str | None,
    source_dir: str,
) -> dict[str, Any]:
    fixtures_by_child = _fixtures_by_child(containers)
    budget = [ATTACH_TOTAL_LIMIT]
    cases = [
        _case_payload(
            result,
            results_dir,
            fixtures_by_child.get(str(result.get("uuid") or ""), []),
            budget,
        )
        for result in results
    ]
    cases.sort(key=lambda item: item["startedAt"])
    # 参数值撞车时 id 会重复；React 列表与「复制 nodeid」都要求唯一。
    seen_ids: dict[str, int] = {}
    for case in cases:
        seen_ids[case["id"]] = seen_ids.get(case["id"], 0) + 1
        if seen_ids[case["id"]] > 1:
            case["id"] = f"{case['id']}#{seen_ids[case['id']]}"
    starts = [int(result.get("start") or 0) for result in results]
    stops = [int(result.get("stop") or 0) for result in results]
    started_ms = min(starts)
    finished_ms = max(stops)
    started_at = _iso(started_ms) or ""
    identity = hashlib.sha1(f"{started_ms}:{len(results)}".encode()).hexdigest()[:6]
    run_id = f"run-{datetime.fromtimestamp(started_ms / 1000).strftime('%Y%m%d-%H%M%S')}-{identity}"

    statuses = [case["status"] for case in cases]
    failed = statuses.count("failed") + statuses.count("broken")
    passed = statuses.count("passed")
    skipped = statuses.count("skipped")
    unknown = len(statuses) - failed - passed - skipped

    artifacts = {"text": 0, "image": 0, "other": 0, "bytes": 0}
    for case in cases:
        for attachment in _iter_attachments(case):
            mime = str(attachment.get("type") or "")
            if mime.startswith("image/"):
                artifacts["image"] += 1
            elif mime.startswith("text/"):
                artifacts["text"] += 1
            else:
                artifacts["other"] += 1
            artifacts["bytes"] += int(attachment.get("size") or 0)

    return {
        "id": run_id,
        "index": index,
        "label": _run_label(cases),
        "status": "failed" if failed else ("passed" if cases else "unknown"),
        "startedAt": started_at,
        "finishedAt": _iso(finished_ms) or started_at,
        "durationMs": max(0, finished_ms - started_ms),
        "env": env,
        "command": None,
        "git": None,
        "passRate": round(passed / len(cases) * 100) if cases else 0,
        "totals": {
            "total": len(cases),
            "passed": passed,
            "failed": failed,
            "skipped": skipped,
            "unknown": unknown,
        },
        "suites": _suite_payload(cases),
        "cases": cases,
        "artifacts": artifacts,
        "source": {
            "kind": "allure",
            "dir": source_dir,
            "resultFiles": len(results),
        },
    }


def _repo_state(repo_root: Path) -> dict[str, Any]:
    def git(*args: str) -> str | None:
        try:
            completed = subprocess.run(
                ["git", *args],
                cwd=repo_root,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        value = completed.stdout.strip()
        return value or None

    return {
        "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
        "commit": git("rev-parse", "--short", "HEAD"),
        "generatedAt": _iso(datetime.now().timestamp() * 1000),
    }


def build_index(
    results_dir: Path = DEFAULT_RESULTS_DIR,
    *,
    repo_root: Path | None = None,
    gap_seconds: int = DEFAULT_GAP_SECONDS,
    max_runs: int = DEFAULT_MAX_RUNS,
) -> dict[str, Any]:
    """聚合 Allure 结果为运行中心快照。

    ``repo_root`` 只为 semantic provider 的单元测试注入临时仓库；页面与 CLI 用默认
    的仓库根。整个仓库只有这一份聚合实现，``scripts/semantic/runs.py`` 直接复用。
    """
    root = repo_root or REPO_ROOT
    notes: list[str] = [
        f"运行为 Allure 结果的只读聚合：相邻用例开始时间间隔超过 {gap_seconds} 秒视为新运行。",
        "Allure 默认不记录环境、执行命令与 Git 提交；页面把这些字段显示为「未记录」，不做推断。",
        "步骤、前置/后置与描述来自同一批 result/container；文本、JSON 附件内联（有上限），"
        "图片只登记元信息、页面按需读取原文件。",
    ]
    result_files = list(results_dir.glob("*-result.json")) if results_dir.is_dir() else []
    container_files = list(results_dir.glob("*-container.json")) if results_dir.is_dir() else []

    try:
        source_dir = results_dir.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        source_dir = results_dir.as_posix()

    if not result_files:
        notes.append("没有找到 Allure 结果。先运行 pytest（--alluredir=output/allure-results）再刷新。")
        return {
            "generatedAt": _iso(datetime.now().timestamp() * 1000) or "",
            "source": {
                "kind": "allure",
                "dir": source_dir,
                "resultFiles": 0,
                "containerFiles": len(container_files),
                "results": 0,
                "runs": 0,
                "gapSeconds": gap_seconds,
                "maxRuns": max_runs,
            },
            "repo": _repo_state(root),
            "runs": [],
            "notes": notes,
        }

    results, read_notes = read_results(results_dir)
    containers, container_notes = read_containers(results_dir)
    notes.extend(read_notes)
    notes.extend(container_notes)
    groups = group_runs(results, gap_seconds)
    total_runs = len(groups)
    if total_runs > max_runs:
        notes.append(f"共聚合出 {total_runs} 次运行，只保留最近 {max_runs} 次。")
        groups = groups[-max_runs:]

    env = _environment(results_dir)
    runs = [
        build_run(
            group,
            containers,
            results_dir,
            index=len(groups) - offset + 1,
            env=env,
            source_dir=source_dir,
        )
        for offset, group in enumerate(reversed(groups), start=1)
    ]

    notes.append(
        f"本次从 {len(result_files)} 个 result.json / {len(container_files)} 个 container.json "
        f"聚合出 {len(runs)} 次运行。"
    )

    return {
        "generatedAt": _iso(datetime.now().timestamp() * 1000) or "",
        "source": {
            "kind": "allure",
            "dir": source_dir,
            "resultFiles": len(result_files),
            "containerFiles": len(container_files),
            "results": len(results),
            "runs": total_runs,
            "gapSeconds": gap_seconds,
            "maxRuns": max_runs,
        },
        "repo": _repo_state(root),
        "runs": runs,
        "notes": notes,
    }


# ---------------------------------------------------------------------------
# 输出
# ---------------------------------------------------------------------------
def write_json(index: dict[str, Any], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="聚合 Allure 结果为 JSON（只读）")
    parser.add_argument("--results-dir", type=Path, default=DEFAULT_RESULTS_DIR)
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--gap-seconds", type=int, default=DEFAULT_GAP_SECONDS)
    parser.add_argument("--max-runs", type=int, default=DEFAULT_MAX_RUNS)
    args = parser.parse_args(argv)

    index = build_index(
        args.results_dir,
        gap_seconds=max(1, args.gap_seconds),
        max_runs=max(1, args.max_runs),
    )
    if args.json_out:
        write_json(index, args.json_out)

    runs = index["runs"]
    cases = sum(run["totals"]["total"] for run in runs)
    print(
        f"runs={len(runs)} cases={cases} results={index['source']['results']} gap={index['source']['gapSeconds']}s",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
