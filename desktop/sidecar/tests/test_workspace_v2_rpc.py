"""v2 project open + workspace RPC: no engine, capabilities, projections."""

from __future__ import annotations

from pathlib import Path

import pytest
from autotest_core.errors import PROJECT_INVALID, RpcError
from autotest_core.methods import build_registry
from autotest_core.services import project as project_service
from autotest_core.services.project import open_project

from tests.helpers import make_context, new_temp_dir, write_project_file

PROJECT_V2 = """
schemaVersion: 2
roots:
  - { id: "cases", kind: "testCase", path: "tests" }
  - { id: "src", kind: "code", path: "src" }
"""

PROJECT_V2_ENGINE = """
schemaVersion: 2
engine: { id: "ws-engine" }
roots:
  - { id: "cases", kind: "testCase", path: "tests" }
"""

ENGINE_V2 = """
schemaVersion: 2
id: "ws-engine"
name: "WS engine"
version: "1.0.0"
kind: "project"
protocol: "2.1"
language: { id: "go", extensions: [".go"] }
runtime:
  kind: "go"
  tools:
    - { name: "python", probe: ["python", "--version"] }
execution: { mode: "command", argv: ["go", "test"] }
analysis:
  adapter: { command: ["analyzer"] }
  provides: ["cases"]
"""

CASE_UNIT = {
    "kind": "case",
    "uri": "tests/user_test.go",
    "version": "v1",
    "inputs": ["tests/user_test.go"],
    "payload": {
        "cases": [
            {
                "key": "tests/user.TestA",
                "title": "TestA",
                "locator": {"uri": "tests/user_test.go", "line": 4},
                "resultKeys": ["junit:tests/user#TestA"],
                "runTarget": "tests/user.TestA",
                "traits": {"suite": ["tests/user"]},
            }
        ]
    },
}


def make_project(files: dict[str, str]) -> tuple:
    root = new_temp_dir() / "project"
    root.mkdir()
    for name, text in files.items():
        if name == "autotest.project.yaml":
            # The descriptor is generated under .autotest/, never at the root.
            write_project_file(root, text)
            continue
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    context = make_context(new_temp_dir())
    return root, context


def test_open_v2_project_without_engine() -> None:
    root, context = make_project({"autotest.project.yaml": PROJECT_V2})
    project = open_project(context, str(root))
    assert project.v2 is not None
    assert project.to_dict()["schemaVersion"] == 2
    assert project.to_dict()["projectFileV2"]["engine"] is None
    assert context.workspace_v2 is not None

    registry = build_registry()
    opened = registry.invoke("workspace.open", context, {})
    assert opened["available"] == {
        "cases": False,
        "data": False,
        "run": False,
        "edit": False,
    }
    assert opened["schemaVersion"] == 2
    assert opened["workspaceId"] == f"v2:{root.resolve()}"
    assert opened["projectRoot"] == str(root.resolve())
    assert opened["engineRoot"] == ""
    assert opened["engine"] is None
    assert opened["trust"] is None
    assert opened["watching"] is False
    assert [item["id"] for item in opened["roots"]] == ["cases", "src"]
    assert opened["version"] == {"cases": "v0", "data": "v0"}
    assert opened["workspaceVersion"] == "cases:v0-data:v0"
    for legacy in ("providers", "built", "complete", "builds", "phase", "generatedAt"):
        assert legacy not in opened

    projection = registry.invoke("workspace.get", context, {"kind": "cases"})
    assert projection["available"] is False
    assert projection["units"] == []
    status = registry.invoke("workspace.status", context, {})
    assert status["mode"] == "v2"

    with pytest.raises(RpcError) as excinfo:
        registry.invoke("workspace.unit", context, {"uri": "missing.go"})
    assert excinfo.value.data["code"] == "E_NOT_FOUND"


