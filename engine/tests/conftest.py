"""
全局 pytest 配置文件
适用于所有测试类型（API + E2E）
提供：
- 命令行选项（--env）
- 环境标记跳过逻辑
- 公共 YAML 数据驱动钩子
- 全局路径常量
"""

import contextlib
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import pytest

from config import PROJECT_ROOT, settings
from data.yaml_cases_loader import InvalidYamlFormatError, load_yaml_file
from logger import logger

# ==================== 常量 ====================
TEST_DATA_DIR = Path(settings.get("test_data_dir") or (PROJECT_ROOT / "test_data/test_cases")).resolve()

# 可用环境列表：从 environments/*.yaml 自动发现，避免硬编码与目录不同步
AVAILABLE_ENVS = sorted(p.stem for p in (PROJECT_ROOT / "environments").glob("*.yaml") if p.stem != "base") or ["beta"]

# pytest 保留/内置参数名：由框架注入，不能出现在 parametrize 里
# （对 'request' 做 parametrize 会直接抛 "'request' is a reserved name"）。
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

# ==================== 环境限制（environments/*.yaml 的 restrictions 段） ====================
_BLOCKED_MARKERS = (
    ("allow_ui_tests", "e2e", "UI/e2e"),
    ("allow_api_tests", "api", "API"),
)


def _restriction_violations(items, restrictions: dict[str, Any]) -> list[str]:
    """返回被 restrictions 拦截的用例说明（纯函数，便于单测）。

    生产环境写 ``allow_ui_tests: false`` 时，旧实现完全没人读，
    ``pytest --env prod tests/e2e`` 照跑。这里直接让收集失败（退出码 4），
    而不是用 skip 静默变绿。
    """
    violations: list[str] = []
    if not restrictions:
        return violations
    for key, marker_name, label in _BLOCKED_MARKERS:
        if restrictions.get(key) is not False:
            continue
        for item in items:
            if item.get_closest_marker(marker_name) is not None:
                violations.append(f"{item.nodeid}: 当前环境限制 {label} 测试（restrictions.{key}=false）")
    return violations


# ==================== Playwright 会话（全局唯一） ====================
@pytest.fixture(scope="session")
def playwright():
    """全项目共用一个 ``sync_playwright`` 会话。

    同一个线程里嵌套两个 ``sync_playwright()`` 会抛
    "It looks like you are using Playwright Sync API inside the asyncio loop"
    之类的错误。e2e 与 test_base_page 都需要浏览器，因此放在根 conftest
    统一提供（e2e 的 browser fixture 直接复用它）。
    """
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        yield p


# ==================== 命令行选项 ====================
def pytest_addoption(parser):
    parser.addoption(
        "--env",
        action="store",
        # 默认 None：否则 argparse 的 "beta" 会经 apply_overrides 压过
        # AUTOTEST_ENV / .env 里的 ENV，README 宣传的环境切换实际失效。
        default=None,
        choices=AVAILABLE_ENVS,
        help=f"指定测试环境（默认取 AUTOTEST_ENV/.env/ENV，再回退 beta），可选: {', '.join(AVAILABLE_ENVS)}",
    )


# ==================== Allure 配置（统一由 settings.allure 驱动） ====================
# 历史问题：pyproject 里写死了 `--alluredir=./output/allure-results`，
# settings.allure.* 一个字段都没人读；EnvLoader 为 CI 设置的
# AUTOTEST_ALLURE__RESULTS_DIR 因此被静默忽略，报告落在错误目录。
_ALLURE_SEVERITIES = frozenset({"blocker", "critical", "normal", "minor", "trivial"})


def _to_project_path(value: str | os.PathLike[str]) -> Path:
    """配置里的相对路径一律按项目根解析（与 settings 的路径约定一致）"""
    path = Path(str(value)).expanduser()
    return path if path.is_absolute() else (PROJECT_ROOT / path).resolve()


def allure_results_dir() -> Path:
    """当前环境生效的 Allure 结果目录"""
    return _to_project_path(settings.allure.results_dir)


