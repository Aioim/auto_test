"""cases.templates: the new-case form is engine data, roots come from the project."""

from __future__ import annotations

import ast

from autotest_core.methods import build_registry
from autotest_core.services.project import open_project

from tests.helpers import make_context, new_temp_dir, trust_engine, write_project_file

PROJECT_V2 = """
schemaVersion: 2
engine: { id: "tpl-engine" }
roots:
  - { id: "cases", kind: "testCase", path: "tests" }
  - { id: "more", kind: "testCase", path: "tests2" }
"""

ENGINE_V2 = """
schemaVersion: 2
id: "tpl-engine"
name: "Templates engine"
version: "1.0.0"
kind: "project"
protocol: "2.1"
language: { id: "python", extensions: [".py"] }
runtime:
  kind: "python"
  tools:
    - { name: "python", probe: ["python", "--version"] }
execution: { mode: "command", argv: ["python", "-m", "pytest"] }
authoring:
  roots:
    - { rootKind: "testCase", include: ["**/*.py"] }
  create:
    - id: "new-case"
      name: "pytest 用例"
      template: "templates/case.py.tmpl"
      target: "{module}/test_{name}.py"
      rootKind: "testCase"
      fields:
        - { name: module, label: "模块", help: "用例目录", type: string, required: true }
        - { name: name, label: "名称", type: string, required: true }
        - { name: title, label: "标题", type: string, default: "未命名" }
"""


def write_v2_project(root) -> None:
    root.mkdir(parents=True, exist_ok=True)
    write_project_file(root, PROJECT_V2)
    (root / "autotest.engine.yaml").write_text(ENGINE_V2, encoding="utf-8")
    (root / "templates").mkdir(parents=True, exist_ok=True)
    (root / "templates" / "case.py.tmpl").write_text(
        'def test_{name}():\n    """{title}"""\n    assert True\n',
        encoding="utf-8",
    )
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / "tests2").mkdir(parents=True, exist_ok=True)


def test_v2_templates_list_fields_and_roots() -> None:
    root = new_temp_dir() / "project"
    write_v2_project(root)
    context = make_context(new_temp_dir())
    try:
        project = open_project(context, str(root))
        assert project.v2 is not None
        registry = build_registry()
        registry.invoke("workspace.open", context, {})
        payload = registry.invoke("cases.templates", context, {})
        assert payload["create"] is True
        assert payload["engineId"] == "tpl-engine"
        template = payload["templates"][0]
        assert template["id"] == "new-case"
        assert template["name"] == "pytest 用例"
        assert template["target"] == "{module}/test_{name}.py"
        assert template["rootKind"] == "testCase"
        assert [field["name"] for field in template["fields"]] == [
            "module",
            "name",
            "title",
        ]
        assert template["fields"][0]["label"] == "模块"
        assert template["fields"][0]["help"] == "用例目录"
        assert template["fields"][2]["default"] == "未命名"
        assert [root_item["id"] for root_item in template["roots"]] == ["cases", "more"]
        assert all(root_item["writable"] for root_item in template["roots"])
    finally:
        context.close()


def test_create_uses_the_declared_template() -> None:
    """模板元数据与实际写入必须来自同一份清单。"""
    root = new_temp_dir() / "project"
    write_v2_project(root)
    context = make_context(new_temp_dir())
    try:
        open_project(context, str(root))
        registry = build_registry()
        registry.invoke("workspace.open", context, {})
        trust_engine(context)
        result = registry.invoke(
            "cases.create",
            context,
            {
                "templateId": "new-case",
                "fields": {"module": "api", "name": "add_user"},
                "rootId": "cases",
            },
        )
        assert result["path"] == "tests/api/test_add_user.py"
        created = root / "tests" / "api" / "test_add_user.py"
        assert created.is_file()
    finally:
        context.close()


def test_create_escapes_a_quoted_title_literal() -> None:
    root = new_temp_dir() / "project"
    write_v2_project(root)
    (root / "templates" / "case.py.tmpl").write_text(
        'def test_{name}():\n    {{title}}\n    assert True\n',
        encoding="utf-8",
    )
    context = make_context(new_temp_dir())
    try:
        open_project(context, str(root))
        registry = build_registry()
        registry.invoke("workspace.open", context, {})
        trust_engine(context)
        result = registry.invoke(
            "cases.create",
            context,
            {
                "templateId": "new-case",
                "fields": {
                    "module": "api",
                    "name": "quoted",
                    "title": '含 "引号" 与 {module}',
                },
                "rootId": "cases",
            },
        )
        assert result["path"] == "tests/api/test_quoted.py"
        text = (root / "tests" / "api" / "test_quoted.py").read_text(encoding="utf-8")
        ast.parse(text)
        assert '{module}' in text
        assert '\\"引号\\"' in text
    finally:
        context.close()


def test_no_engine_means_no_templates() -> None:
    root = new_temp_dir() / "project"
    root.mkdir(parents=True, exist_ok=True)
    write_project_file(
        root, 'schemaVersion: 2\nroots:\n  - { id: "cases", kind: "testCase", path: "tests" }\n'
    )
    (root / "tests").mkdir()
    context = make_context(new_temp_dir())
    try:
        open_project(context, str(root))
        payload = build_registry().invoke("cases.templates", context, {})
        assert payload == {"schemaVersion": 2, "create": False, "templates": []}
    finally:
        context.close()