def test_open_v2_project_with_local_engine_and_projection() -> None:
    root, context = make_project(
        {
            "autotest.project.yaml": PROJECT_V2_ENGINE,
            "autotest.engine.yaml": ENGINE_V2,
        }
    )
    project = open_project(context, str(root))
    assert project.v2 is not None
    assert context.workspace_v2 is not None

    registry = build_registry()
    opened = registry.invoke("workspace.open", context, {})
    assert opened["schemaVersion"] == 2
    assert opened["available"]["cases"] is True
    assert opened["available"]["data"] is False
    assert opened["engine"]["id"] == "ws-engine"
    assert opened["engine"]["root"] == str(root.resolve())
    assert opened["engineRoot"] == str(root.resolve())
    assert opened["workspaceId"] == f"v2:{root.resolve()}"
    assert opened["projectRoot"] == str(root.resolve())
    assert opened["workspaceVersion"] == "cases:v0-data:v0"
    assert [item["id"] for item in opened["roots"]] == ["cases"]
    assert set(opened["roots"][0]) == {"id", "kind", "path"}
    assert opened["trust"]["ok"] is False
    for legacy in ("providers", "built", "complete", "builds", "phase", "generatedAt"):
        assert legacy not in opened

    context.workspace_v2.apply([CASE_UNIT])
    projection = registry.invoke("workspace.get", context, {"kind": "cases"})
    assert projection["available"] is True
    case = projection["units"][0]["payload"]["cases"][0]
    assert case["key"] == "tests/user.TestA"
    assert "resultKeys" not in case

    detail = registry.invoke("workspace.unit", context, {"uri": "tests/user_test.go"})
    assert detail["payload"]["cases"][0]["runTarget"] == "tests/user.TestA"

    versions = {
        "cases": projection["version"],
        "data": context.workspace_v2.index.version("data"),
    }
    delta = registry.invoke("workspace.delta", context, {"since": versions})
    assert delta["changed"] == {}
    assert delta["reason"] == "sync"
    assert delta["workspaceId"] == f"v2:{root.resolve()}"
    assert delta["versions"]["cases"] == projection["version"]
    assert set(delta["versions"]) == {"cases", "data"}
    assert set(delta) == {
        "workspaceId",
        "workspaceVersion",
        "ts",
        "reason",
        "versions",
        "changed",
    }
    assert "kinds" not in delta

    partial = registry.invoke(
        "workspace.delta", context, {"since": {"cases": projection["version"]}}
    )
    assert partial["changed"] == {"data": True}

    full = registry.invoke("workspace.delta", context, {"since": {}})
    assert full["changed"] == {"cases": True, "data": True}

    refreshed = registry.invoke("workspace.refresh", context, {})
    assert set(refreshed) == {
        "workspaceId",
        "workspaceVersion",
        "ts",
        "reason",
        "versions",
        "changed",
    }
    assert refreshed["reason"] == "refresh"
    assert set(refreshed["versions"]) == {"cases", "data"}
    assert refreshed["changed"] == {"cases": True, "data": True}

    # 只点宿主侧域（git/runs）不重建任何分析域：空选择在 service 里意味着
    # “全部”，所以这种请求必须被拦在 refresh 之外。
    host_only = registry.invoke("workspace.refresh", context, {"kinds": ["git"]})
    assert host_only["changed"] == {}
    assert host_only["reason"] == "refresh"
    assert host_only["versions"] == refreshed["versions"]

    # 空列表仍按“全部”处理（历史语义）。
    empty = registry.invoke("workspace.refresh", context, {"kinds": []})
    assert empty["changed"] == {"cases": True, "data": True}

    # 行数据只有一个入口（``workspace.data.rows``）；旧的裸 ``workspace.rows``
    # 已被删除，避免两个同名近似方法返回不同形状。
    with pytest.raises(RpcError) as excinfo:
        registry.invoke("workspace.rows", context, {"ids": ["x"]})
    assert excinfo.value.code == -32601


