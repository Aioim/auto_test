"""
全局 pytest 配置文件
适用于所有测试类型（API + E2E）
提供：
- 命令行选项（--env）
- 环境标记跳过逻辑
- 公共 YAML 数据驱动钩子
- 全局路径常量
"""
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
AVAILABLE_ENVS = sorted(
    p.stem for p in (PROJECT_ROOT / "environments").glob("*.yaml") if p.stem != "base"
) or ["beta"]


# ==================== 命令行选项 ====================
def pytest_addoption(parser):
    parser.addoption(
        "--env",
        action="store",
        default=os.getenv("ENV", "beta"),
        choices=AVAILABLE_ENVS,
        help=f"指定测试环境，可选: {', '.join(AVAILABLE_ENVS)}",
    )


def pytest_configure(config):
    """
    把 --env 真正写入配置系统。

    历史问题：--env 只用于标记跳过判断，从未回写到 settings，
    导致 `pytest --env prod` 实际仍加载 ENV 环境变量/YAML 里的配置。
    """
    env = config.getoption("--env", default=None)
    if env:
        # apply_overrides 内部已自动热重载，无需再手动 reload()
        settings.apply_overrides(f"env={env}")


def pytest_collection_modifyitems(config, items):
    """根据环境标记跳过测试"""
    current_env = config.getoption("--env")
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
            f"  要求: 测试函数参数名必须与YAML字段名完全一致"
        )

    # 警告未使用的字段，但以下划线开头的字段（如 _comment）视为注释字段，忽略警告
    unused_fields = {
        f for f in yaml_fields - set(param_names)
        if not f.startswith("_")
    }
    if unused_fields:
        logger.warning(f"[YAML数据] 以下YAML字段未被测试函数使用: {sorted(unused_fields)}")

    return param_names


def _mark_test_skip_due_to_no_cases(metafunc, reason: str = "No valid YAML test cases found") -> None:
    """
    标记测试为跳过，并仅为「未被任何 fixture 覆盖的参数」生成占位参数化。

    历史问题：原实现对所有 fixturenames 做 parametrize，会把 page / request
    等内置 fixture 一起覆盖成 None，引发难以定位的收集期错误。
    """
    metafunc.definition.add_marker(pytest.mark.skip(reason=reason))

    fixturenames = list(metafunc.fixturenames)
    if not fixturenames:
        return

    # _arg2fixturedefs 记录了已存在的 fixture，只在「无 fixture 定义」的参数上补占位
    known = set((getattr(metafunc, "_arg2fixturedefs", None) or {}).keys())
    uncovered = [name for name in fixturenames if name not in known]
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
        raise ValueError(
            f"非法的文件路径 (路径遍历尝试): '{file_name}'。"
            f"所有测试数据必须位于 {base_resolved} 内。"
        )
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
            f"  正确用法: @pytest.mark.yaml_data(file='xxx.yaml', group='yyy')"
        )
        return

    if "params" in marker.kwargs:
        _raise_usage_error(
            metafunc,
            "@pytest.mark.yaml_data 不再支持 'params' 参数\n"
            "  要求: 测试函数参数名必须与YAML字段名完全一致"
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
        logger.warning(f"YAML数据文件不存在，跳过测试: {abs_file_path}")
        _mark_test_skip_due_to_no_cases(metafunc, f"YAML file {file_name} not found")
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
        logger.warning(f"YAML中不存在用例组 '{group_name}'，可用组: {available}")
        _mark_test_skip_due_to_no_cases(metafunc, f"Group '{group_name}' not found")
        return

    cases = res[group_name]
    if isinstance(cases, dict):
        cases = [cases]
    if not cases:
        logger.warning(f"用例组 '{group_name}' 为空")
        _mark_test_skip_due_to_no_cases(metafunc, f"Group '{group_name}' has no cases")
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
            logger.warning(f"[YAML数据] 用例 {idx} 缺少字段 {missing}，已跳过")
            continue

        # 生成用例 ID
        case_id = (
            str(case.get("id", "")) or
            str(case.get("name", "")) or
            str(case.get("desc", "")) or
            f"{group_name}_{idx}"
        )
        case_id = re.sub(r'[^a-zA-Z0-9_]', '_', case_id)
        case_id = re.sub(r'_+', '_', case_id).strip('_')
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
        logger.warning(f"用例组 '{group_name}' 无有效用例")
        _mark_test_skip_due_to_no_cases(metafunc, "No valid cases after filtering")
        return

    metafunc.parametrize(
        ",".join(param_names),
        param_values,
        ids=param_ids,
        scope="function"
    )


def _raise_usage_error(metafunc, message: str) -> None:
    raise pytest.UsageError(
        f"[YAML数据错误] in {metafunc.definition.nodeid}\n{message}"
    )