def _configure_allure(config) -> None:
    """把 settings.allure 落到 pytest / allure-pytest 上。

    * ``results_dir``：若命令行没有显式 ``--alluredir``，用它作为默认输出目录
    * ``auto_clean``：控制是否在运行前清理旧结果（复用 allure 的 --clean-alluredir）
    * ``default_severity``：见 ``_apply_default_severity``
    """
    # 命令行显式指定时以命令行为准（CI 里偶尔会临时改目录）
    cli_dir = getattr(config.option, "allure_report_dir", None)
    if not cli_dir:
        target = allure_results_dir()
        config.option.allure_report_dir = str(target)

    # 只有 allure-pytest 已安装时才存在这两个 option
    if hasattr(config.option, "clean_alluredir") and settings.allure.auto_clean:
        config.option.clean_alluredir = True


def _apply_default_severity(items) -> None:
    """给未显式声明 severity 的用例补上 settings.allure.default_severity。

    allure 的 severity 靠 ``allure_label`` 标记传递，因此这里只在"没有该
    标记"时补一个默认值，不会覆盖 ``@allure.severity(...)`` 的显式声明。
    """
    severity = str(settings.allure.default_severity or "").strip().lower()
    if severity not in _ALLURE_SEVERITIES:
        return
    for item in items:
        already = any(
            marker.kwargs.get("label_type") == "severity" for marker in item.iter_markers(name="allure_label")
        )
        if not already:
            item.add_marker(pytest.mark.allure_label(severity, label_type="severity"))


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    """把 --env 真正写入配置系统，并按生效配置准备 Allure 目录。

    必须 tryfirst：allure-pytest 自己的 ``pytest_configure`` 会读取
    ``config.option.allure_report_dir`` 并据此注册 listener，晚于它设置
    就完全不生效（之前 --alluredir 写死在 addopts 里也是同样的"只能碰运气"）。

    历史问题：--env 只用于标记跳过判断，从未回写到 settings，
    导致 `pytest --env prod` 实际仍加载 ENV 环境变量/YAML 里的配置。
    """
    env = config.getoption("--env", default=None)
    if env:
        # apply_overrides 内部已自动热重载，无需再手动 reload()
        settings.apply_overrides(f"env={env}")

    with contextlib.suppress(Exception):
        _configure_allure(config)


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    """根据环境标记跳过测试，并补全 Allure 默认严重级别。

    ``trylast=True`` 很关键：pytest 的 ``deselect_by_keyword`` /
    ``deselect_by_mark`` 也在本 hook 内执行，且默认顺序早于 trylast。
    只有等 ``-m/-k/--deselect`` 过滤完，restrictions 才不会误杀已被排除的
    e2e（此前 ``pytest --env prod -m "not e2e"`` 会直接 exit 4）。
    """
    with contextlib.suppress(Exception):
        _apply_default_severity(items)

    # ``--collect-only`` 只是列举用例（sidecar 的语义 worker 就是这么扫描 tests 的），
    # 不执行任何东西，不该被"生产环境禁止跑 UI/API 测试"的门禁拦下——
    # 否则桌面端的 cases 索引在 prod 配置下直接整页空白。
    if config.getoption("collectonly", default=False):
        return

    # 环境限制优先：生产环境禁用 UI/API 测试时直接让收集失败
    restrictions = settings.get("restrictions") or {}
    violations = _restriction_violations(items, restrictions)
    if violations:
        detail = "\n  ".join(violations[:10])
        more = f"\n  ... 共 {len(violations)} 条" if len(violations) > 10 else ""
        raise pytest.UsageError(f"restrictions 禁止在当前环境运行这些用例：\n  {detail}{more}")

    # 以「实际生效的环境」为准：--env 未显式传时是 settings.env
    # （来自 AUTOTEST_ENV / .env / 默认 beta），而不是 argparse 的默认值。
    current_env = settings.env
    for item in items:
        env_marker = item.get_closest_marker("env")
        if env_marker:
            allowed_envs = env_marker.args
            if not allowed_envs:
                continue
            # 处理 @pytest.mark.env(["alpha", "beta"]) 这种写法
            if len(allowed_envs) == 1 and isinstance(allowed_envs[0], (list, tuple)):
                allowed_envs = allowed_envs[0]
            if current_env not in allowed_envs:
                reason = f"测试仅允许在环境 {allowed_envs} 中运行，当前环境为 {current_env}"
                item.add_marker(pytest.mark.skip(reason=reason))