def test_workspace_cases_and_data_methods_are_gone() -> None:
    registry = build_registry()
    names = registry.names()
    assert "workspace.cases" not in names
    assert "workspace.data" not in names
    for removed in ("workspace.cases", "workspace.data"):
        with pytest.raises(RpcError) as excinfo:
            registry.get(removed)
        assert excinfo.value.code == -32601


def test_workspace_runs_uses_run_service_index(monkeypatch: pytest.MonkeyPatch) -> None:
    root, context = make_project({"autotest.project.yaml": PROJECT_V2})
    open_project(context, str(root))
    calls: dict[str, object] = {}

    def fake_index(limit: int = 50, since: str | None = None) -> dict:
        calls["limit"] = limit
        calls["since"] = since
        return {"version": "runs-0-empty", "index": {"runs": []}}

    monkeypatch.setattr(context.runs_v2, "index", fake_index)
    registry = build_registry()

    result = registry.invoke(
        "workspace.runs", context, {"since": "runs-1-x", "limit": 7}
    )
    assert result["version"] == "runs-0-empty"
    assert calls == {"limit": 7, "since": "runs-1-x"}

    registry.invoke("workspace.runs", context, {})
    assert calls == {"limit": 50, "since": None}

    with pytest.raises(RpcError) as excinfo:
        registry.invoke("workspace.runs", context, {"limit": 0})
    assert excinfo.value.code == -32602




def test_projection_dedupes_keys_per_file() -> None:
    root, context = make_project(
        {
            "autotest.project.yaml": PROJECT_V2_ENGINE,
            "autotest.engine.yaml": ENGINE_V2,
        }
    )
    open_project(context, str(root))
    unit = {
        "kind": "case",
        "uri": "tests/user_test.go",
        "version": "v1",
        "inputs": ["tests/user_test.go"],
        "payload": {
            "cases": [
                {
                    "key": "tests/user.TestA",
                    "title": "TestA",
                    "locator": {"uri": "tests/user_test.go", "line": 4},
                },
                {
                    "key": "tests/user.TestB",
                    "title": "创建用户",
                    "locator": {"uri": "tests/user_test.go", "line": 9},
                    "traits": {"tags": ["smoke"]},
                },
            ]
        },
    }
    context.workspace_v2.apply([unit])
    registry = build_registry()
    slim = registry.invoke("workspace.get", context, {"kind": "cases"})["units"][0]
    assert slim["keyPrefix"] == "tests/user."
    first, second = slim["payload"]["cases"]
    assert first == {"key": "TestA", "line": 4}
    assert second == {"key": "TestB", "title": "创建用户", "line": 9, "tags": ["smoke"]}

    detail = registry.invoke("workspace.unit", context, {"uri": "tests/user_test.go"})
    assert [case["key"] for case in detail["payload"]["cases"]] == [
        "tests/user.TestA",
        "tests/user.TestB",
    ]


def test_project_config_set_generates_descriptor() -> None:
    root = new_temp_dir() / "new-project"
    (root / "tests").mkdir(parents=True)
    (root / "qa-data").mkdir()
    context = make_context(new_temp_dir())
    result = build_registry().invoke(
        "project.config.set",
        context,
        {
            "path": str(root),
            "roots": [
                {"id": "cases", "kind": "testCase", "path": "tests"},
                {"id": "data", "kind": "testData", "path": "qa-data"},
            ],
        },
    )
    descriptor = root / ".autotest" / "autotest.project.yaml"
    assert descriptor.is_file()
    assert Path(result["path"]) == descriptor
    assert result["relative"] == ".autotest/autotest.project.yaml"
    assert result["config"]["file"]["exists"] is True
    assert result["config"]["configured"] is True
    text = descriptor.read_text(encoding="utf-8")
    assert "schemaVersion: 2" in text
    assert "qa-data" in text  # 根按用户配置生成，不按引擎约定目录猜测

    project = open_project(context, str(root))
    assert project.v2 is not None
    assert project.v2.engine_id is None
    assert [rule.id for rule in project.roots] == ["cases", "data"]
    context.close()


