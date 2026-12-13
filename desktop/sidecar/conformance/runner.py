"""Conformance runner for analyzer adapters.

The runner is intentionally transport-level: it checks the handshake, the
``analyze`` result shape (including streaming batches), ``rows`` pagination,
``validate`` diagnostics, unknown-method handling and ``shutdown``. A
language-specific analyzer passes by implementing the same contracts; the host
does not need to know its language.

Usage::

    python -m conformance.runner                 # fake adapter, normal scenario
    python -m conformance.runner --json          # machine-readable report
    python -m conformance.runner --adapter "go run ./cmd/analyzer"

Exit code is 0 when every required check passes, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

if __package__ in (None, ""):  # pragma: no cover - direct script execution
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from autotest_core.analysis.client import (
    AnalyzerError,
    AnalyzerProcess,
    AnalyzerProtocolError,
)
from autotest_core.analysis.units import (
    UnitError,
    validate_analyze_result,
    validate_batch,
    validate_diagnostic,
)

FAKE_ADAPTER = Path(__file__).resolve().parent / "fake_adapter.py"


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""
    skipped: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Report:
    adapter: list[str]
    checks: list[Check] = field(default_factory=list)
    duration_ms: int = 0

    @property
    def ok(self) -> bool:
        return all(check.ok or check.skipped for check in self.checks)

    def add(
        self,
        name: str,
        ok: bool,
        detail: str = "",
        *,
        skipped: bool = False,
    ) -> None:
        self.checks.append(Check(name=name, ok=ok, detail=detail, skipped=skipped))

    def to_dict(self) -> dict[str, Any]:
        return {
            "adapter": self.adapter,
            "ok": self.ok,
            "durationMs": self.duration_ms,
            "checks": [check.to_dict() for check in self.checks],
        }


def default_command(scenario: str = "normal") -> list[str]:
    return [sys.executable, str(FAKE_ADAPTER), "--scenario", scenario]


def run_conformance(
    adapter_command: Sequence[str] | None = None,
    *,
    cwd: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    timeout: float = 20.0,
    project_root: str | Path | None = None,
    roots: Sequence[Mapping[str, Any]] | None = None,
    validate_fixture: Mapping[str, Any] | None = None,
) -> Report:
    """Run every positive conformance check against one adapter."""
    command = list(adapter_command) if adapter_command else default_command()
    report = Report(adapter=command)
    started = time.monotonic()
    process = AnalyzerProcess(command, cwd=cwd, env=env)
    try:
        hello = _check_hello(report, process)
        if hello is None:
            return report
        cases, groups = _check_analyze_all(report, process, project_root, roots)
        if cases is None:
            return report
        _check_analyze_files(report, process, cases, project_root)
        if "stream-analyze" in hello.features:
            _check_stream(report, process, project_root, roots)
        else:
            report.add("analyze-stream", True, "适配器未声明 stream-analyze", skipped=True)
        _check_rows(report, process, groups)
        _check_validate(report, process, hello, validate_fixture)
        _check_unknown_method(report, process)
        _check_doctor(report, process)
        _check_shutdown(report, process)
        return report
    finally:
        process.close()
        report.duration_ms = int((time.monotonic() - started) * 1000)


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------


def _check_hello(report: Report, process: AnalyzerProcess) -> Any:
    try:
        hello = process.start()
    except AnalyzerError as error:
        report.add("hello", False, f"{error.code}: {error}")
        return None
    except Exception as error:  # noqa: BLE001 - conformance reports, never crashes
        report.add("hello", False, f"启动失败：{error}")
        return None
    problems: list[str] = []
    if hello.negotiated.version.major != 2:
        problems.append(f"protocol major={hello.negotiated.version.major}")
    if "analyze" not in hello.capabilities:
        problems.append("capabilities 未包含 analyze")
    if not hello.engine_id:
        problems.append("engine.id 为空")
    report.add(
        "hello",
        not problems,
        "; ".join(problems) if problems else f"protocol={hello.version} engine={hello.engine_id}",
    )
    return hello


def _check_analyze_all(
    report: Report,
    process: AnalyzerProcess,
    project_root: str | Path | None,
    roots: Sequence[Mapping[str, Any]] | None,
) -> tuple[list[dict[str, Any]] | None, list[dict[str, Any]]]:
    if roots is None:
        roots = [
            {"id": "cases", "kind": "testCase", "path": "pkg"},
            {"id": "data", "kind": "testData", "path": "testdata"},
        ]
    try:
        raw = process.analyze(
            analysis_id="conformance-all",
            mode="all",
            roots=list(roots),
            options={
                "projectRoot": str(Path(project_root).resolve())
                if project_root
                else os.getcwd()
            },
        )
        result = validate_analyze_result(raw)
    except (AnalyzerError, UnitError) as error:
        report.add("analyze-all", False, f"{getattr(error, 'code', 'E_ENGINE_SCHEMA')}: {error}")
        return None, []
    cases: list[dict[str, Any]] = []
    groups: list[dict[str, Any]] = []
    for unit in result["units"]:
        if unit["kind"] == "case":
            cases.extend(unit["payload"]["cases"])
        else:
            groups.extend(unit["payload"]["groups"])
    problems: list[str] = []
    if not result["units"]:
        problems.append("没有返回任何 unit")
    if not cases:
        problems.append("没有 case 单元")
    report.add(
        "analyze-all",
        not problems,
        "; ".join(problems)
        if problems
        else f"units={len(result['units'])} cases={len(cases)} groups={len(groups)}",
    )
    return cases, groups


def _check_analyze_files(
    report: Report,
    process: AnalyzerProcess,
    cases: list[dict[str, Any]],
    project_root: str | Path | None,
) -> None:
    if not cases or not cases[0].get("locator"):
        report.add("analyze-files", True, "没有可用于文件级分析的 locator", skipped=True)
        return
    uri = cases[0]["locator"]["uri"]
    requested = [uri, "__conformance_missing__.go"]
    try:
        raw = process.analyze(
            analysis_id="conformance-files",
            mode="files",
            files=requested,
            options={
                "projectRoot": str(Path(project_root).resolve())
                if project_root
                else os.getcwd()
            },
        )
        result = validate_analyze_result(raw)
    except (AnalyzerError, UnitError) as error:
        report.add("analyze-files", False, f"{getattr(error, 'code', 'E_ENGINE_SCHEMA')}: {error}")
        return
    returned = {unit["uri"][len("file:") :] for unit in result["units"]}
    unknown = {"__conformance_missing__.go"}
    problems: list[str] = []
    if not returned.issubset(set(requested)):
        problems.append(f"返回了未请求的文件：{sorted(returned - set(requested))}")
    if not (returned & {uri} or uri in result["stale"]):
        problems.append(f"变更文件 {uri} 既没有 unit 也没有 stale")
    if not (unknown & set(result["stale"])):
        problems.append("无法处理的路径未放入 stale")
    report.add(
        "analyze-files",
        not problems,
        "; ".join(problems)
        if problems
        else f"units={len(result['units'])} stale={len(result['stale'])}",
    )


def _check_stream(
    report: Report,
    process: AnalyzerProcess,
    project_root: str | Path | None,
    roots: Sequence[Mapping[str, Any]] | None,
) -> None:
    batches: list[dict[str, Any]] = []
    try:
        final = process.analyze(
            analysis_id="conformance-stream",
            mode="all",
            roots=list(roots or ()),
            options={
                "projectRoot": str(Path(project_root).resolve())
                if project_root
                else os.getcwd()
            },
            stream=True,
            on_batch=batches.append,
        )
        if not isinstance(final, Mapping) or final.get("done") is not True:
            raise UnitError("流式最终响应缺少 done")
        seen_keys: set[str] = set()
        seen_groups: set[str] = set()
        unit_count = 0
        for batch in batches:
            normalized = validate_batch(
                batch,
                seen_keys=seen_keys,
                seen_group_ids=seen_groups,
            )
            unit_count += len(normalized["units"])
    except (AnalyzerError, UnitError) as error:
        report.add("analyze-stream", False, f"{getattr(error, 'code', 'E_ENGINE_SCHEMA')}: {error}")
        return
    problems: list[str] = []
    if not batches:
        problems.append("没有收到 analyze.batch 通知")
    seqs = [batch.get("seq") for batch in batches]
    if seqs != list(range(1, len(batches) + 1)):
        problems.append(f"batch seq 不连续：{seqs}")
    declared = final.get("count")
    if declared is not None and declared != unit_count:
        problems.append(f"count={declared} 与 batch 单位数 {unit_count} 不一致")
    report.add(
        "analyze-stream",
        not problems,
        "; ".join(problems) if problems else f"batches={len(batches)} units={unit_count}",
    )


def _check_rows(
    report: Report,
    process: AnalyzerProcess,
    groups: list[dict[str, Any]],
) -> None:
    if not groups:
        report.add("rows", True, "适配器没有提供 data 单元", skipped=True)
        return
    group = groups[0]
    try:
        raw = process.rows(
            [
                {"id": group["id"], "offset": 0, "limit": 2},
                {"id": "__missing__", "offset": 0, "limit": 2},
            ]
        )
    except AnalyzerError as error:
        report.add("rows", False, f"{error.code}: {error}")
        return
    problems: list[str] = []
    if not isinstance(raw, Mapping):
        problems.append("rows 响应不是对象")
        entries = {}
    else:
        entries = raw.get("groups", {})
        if not isinstance(entries, Mapping):
            problems.append("groups 不是对象")
            entries = {}
    entry = entries.get(group["id"]) if isinstance(entries, Mapping) else None
    if not isinstance(entry, Mapping):
        problems.append(f"缺少 group {group['id']}")
    else:
        rows = entry.get("rows")
        total = entry.get("total")
        if not isinstance(rows, list):
            problems.append("rows 不是数组")
        elif len(rows) > 2:
            problems.append(f"limit 未生效：{len(rows)} 行")
        if not isinstance(total, int) or total < len(rows or []):
            problems.append("total 非法")
        if group.get("rowCount") is not None and total != group["rowCount"]:
            problems.append(f"total={total} 与 rowCount={group['rowCount']} 不一致")
    missing = entries.get("__missing__") if isinstance(entries, Mapping) else None
    if not isinstance(missing, Mapping) or missing.get("total") != 0:
        problems.append("未知 group 未返回空结果")
    report.add(
        "rows",
        not problems,
        "; ".join(problems) if problems else f"group={group['id']}",
    )


def _check_validate(
    report: Report,
    process: AnalyzerProcess,
    hello: Any,
    fixture: Mapping[str, Any] | None,
) -> None:
    if "validate" not in hello.capabilities:
        report.add("validate", True, "适配器未声明 validate", skipped=True)
        return
    invalid = dict(
        fixture.get("invalid")
        if fixture
        else {"uri": "pkg/user_test.go", "text": "SYNTAX_ERROR"}
    )
    valid = dict(
        fixture.get("valid")
        if fixture
        else {"uri": "pkg/user_test.go", "text": "package user"}
    )
    expected_code = fixture.get("code") if fixture else None
    try:
        bad = process.validate([invalid])
        good = process.validate([valid])
        diagnostics = bad.get("diagnostics", []) if isinstance(bad, Mapping) else None
        clean = good.get("diagnostics", []) if isinstance(good, Mapping) else None
        if not isinstance(diagnostics, list):
            raise UnitError("validate.diagnostics 不是数组")
        for index, item in enumerate(diagnostics):
            validate_diagnostic(item, f"diagnostics[{index}]")
        if not isinstance(clean, list):
            raise UnitError("validate.diagnostics 不是数组")
    except (AnalyzerError, UnitError) as error:
        report.add("validate", False, f"{getattr(error, 'code', 'E_ENGINE_SCHEMA')}: {error}")
        return
    problems = []
    if not diagnostics:
        problems.append("语法错误未产生诊断")
    if clean:
        problems.append("合法文本产生了诊断")
    if expected_code and diagnostics and diagnostics[0].get("code") != expected_code:
        problems.append(f"诊断 code={diagnostics[0].get('code')}，期望 {expected_code}")
    report.add(
        "validate",
        not problems,
        "; ".join(problems) if problems else f"diagnostics={len(diagnostics)}",
    )


def _check_unknown_method(report: Report, process: AnalyzerProcess) -> None:
    try:
        process.request("conformance.unknown", {}, timeout=5)
    except AnalyzerProtocolError:
        report.add("unknown-method", True, "返回了 JSON-RPC 错误")
    except AnalyzerError as error:
        report.add("unknown-method", False, f"错误类型不符：{error.code}: {error}")
    else:
        report.add("unknown-method", False, "未知方法没有返回错误")


def _check_doctor(report: Report, process: AnalyzerProcess) -> None:
    try:
        result = process.doctor(timeout=5)
    except AnalyzerError as error:
        report.add("doctor", True, f"未实现 doctor：{error}", skipped=True)
        return
    checks = result.get("checks") if isinstance(result, Mapping) else None
    report.add(
        "doctor",
        isinstance(checks, list),
        "checks 不是数组" if not isinstance(checks, list) else f"checks={len(checks)}",
    )


def _check_shutdown(report: Report, process: AnalyzerProcess) -> None:
    try:
        result = process.request("shutdown", {}, timeout=5)
    except AnalyzerError as error:
        report.add("shutdown", False, f"{error.code}: {error}")
        return
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and process.alive:
        time.sleep(0.02)
    report.add(
        "shutdown",
        not process.alive,
        "响应 ok" if isinstance(result, Mapping) and result.get("ok") else "进程未在 5s 内退出",
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def load_profile(path: str | Path) -> dict[str, Any]:
    """Load a conformance profile (project + roots + validate fixture)."""
    profile_path = Path(path).resolve()
    try:
        data = json.loads(profile_path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ValueError(f"无法读取 profile：{error}") from error
    except json.JSONDecodeError as error:
        raise ValueError(f"profile 不是合法 JSON：{error}") from error
    if not isinstance(data, dict):
        raise TypeError("profile 必须是对象")
    project = data.get("project")
    if isinstance(project, str) and project:
        candidate = Path(project)
        if not candidate.is_absolute():
            candidate = profile_path.parent / candidate
        project = str(candidate.resolve())
    else:
        project = None
    roots = data.get("roots")
    if roots is not None and not isinstance(roots, list):
        raise ValueError("profile.roots 必须是数组")
    validate = data.get("validate")
    if validate is not None and not isinstance(validate, dict):
        raise ValueError("profile.validate 必须是对象")
    return {
        "project": project,
        "roots": roots,
        "validate": validate,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AutoTest analyzer conformance runner")
    parser.add_argument(
        "--adapter",
        help="adapter command line (default: bundled fake analyzer)",
    )
    parser.add_argument("--cwd", help="working directory for the adapter")
    parser.add_argument("--project", help="project root passed to analyze")
    parser.add_argument("--profile", help="JSON profile: project/roots/validate fixture")
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--json", action="store_true", help="print a JSON report")
    args = parser.parse_args(argv)

    profile: dict[str, Any] = {"project": None, "roots": None, "validate": None}
    if args.profile:
        try:
            profile = load_profile(args.profile)
        except (ValueError, TypeError) as error:
            print(str(error), file=sys.stderr)
            return 2
    command = shlex.split(args.adapter, posix=os.name != "nt") if args.adapter else None
    report = run_conformance(
        command,
        cwd=args.cwd,
        timeout=args.timeout,
        project_root=args.project or profile["project"],
        roots=profile["roots"],
        validate_fixture=profile["validate"],
    )
    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        for check in report.checks:
            status = "SKIP" if check.skipped else ("PASS" if check.ok else "FAIL")
            print(f"[{status}] {check.name}: {check.detail}")
        print(f"\n{'PASS' if report.ok else 'FAIL'} ({report.duration_ms} ms)")
    return 0 if report.ok else 1


if __name__ == "__main__":  # pragma: no cover - CLI
    raise SystemExit(main())
