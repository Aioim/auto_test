"""Engine methods for v2 projects: list/info/trust/doctor use the v2 store."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest
from autotest_core.errors import RpcError
from autotest_core.methods import build_registry
from autotest_core.services.project import open_project

from tests.helpers import make_context, new_temp_dir, write_project_file

FAKE_ADAPTER = Path(__file__).resolve().parents[1] / "conformance" / "fake_adapter.py"

ENGINE = """
schemaVersion: 2
id: "trust-engine"
version: "1.0.0"
kind: "project"
protocol: "2.1"
language: { id: "python", extensions: [".py"] }
runtime:
  kind: "python"
  tools:
    - { name: "python", probe: ["__PYTHON__", "--version"] }
analysis:
  adapter: { command: ["__PYTHON__", "__ADAPTER__"] }
  provides: ["cases"]
authoring:
  validate: { level: "syntax" }
"""


def make_project(engine_text: str = ENGINE) -> tuple:
    root = new_temp_dir() / "project"
    root.mkdir()
    (root / "tests").mkdir()
    write_project_file(
        root,
        'schemaVersion: 2\nengine: { id: "trust-engine" }\n'
        'roots: [{ id: "cases", kind: "testCase", path: "tests" }]\n',
    )
    (root / "autotest.engine.yaml").write_text(
        engine_text.replace("__PYTHON__", sys.executable.replace("\\", "/")).replace(
            "__ADAPTER__", str(FAKE_ADAPTER).replace("\\", "/")
        ),
        encoding="utf-8",
    )
    context = make_context(new_temp_dir())
    open_project(context, str(root))
    return root, context


def test_v2_engine_lifecycle_through_rpc() -> None:
    _, context = make_project()
    registry = build_registry()

    listing = registry.invoke("engine.list", context, {})
    assert listing["schemaVersion"] == 2
    assert listing["current"] == "trust-engine"
    # 注册表位置随列表返回：引擎页用它显示「配置存在哪里」。
    assert listing["registry"].endswith("engines-v2.json")
    assert listing["builtinRoot"] is None or isinstance(listing["builtinRoot"], str)
    assert listing["engines"][0]["trust"]["ok"] is False
    assert listing["engines"][0]["state"] == "attention"

    opened = registry.invoke("workspace.open", context, {})
    assert opened["trust"]["ok"] is False
    assert registry.invoke("workspace.get", context, {"kind": "cases"})["trusted"] is False
    assert registry.invoke("workspace.get", context, {"kind": "cases"})["units"] == []
    assert context.analyzer_v2.status()["state"] == "idle"

    trusted = registry.invoke("engine.trust", context, {"engineId": "trust-engine"})
    assert trusted["schemaVersion"] == 2
    assert trusted["trust"]["ok"] is True
    assert trusted["trust"]["scope"] == "project"

    info = registry.invoke("engine.info", context, {})
    assert info["schemaVersion"] == 2
    assert info["engine"]["trust"]["ok"] is True

    doctor = registry.invoke("engine.doctor", context, {})
    assert doctor["schemaVersion"] == 2
    assert doctor["ok"] is True
    projection = registry.invoke("workspace.get", context, {"kind": "cases"})
    assert projection["trusted"] is True
    assert projection["units"]
    total_cases = sum(
        len(unit["payload"]["cases"]) for unit in projection["units"]
    )
    assert total_cases == 3
    refreshed = registry.invoke("workspace.refresh", context, {"kinds": ["cases"]})
    assert refreshed["reason"] == "refresh"
    assert set(refreshed["versions"]) == {"cases", "data"}
    assert refreshed["changed"] == {"cases": True}
    git = registry.invoke("workspace.git", context, {})
    assert isinstance(git["available"], bool)
    if git["available"]:
        assert isinstance(git["files"], list)
    else:
        assert git["reason"]
    assert context.analyzer_v2.status()["state"] == "running"
    assert context.watcher_v2.status()["watching"] is True
    diagnostics = context.analyzer_v2.validate(
        [{"uri": "pkg/user_test.go", "text": "SYNTAX_ERROR"}]
    )
    assert diagnostics and diagnostics[0]["code"] == "FAKE_SYNTAX"

    validated = registry.invoke(
        "cases.validate",
        context,
        {"path": "tests/user_test.go", "text": "SYNTAX_ERROR"},
    )
    assert validated["diagnostics"][0]["code"] == "FAKE_SYNTAX"
    assert registry.invoke("workspace.diagnostics", context, {})["items"] == []
    status = registry.invoke("workspace.status", context, {})
    assert status["analyzer"]["state"] == "running"
    assert "watch" in status
    assert status["diagnostics"] == 0
    assert status["ledger"]["runs"] == 0
    assert status["ledger"]["bytes"] == 0
    assert status["executionMode"] == "none"
    assert status["manifest"]["analysisSchema"] == 1
    assert status["namespace"]
    context.close()
    assert context.watcher_v2 is None


def test_project_trust_does_not_survive_restart() -> None:
    root, context = make_project()
    registry = build_registry()
    registry.invoke("engine.trust", context, {"engineId": "trust-engine"})
    assert context.trust_v2.check(context.workspace_v2.manifest, scope="project").ok is True

    restarted = make_context(new_temp_dir())
    open_project(restarted, str(root))
    assert restarted.trust_v2.check(restarted.workspace_v2.manifest, scope="project").ok is False
    restarted.close()


def test_engine_reload_invalidates_analysis_namespace() -> None:
    root, context = make_project()
    registry = build_registry()
    registry.invoke("engine.trust", context, {"engineId": "trust-engine"})
    first = registry.invoke("workspace.get", context, {"kind": "cases"})
    assert first["units"]
    assert context.workspace_v2.namespace is not None

    manifest_path = root / "autotest.engine.yaml"
    text = manifest_path.read_text(encoding="utf-8").replace(
        '  provides: ["cases"]',
        '  provides: ["cases"]\n  schema: 2',
    )
    manifest_path.write_text(text, encoding="utf-8")

    reloaded = registry.invoke("engine.reload", context, {})
    assert reloaded["schemaVersion"] == 2
    assert context.analyzer_v2.status()["state"] == "idle"
    second = registry.invoke("workspace.get", context, {"kind": "cases"})
    assert second["units"]
    assert second["version"] != first["version"]
    assert "schema" not in context.workspace_v2.namespace or ":2:" in context.workspace_v2.namespace
    context.close()


def test_v2_data_rows_come_from_analyzer() -> None:
    engine = ENGINE.replace(
        'provides: ["cases"]', 'provides: ["cases", "data"]'
    )
    _, context = make_project(engine)
    registry = build_registry()
    registry.invoke("engine.trust", context, {"engineId": "trust-engine"})
    rows = registry.invoke(
        "workspace.data.rows",
        context,
        {"ids": ["testdata/users.csv#create"]},
    )
    group = rows["groups"]["testdata/users.csv#create"]
    assert group[0]["role"] == "admin"
    assert group[0]["token"] == "***"
    assert len(group) == 3
    page = registry.invoke(
        "workspace.data.rows",
        context,
        {"ids": ["testdata/users.csv#create"], "offset": 1, "limit": 1},
    )
    assert page["groups"]["testdata/users.csv#create"] == [
        {"role": "viewer", "token": "***"}
    ]
    context.close()


def test_v2_cases_create_renders_template() -> None:
    engine = ENGINE.replace(
        'authoring:\n  validate: { level: "syntax" }',
        'authoring:\n'
        '  roots:\n    - { rootKind: "testCase" }\n'
        '  validate: { level: "syntax" }\n'
        '  create:\n'
        '    - id: "new-case"\n'
        '      name: "新建用例"\n'
        '      template: "templates/case.py.tmpl"\n'
        '      target: "{name}_test.py"\n'
        '      rootKind: "testCase"\n'
        '      fields:\n'
        '        - { name: "name", required: true }\n',
    )
    root, context = make_project(engine)
    (root / "templates").mkdir()
    (root / "templates" / "case.py.tmpl").write_text(
        "# {title}\ndef test_{name}():\n    pass\n", encoding="utf-8"
    )
    registry = build_registry()
    registry.invoke("engine.trust", context, {"engineId": "trust-engine"})
    created = registry.invoke(
        "cases.create",
        context,
        {"templateId": "new-case", "fields": {"name": "foo", "title": "Foo"}},
    )
    assert created["schemaVersion"] == 2
    assert created["path"] == "tests/foo_test.py"
    assert "def test_foo()" in (root / "tests" / "foo_test.py").read_text(encoding="utf-8")
    with pytest.raises(RpcError):
        registry.invoke("cases.create", context, {"templateId": "new-case", "fields": {}})
    context.close()


def test_manifest_change_is_picked_up_without_reload() -> None:
    root, context = make_project()
    registry = build_registry()
    registry.invoke("engine.trust", context, {"engineId": "trust-engine"})
    first = registry.invoke("workspace.get", context, {"kind": "cases"})
    assert first["units"]
    manifest_path = root / "autotest.engine.yaml"
    time.sleep(0.02)
    manifest_path.write_text(
        manifest_path.read_text(encoding="utf-8").replace(
            '  provides: ["cases"]',
            '  provides: ["cases"]\n  schema: 2',
        ),
        encoding="utf-8",
    )
    second = registry.invoke("workspace.get", context, {"kind": "cases"})
    assert second["units"]
    assert context.workspace_v2.manifest.analysis.schema == 2
    assert context.workspace_v2.namespace.split(":")[1] == "2"
    context.close()


def test_engine_trust_unknown_id_is_not_found() -> None:
    _, context = make_project()
    registry = build_registry()
    import pytest
    from autotest_core.errors import RpcError

    with pytest.raises(RpcError):
        registry.invoke("engine.trust", context, {"engineId": "missing"})