def test_project_config_set_rejects_invalid_roots() -> None:
    root = new_temp_dir() / "bad-project"
    root.mkdir()
    context = make_context(new_temp_dir())
    with pytest.raises(RpcError) as excinfo:
        build_registry().invoke(
            "project.config.set",
            context,
            {
                "path": str(root),
                "roots": [{"id": "cases", "kind": "testCase", "path": "../outside"}],
            },
        )
    assert excinfo.value.data["code"] == "E_PROJECT_INVALID"
    assert not (root / ".autotest" / "autotest.project.yaml").exists()
    assert context.project_configs.get(root) is None
    context.close()


def test_project_config_set_rejects_unknown_engine() -> None:
    root = new_temp_dir() / "engine-project"
    root.mkdir()
    context = make_context(new_temp_dir())
    with pytest.raises(RpcError) as excinfo:
        build_registry().invoke(
            "project.config.set",
            context,
            {"path": str(root), "engineId": "no-such-engine", "roots": []},
        )
    assert excinfo.value.data["code"] == "E_ENGINE_NOT_FOUND"
    context.close()


def test_descriptor_is_regenerated_from_config_on_open() -> None:
    root = new_temp_dir() / "project"
    root.mkdir()
    (root / "tests").mkdir()
    context = make_context(new_temp_dir())
    registry = build_registry()
    registry.invoke(
        "project.config.set",
        context,
        {
            "path": str(root),
            "roots": [{"id": "cases", "kind": "testCase", "path": "tests"}],
        },
    )
    descriptor = root / ".autotest" / "autotest.project.yaml"
    descriptor.unlink()
    open_project(context, str(root))
    assert descriptor.is_file()
    context.close()


def test_existing_descriptor_is_adopted_as_config() -> None:
    """A project that ships a descriptor (fresh clone) becomes configurable."""
    root, context = make_project({"autotest.project.yaml": PROJECT_V2})
    open_project(context, str(root))
    config = context.project_configs.get(root)
    assert config is not None
    assert [root_item.id for root_item in config.roots] == ["cases", "src"]
    context.close()


def test_root_descriptor_is_ignored_and_reported() -> None:
    root = new_temp_dir() / "legacy-project"
    root.mkdir()
    (root / "tests").mkdir()
    (root / "autotest.project.yaml").write_text(PROJECT_V2, encoding="utf-8")
    context = make_context(new_temp_dir())
    project = open_project(context, str(root))
    assert project.v2 is None  # 旧位置不再读取
    assert any("已不再读取" in warning for warning in project.warnings)
    validation = build_registry().invoke("project.validate", context, {})
    checks = {item["name"]: item for item in validation["checks"]}
    assert checks["legacyProjectFile"]["status"] == "warn"
    assert checks["projectFile"]["status"] == "warn"
    context.close()


def test_v1_project_file_fails_with_schema_v2_required() -> None:
    root, context = make_project(
        {
            "autotest.project.yaml": (
                'schemaVersion: 1\nengine: { id: "builtin-pytest" }\n'
                "roots:\n  - { id: cases, kind: testCase, path: tests }\n"
            )
        }
    )
    with pytest.raises(RpcError) as excinfo:
        open_project(context, str(root))
    error = excinfo.value
    assert error.code == PROJECT_INVALID
    assert error.message == "SCHEMA_V2_REQUIRED"
    data = error.data
    assert data["code"] == "E_SCHEMA_V2_REQUIRED"
    assert data["stage"] == "project"
    assert "请用配置重新生成" in data["message"]
    assert Path(data["path"]) == (root / ".autotest" / "autotest.project.yaml").resolve()
    assert context.workspace_v2 is None
    assert context.project is None


