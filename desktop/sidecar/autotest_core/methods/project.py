"""Project methods."""

from __future__ import annotations

from typing import Any

from ..params import Params
from ..registry import ParamDoc, Registry
from ..services import project as project_service


def register(registry: Registry) -> None:
    registry.method(
        "project.open",
        summary="打开 v2 项目：pytest 项目自动绑定内置引擎并生成项目文件；也可显式指定引擎",
        positional=("path",),
        params=(
            ParamDoc("path", "string", True, "项目根目录"),
            ParamDoc("save", "boolean", False, "是否写入最近项目", True),
            ParamDoc("engineId", "string", False, "显式指定引擎 id（覆盖项目配置与自动识别）"),
        ),
    )(_open)

    registry.method(
        "project.config.set",
        summary="保存项目配置（引擎 + 根 + 解释器）并重新生成 .autotest/autotest.project.yaml",
        params=(
            ParamDoc("path", "string", False, "项目根；缺省为当前项目"),
            ParamDoc("engineId", "string", False, "要绑定的引擎 id；留空表示不绑定"),
            ParamDoc(
                "python",
                "string",
                False,
                "解释器绝对路径；省略表示保留原值，空字符串表示恢复自动选择",
            ),
            ParamDoc(
                "roots",
                "array",
                False,
                "根清单 [{id, kind, path}]，kind ∈ code/testCase/testData，path 为项目相对路径",
            ),
        ),
    )(_config_set)

    registry.method(
        "project.python.detect",
        summary="探测可用 Python 解释器（显式动作：会启动短进程，返回版本与 pytest）",
        params=(ParamDoc("path", "string", False, "项目根；缺省为当前项目"),),
    )(_python_detect)

    registry.method(
        "project.python.repair",
        summary="修复运行环境：选一个能启动且带 pytest 的解释器并保存到项目配置",
        params=(
            ParamDoc("path", "string", False, "项目根；缺省为当前项目"),
            ParamDoc(
                "install",
                "boolean",
                False,
                "候选解释器都缺 pytest 时，是否用 pip 安装到最终选中的解释器",
                True,
            ),
        ),
    )(_python_repair)

    registry.method(
        "project.info",
        summary="当前项目、项目配置、引擎绑定与注册表状态",
    )(_info)

    registry.method(
        "project.scan",
        summary="扫描一个目录，给出用例 / 数据 / 代码根的建议（只读，不写配置）",
        params=(
            ParamDoc("path", "string", True, "待扫描的绝对目录"),
            ParamDoc(
                "engineId",
                "string",
                False,
                "用该引擎的 testPatterns / dataPatterns 匹配；缺省用通用多语言模式",
            ),
        ),
    )(_scan)

    registry.method(
        "project.paths",
        summary="批量检查项目相对路径是否存在（添加项目时当场校验）",
        params=(
            ParamDoc("path", "string", True, "项目根（绝对路径）"),
            ParamDoc("paths", "array", True, "待检查的项目相对路径数组"),
        ),
    )(_paths)

    registry.method(
        "project.roots",
        summary="当前项目的根（读写边界）",
    )(_roots)

    registry.method(
        "project.validate",
        summary="校验项目配置、引擎、工具链与根",
        positional=("path",),
        params=(ParamDoc("path", "string", False, "待校验项目；缺省为当前项目"),),
    )(_validate)

    registry.method(
        "project.close",
        summary="关闭当前项目并清空 current 状态",
    )(_close)

    registry.method(
        "project.recent",
        summary="最近打开的项目列表",
    )(_recent)


def _open(context: Any, params: Params) -> dict[str, Any]:
    raw_path = params.as_str("path", required=True)
    assert raw_path is not None
    save = params.as_bool("save", default=True)
    project = project_service.open_project(
        context,
        raw_path,
        save=bool(save),
        engine_id=params.as_str("engineId", default=None),
    )
    payload = project.to_dict()
    return {"schemaVersion": payload["schemaVersion"], "project": payload}


def _config_set(context: Any, params: Params) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "raw_path": params.as_str("path", default=None),
        "engine_id": params.as_str("engineId", default=None),
        "roots": params.as_list("roots", default=None),
    }
    if params.has("python"):
        # ``null`` and ``""`` both mean "back to automatic resolution".
        kwargs["python"] = params.as_str("python", default="", allow_empty=True) or ""
    result = project_service.save_project_config(context, **kwargs)
    return {"schemaVersion": result["schemaVersion"], **result}


def _python_detect(context: Any, params: Params) -> dict[str, Any]:
    return project_service.detect_project_python(
        context,
        raw_path=params.as_str("path", default=None),
    )


def _python_repair(context: Any, params: Params) -> dict[str, Any]:
    return project_service.repair_project_toolchain(
        context,
        raw_path=params.as_str("path", default=None),
        install=bool(params.as_bool("install", default=False)),
    )


def _scan(context: Any, params: Params) -> dict[str, Any]:
    return project_service.scan_project(
        context,
        raw_path=params.as_str("path", required=True),
        engine_id=params.as_str("engineId", default=None),
    )


def _paths(context: Any, params: Params) -> dict[str, Any]:
    return project_service.check_project_paths(
        context,
        raw_path=params.as_str("path", required=True),
        paths=params.as_list("paths", default=None),
    )


def _info(context: Any, params: Params) -> dict[str, Any]:
    project = context.project.to_dict() if context.project is not None else None
    return {
        "schemaVersion": project["schemaVersion"] if project is not None else 2,
        "project": project,
        "config": project_service.describe_project_config(context),
        "engine": context.engine_summary(),
        "registry": {
            "schemaVersion": 2,
            "path": str(context.registry_v2.path),
            "engines": [entry.describe() for entry in context.registry_v2.list()],
        },
        "state": context.state.describe(),
    }


def _roots(context: Any, params: Params) -> dict[str, Any]:
    project = context.project
    if project is None:
        return {"schemaVersion": 2, "roots": []}
    return {
        "schemaVersion": project.to_dict()["schemaVersion"],
        "projectRoot": str(project.root),
        "roots": [rule.describe() for rule in project.policy.rules()],
    }


def _validate(context: Any, params: Params) -> dict[str, Any]:
    raw_path = params.as_str("path", default=None)
    return project_service.validate_project(context, raw_path)


def _close(context: Any, params: Params) -> dict[str, Any]:
    project_service.close_project(context)
    return {"ok": True}


def _recent(context: Any, params: Params) -> dict[str, Any]:
    return {
        "recent": context.state.recent(),
        "current": context.state.current_path(),
    }


__all__ = ["register"]