# ==================== YAML 数据驱动公共钩子 ====================
@lru_cache(maxsize=128)
def _cached_load_yaml(file_path_str: str) -> dict[str, list[dict[str, Any]]]:
    # 规范化路径后再缓存，避免符号链接/相对路径导致的重复加载
    file_path = Path(file_path_str).resolve()
    if not file_path.exists():
        raise FileNotFoundError(f"YAML文件不存在: {file_path}")
    return load_yaml_file(file_path)


def _extract_yaml_param_names(metafunc, first_case: dict[str, Any]) -> list[str]:
    """提取测试函数参数名与 YAML 字段的交集，并过滤掉下划线开头的内部字段"""
    yaml_fields = set(first_case.keys()) if first_case else set()
    param_names = [p for p in metafunc.fixturenames if p in yaml_fields]

    if not param_names and yaml_fields:
        all_params = set(metafunc.fixturenames)
        _raise_usage_error(
            metafunc,
            f"测试函数参数与YAML字段无匹配\n"
            f"  YAML字段: {sorted(yaml_fields)}\n"
            f"  测试参数: {sorted(all_params)}\n"
            f"  要求: 测试函数参数名必须与YAML字段名完全一致",
        )

    # 警告未使用的字段，但以下划线开头的字段（如 _comment）视为注释字段，忽略警告
    unused_fields = {f for f in yaml_fields - set(param_names) if not f.startswith("_")}
    if unused_fields:
        logger.warning(f"[YAML数据] 以下YAML字段未被测试函数使用: {sorted(unused_fields)}")

    return param_names


def _mark_test_skip_due_to_no_cases(metafunc, reason: str = "No valid YAML test cases found") -> None:
    """
    标记测试为跳过，并仅为「未被任何 fixture 覆盖的参数」生成占位参数化。

    历史问题：原实现对所有 fixturenames 做 parametrize，会把 page / request
    等内置 fixture 一起覆盖成 None，引发难以定位的收集期错误。
    现在额外排除 pytest 保留参数名（`request` 等根本不允许被 parametrize）。
    """
    metafunc.definition.add_marker(pytest.mark.skip(reason=reason))

    fixturenames = list(metafunc.fixturenames)
    if not fixturenames:
        return

    # _arg2fixturedefs 记录了已存在的 fixture，只在「无 fixture 定义」的参数上补占位
    known = set((getattr(metafunc, "_arg2fixturedefs", None) or {}).keys())
    uncovered = [name for name in fixturenames if name not in known and name not in _RESERVED_PARAM_NAMES]
    if uncovered:
        metafunc.parametrize(
            ",".join(uncovered),
            [tuple(None for _ in uncovered)],
        )


def _check_path_traversal(base_dir: Path, file_name: str) -> Path:
    """
    检查文件路径是否在允许的基础目录内，防止路径遍历攻击。

    使用 Path.is_relative_to 做语义比较，而非字符串前缀比较
    （字符串比较下 /data/cases_evil 会被误判为在 /data/cases 内）。
    """
    base_resolved = base_dir.resolve()
    target_path = (base_resolved / file_name).resolve()

    if not target_path.is_relative_to(base_resolved):
        raise ValueError(f"非法的文件路径 (路径遍历尝试): '{file_name}'。所有测试数据必须位于 {base_resolved} 内。")
    return target_path