def test_open_directory_without_project_file_is_l0() -> None:
    root, context = make_project({"tests/.keep": ""})
    project = open_project(context, str(root))
    assert project.v2 is None
    assert project.to_dict()["schemaVersion"] == 2
    assert project.to_dict()["projectFileV2"] is None
    assert context.workspace_v2 is not None
    opened = build_registry().invoke("workspace.open", context, {})
    assert opened["available"] == {
        "cases": False,
        "data": False,
        "run": False,
        "edit": False,
    }
    assert any("缺少 .autotest/autotest.project.yaml" in warning for warning in project.warnings)
    context.close()


def test_invalid_v2_project_file_reports_project_invalid() -> None:
    root, context = make_project(
        {"autotest.project.yaml": 'schemaVersion: 2\nroots: [{ id: "x", kind: "bad", path: "y" }]\n'}
    )
    with pytest.raises(RpcError) as excinfo:
        open_project(context, str(root))
    assert excinfo.value.data["code"] == "E_PROJECT_INVALID"


def test_v2_project_roots_populate_path_policy() -> None:
    root, context = make_project({"autotest.project.yaml": PROJECT_V2})
    project = open_project(context, str(root))
    roots = {rule.id: rule for rule in project.roots}
    assert set(roots) == {"cases", "src"}
    assert roots["cases"].kind == "testCase"
    assert roots["cases"].writable is False


def test_project_info_and_validate_for_v2() -> None:
    root, context = make_project(
        {
            "autotest.project.yaml": PROJECT_V2_ENGINE,
            "autotest.engine.yaml": ENGINE_V2,
        }
    )
    (root / "tests").mkdir()
    open_project(context, str(root))
    registry = build_registry()

    info = registry.invoke("project.info", context, {})
    assert info["schemaVersion"] == 2
    assert info["project"]["projectFileV2"]["engine"]["id"] == "ws-engine"

    validation = registry.invoke("project.validate", context, {})
    assert validation["schemaVersion"] == 2
    assert validation["valid"] is True
    assert validation["projectFileV2"]["engine"]["id"] == "ws-engine"
    names = {item["name"]: item["status"] for item in validation["checks"]}
    assert names["engine"] == "ok"
    assert names["root:cases"] == "ok"
    assert any(name.startswith("tool:") for name in names)


def test_v2_validate_without_engine_is_not_an_error() -> None:
    root, context = make_project({"autotest.project.yaml": PROJECT_V2})
    (root / "tests").mkdir()
    (root / "src").mkdir()
    open_project(context, str(root))
    registry = build_registry()
    validation = registry.invoke("project.validate", context, {})
    assert validation["valid"] is True
    names = {item["name"]: item["status"] for item in validation["checks"]}
    assert names["engine"] == "warn"


def test_v2_validate_missing_root_says_it_is_missing() -> None:
    """根不存在时 message 不能写「根 x 存在」：页面直接展示这句话。"""
    root, context = make_project({"autotest.project.yaml": PROJECT_V2})
    (root / "src").mkdir()  # tests/ 故意不建
    open_project(context, str(root))
    registry = build_registry()
    validation = registry.invoke("project.validate", context, {})
    assert validation["valid"] is False
    checks = {item["name"]: item for item in validation["checks"]}
    assert checks["root:cases"]["status"] == "error"
    assert "不存在" in checks["root:cases"]["message"]
    assert checks["root:src"]["status"] == "ok"


def test_v2_validate_git_unavailable_is_advisory(monkeypatch: pytest.MonkeyPatch) -> None:
    """不是 Git 仓库只是提示：项目仍可用，不能把整体结论判成不通过。"""
    root, context = make_project({"autotest.project.yaml": PROJECT_V2})
    (root / "tests").mkdir()
    (root / "src").mkdir()
    open_project(context, str(root))
    registry = build_registry()

    monkeypatch.setattr(
        project_service.git_service,
        "status",
        lambda path: {"available": False, "reason": "fatal: not a git repository"},
    )
    validation = registry.invoke("project.validate", context, {})
    assert validation["valid"] is True
    checks = {item["name"]: item for item in validation["checks"]}
    assert checks["git"]["status"] == "warn"
    assert "不阻断" in checks["git"]["message"]