def pytest_generate_tests(metafunc):
    """公共 YAML 数据驱动参数化钩子（所有测试类型共用）"""
    marker = metafunc.definition.get_closest_marker("yaml_data")
    if marker is None:
        return

    try:
        file_name = marker.kwargs["file"]
        group_name = marker.kwargs["group"]
    except KeyError as e:
        _raise_usage_error(
            metafunc,
            f"@pytest.mark.yaml_data 缺少必需参数 {e}\n"
            f"  正确用法: @pytest.mark.yaml_data(file='xxx.yaml', group='yyy')",
        )
        return

    if "params" in marker.kwargs:
        _raise_usage_error(
            metafunc, "@pytest.mark.yaml_data 不再支持 'params' 参数\n  要求: 测试函数参数名必须与YAML字段名完全一致"
        )
        return

    # 路径遍历防护 + 规范化
    try:
        abs_file_path = _check_path_traversal(TEST_DATA_DIR, file_name)
    except ValueError as e:
        _raise_usage_error(metafunc, str(e))
        return

    logger.debug(f"Loading YAML file: {abs_file_path}")

    if not abs_file_path.exists():
        _raise_usage_error(metafunc, f"YAML 数据文件不存在: {abs_file_path}（请检查 marker 的 file=...）")
        return

    try:
        res = _cached_load_yaml(str(abs_file_path))
    except InvalidYamlFormatError as e:
        _raise_usage_error(metafunc, f"YAML数据格式验证失败:\n{e}")
        return
    except Exception as e:
        logger.warning(f"加载YAML数据异常: {type(e).__name__}: {e}")
        _mark_test_skip_due_to_no_cases(metafunc, f"YAML loading error: {e}")
        return

    if group_name not in res:
        available = list(res.keys())
        _raise_usage_error(
            metafunc,
            f"YAML 中不存在用例组 '{group_name}'，可用组: {available}（请检查 marker 的 group=...）",
        )
        return

    cases = res[group_name]
    if isinstance(cases, dict):
        cases = [cases]
    if not cases:
        _raise_usage_error(metafunc, f"用例组 '{group_name}' 为空（不允许空组）")
        return

    param_names = _extract_yaml_param_names(metafunc, cases[0])
    if not param_names:
        logger.warning("无法提取有效参数名")
        _mark_test_skip_due_to_no_cases(metafunc, "No matching parameter names")
        return

    param_values: list[tuple[Any, ...]] = []
    param_ids: list[str] = []
    used_ids = set()

    for idx, case in enumerate(cases):
        if not isinstance(case, dict):
            continue

        missing = [p for p in param_names if p not in case]
        if missing:
            _raise_usage_error(
                metafunc,
                f"用例 {idx}（{case.get('desc') or case.get('name') or case.get('id') or '无描述'}）"
                f"缺少字段 {missing}；同一组内所有用例必须字段一致",
            )
            return

        # 生成用例 ID
        case_id = (
            str(case.get("id", "")) or str(case.get("name", "")) or str(case.get("desc", "")) or f"{group_name}_{idx}"
        )
        case_id = re.sub(r"[^a-zA-Z0-9_]", "_", case_id)
        case_id = re.sub(r"_+", "_", case_id).strip("_")
        if not case_id or not case_id[0].isalpha():
            case_id = f"{group_name}_{idx}"
        if case_id in used_ids:
            suffix = 2
            while f"{case_id}_{suffix}" in used_ids:
                suffix += 1
            case_id = f"{case_id}_{suffix}"
        used_ids.add(case_id)
        if len(case_id) > 100:
            case_id = case_id[:97] + "..."

        values = tuple(case[p] for p in param_names)
        param_values.append(values)
        param_ids.append(case_id)

    if not param_values:
        _raise_usage_error(metafunc, f"用例组 '{group_name}' 无有效用例（全部被过滤）")
        return

    metafunc.parametrize(",".join(param_names), param_values, ids=param_ids, scope="function")


def _raise_usage_error(metafunc, message: str) -> None:
    raise pytest.UsageError(f"[YAML数据错误] in {metafunc.definition.nodeid}\n{message}")
