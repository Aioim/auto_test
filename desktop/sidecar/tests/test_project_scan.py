"""project.scan / project.paths：添加项目弹窗的只读探测。

两件事必须一直成立：
1. 建议只来自目录里的真实证据（用哪个引擎的 testPatterns 就按哪套匹配），
   不是按 ``tests/`` 这类名字猜；
2. 检查路径只读、且不会越出给定的根。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from autotest_core.methods import build_registry
from autotest_core.services.scan import GENERIC_TEST_PATTERNS, check_paths, scan_tree
from tests.helpers import ENGINE_FILE, make_context, new_temp_dir, write_script

ENGINE_WITH_PATTERNS = """schemaVersion: 2
id: "custom-patterns"
name: "Custom patterns"
version: "1.0.0"
kind: "project"
protocol: "2.1"
language:
  id: "python"
  extensions: [".py"]
  testPatterns: ["**/check_*.py"]
  dataPatterns: ["**/*.yml"]
runtime: { kind: "python" }
authoring:
  roots:
    - { rootKind: "testCase" }
    - { rootKind: "testData" }
  validate: { level: "syntax" }
"""


def build_tree(tmp: Path) -> Path:
    """A workspace with two repos, a pytest tree, YAML data and noise."""
    root = tmp / "workspace"
    files = {
        "tests/test_login.py": "def test_login():\n    assert True\n",
        "tests/api/test_users.py": "def test_users():\n    assert True\n",
        "tests/conftest.py": "",
        "tests/api/helpers.py": "",
        "test_data/cases/login.yaml": "user: admin\n",
        "services/api/pyproject.toml": "[project]\nname = 'api'\n",
        "services/api/src/app.py": "",
        "packages/sdk/package.json": '{"name": "sdk"}\n',
        "packages/sdk/test_sdk.py": "def test_sdk():\n    assert True\n",
        "node_modules/dep/test_junk.py": "",
        ".git/HEAD": "ref: refs/heads/main\n",
    }
    for relative, text in files.items():
        write_script(root, relative, text)
    return root


def paths_of(suggestions: dict, kind: str) -> list[str]:
    return [item["path"] for item in suggestions[kind]]


def test_scan_suggests_roots_with_evidence() -> None:
    root = build_tree(new_temp_dir())

    result = scan_tree(root)

    assert result["scanned"] > 0
    assert result["engineId"] is None
    # tests/ has test_login.py + conftest.py; tests/api has test_users.py.
    assert paths_of(result["suggestions"], "testCase")[:2] == ["tests", "tests/api"]
    # 只有一个子目录时不再套一层父目录。
    assert paths_of(result["suggestions"], "testData") == ["test_data/cases"]
    code = paths_of(result["suggestions"], "code")
    assert "." in code  # the workspace itself is the git repo
    assert "services/api" in code and "packages/sdk" in code
    # Evidence is explained, not just ranked.
    reasons = {item["path"]: item["reason"] for item in result["suggestions"]["testCase"]}
    assert "1 个用例文件" in reasons["tests"]
    assert "conftest.py" in reasons["tests"]


def test_scan_offers_the_shallow_ancestor_of_split_suites() -> None:
    tmp = new_temp_dir()
    root = tmp / "workspace"
    for relative in ("qa/api/test_a.py", "qa/api/test_b.py", "qa/e2e/test_c.py"):
        write_script(root, relative, "")
    # 只有一个子目录的父目录不额外出现。
    write_script(root, "solo/nested/test_d.py", "")

    result = scan_tree(root)

    paths = paths_of(result["suggestions"], "testCase")
    assert paths[0] == "qa"
    reason = result["suggestions"]["testCase"][0]["reason"]
    assert "含 2 个子目录" in reason and "3 个用例文件" in reason
    assert "solo" not in paths


def test_scan_finds_page_object_directories() -> None:
    root = new_temp_dir() / "workspace"
    write_script(root, "pages/base_page.py", "class BasePage: pass\n")
    write_script(root, "pages/components/login_page.py", "class LoginPage: pass\n")
    write_script(root, "tests/test_login.py", "")
    write_script(root, "test_data/login.yaml", "user: admin\n")

    result = scan_tree(root)

    assert paths_of(result["suggestions"], "pages") == ["pages"]
    page = result["suggestions"]["pages"][0]
    assert "Page" in page["reason"]
    assert "1 个文件" in page["reason"]


def test_scan_skips_run_output_directories() -> None:
    tmp = new_temp_dir()
    root = tmp / "workspace"
    write_script(root, "output/allure-results/result.json", "{}")
    write_script(root, "output/results/junit.json", "{}")
    write_script(root, "test_data/cases/a.yaml", "a: 1\n")

    result = scan_tree(root)

    paths = paths_of(result["suggestions"], "testData")
    assert paths == ["test_data/cases"]


def test_scan_ignores_hidden_configuration_files() -> None:
    root = new_temp_dir() / "workspace"
    write_script(root, ".pre-commit-config.yaml", "")
    write_script(root, ".env", "")
    write_script(root, "test_data/a.yaml", "a: 1\n")

    result = scan_tree(root)

    assert paths_of(result["suggestions"], "testData") == ["test_data"]


def test_scan_skips_dependency_and_cache_dirs() -> None:
    root = build_tree(new_temp_dir())

    result = scan_tree(root)

    for kind in ("testCase", "testData", "code"):
        for item in result["suggestions"][kind]:
            assert "node_modules" not in item["path"]
            for segment in item["path"].split("/"):
                # "." is the project root itself; other hidden dirs are skipped.
                assert segment == "." or not segment.startswith(".")


def test_scan_uses_the_selected_engine_patterns() -> None:
    tmp = new_temp_dir()
    root = build_tree(tmp)
    write_script(root, "suite/check_login.py", "def check_login():\n    assert True\n")
    write_script(root, "suite/other.py", "")
    write_script(root, "data/login.yml", "a: 1\n")
    engine_dir = tmp / "engine"
    write_script(engine_dir, ENGINE_FILE, ENGINE_WITH_PATTERNS)

    context = make_context(tmp)
    build_registry().invoke("engine.register", context, {"root": str(engine_dir)})

    result = build_registry().invoke(
        "project.scan", context, {"path": str(root), "engineId": "custom-patterns"}
    )

    assert result["engineId"] == "custom-patterns"
    # Generic patterns would have found tests/, but the engine's patterns win.
    assert paths_of(result["suggestions"], "testCase")[0] == "suite"
    assert paths_of(result["suggestions"], "testData")[0] == "data"


def test_scan_unknown_engine_falls_back_to_generic_patterns() -> None:
    tmp = new_temp_dir()
    root = build_tree(tmp)
    context = make_context(tmp)

    result = build_registry().invoke(
        "project.scan", context, {"path": str(root), "engineId": "missing"}
    )

    assert result["engineId"] is None
    assert result.get("warnings")
    assert "tests" in paths_of(result["suggestions"], "testCase")


def test_scan_rejects_a_missing_directory() -> None:
    tmp = new_temp_dir()
    context = make_context(tmp)
    with pytest.raises(Exception) as excinfo:
        build_registry().invoke("project.scan", context, {"path": str(tmp / "nope")})
    assert excinfo.value.data["code"] == "E_PROJECT_NOT_FOUND"


def test_generic_patterns_are_multi_language() -> None:
    assert "test_*.py" in GENERIC_TEST_PATTERNS
    assert "*.spec.ts" in GENERIC_TEST_PATTERNS
    assert "*_test.go" in GENERIC_TEST_PATTERNS


def test_check_paths_reports_existence_and_kind() -> None:
    root = build_tree(new_temp_dir())

    result = check_paths(
        root, ["tests", "tests/test_login.py", "nope", "  ", "services/api/src"]
    )

    by_path = {item["path"]: item for item in result["results"]}
    assert by_path["tests"]["exists"] is True and by_path["tests"]["isDir"] is True
    assert by_path["tests/test_login.py"]["isDir"] is False
    assert by_path["nope"]["exists"] is False
    assert by_path["services/api/src"]["isDir"] is True
    # Blank rows are skipped instead of reported as missing.
    assert len(result["results"]) == 4


def test_check_paths_rejects_escaping_paths() -> None:
    root = build_tree(new_temp_dir())

    result = check_paths(root, ["../outside", "/etc", "E:/Windows"])

    for item in result["results"]:
        assert item["exists"] is False
        assert item["error"]
        assert item["isDir"] is False


def test_check_paths_never_writes() -> None:
    root = build_tree(new_temp_dir())
    before = sorted(path.name for path in root.iterdir())

    check_paths(root, ["tests", "missing"])

    assert sorted(path.name for path in root.iterdir()) == before


def test_scan_skips_and_reports_engines_inside_the_project() -> None:
    """项目里带着引擎（engine/、vendor/…）时，引擎内部不是项目内容。"""
    tmp = new_temp_dir()
    root = tmp / "workspace"
    write_script(root, "tests/test_app.py", "")
    write_script(root, "test_data/app.yaml", "a: 1\n")
    write_script(root, "engine/autotest.engine.yaml", ENGINE_WITH_PATTERNS)
    write_script(root, "engine/tests/test_engine.py", "")
    write_script(root, "engine/test_data/engine.yaml", "b: 2\n")

    result = scan_tree(root)

    assert [item["path"] for item in result["engines"]] == ["engine"]
    assert result["engines"][0]["id"] == "custom-patterns"
    for kind in ("testCase", "testData", "code"):
        assert all(
            not item["path"].startswith("engine")
            for item in result["suggestions"][kind]
        )
    assert paths_of(result["suggestions"], "testCase") == ["tests"]


def test_scan_keeps_the_root_when_the_project_itself_is_an_engine() -> None:
    """引擎仓库本身可以作为项目：根是引擎，但根里的 tests 仍是项目用例。"""
    root = new_temp_dir() / "engine-project"
    write_script(root, "autotest.engine.yaml", ENGINE_WITH_PATTERNS)
    write_script(root, "tests/test_login.py", "")
    write_script(root, "data/login.yml", "a: 1\n")
    # 引擎仓库里自带的分析器清单：跳过内容，但不当成另一个可绑定引擎。
    write_script(
        root,
        "analyzer/autotest.engine.yaml",
        ENGINE_WITH_PATTERNS.replace('"custom-patterns"', '"python-ast"'),
    )
    write_script(root, "analyzer/tests/test_analyzer.py", "")

    result = scan_tree(root)

    assert [item["path"] for item in result["engines"]] == ["."]
    assert paths_of(result["suggestions"], "testCase")[0] == "tests"
    assert "data" in paths_of(result["suggestions"], "testData")
    # 引擎清单本身是元数据，不能因为它是 .yaml 就变成「测试数据」。
    assert all(
        item["path"] != "." for item in result["suggestions"]["testData"]
    )


def test_check_paths_rejects_paths_inside_a_nested_engine() -> None:
    tmp = new_temp_dir()
    root = tmp / "workspace"
    write_script(root, "tests/test_app.py", "")
    write_script(root, "engine/autotest.engine.yaml", ENGINE_WITH_PATTERNS)
    write_script(root, "engine/tests/test_engine.py", "")

    result = check_paths(root, ["tests", "engine", "engine/tests"])

    by_path = {item["path"]: item for item in result["results"]}
    assert by_path["tests"]["error"] is None
    assert "引擎" in by_path["engine"]["error"]
    assert "引擎" in by_path["engine/tests"]["error"]
    assert by_path["engine/tests"]["exists"] is True


def test_project_can_bind_an_engine_that_lives_inside_the_project() -> None:
    """项目自带的引擎包（未注册）也能绑定、校验并打开。"""
    tmp = new_temp_dir()
    root = tmp / "workspace"
    write_script(root, "tests/test_app.py", "")
    write_script(
        root,
        "tools/engine/autotest.engine.yaml",
        ENGINE_WITH_PATTERNS.replace('"custom-patterns"', '"vendored"'),
    )

    context = make_context(tmp)
    registry = build_registry()

    scan = registry.invoke(
        "project.scan", context, {"path": str(root), "engineId": "vendored"}
    )
    assert scan["engineId"] == "vendored"
    assert [item["path"] for item in scan["engines"]] == ["tools/engine"]
    assert any("项目目录内" in warning for warning in scan.get("warnings", []))
    for kind in ("testCase", "testData", "code"):
        assert all(not item["path"].startswith("tools") for item in scan["suggestions"][kind])

    saved = registry.invoke(
        "project.config.set",
        context,
        {
            "path": str(root),
            "engineId": "vendored",
            "roots": [{"id": "cases", "kind": "testCase", "path": "tests"}],
        },
    )
    assert saved["engineId"] == "vendored"

    opened = registry.invoke("project.open", context, {"path": str(root)})
    assert opened["project"]["engine"]["id"] == "vendored"
    assert opened["project"]["engineRoot"] == str((root / "tools/engine").resolve())

    validated = registry.invoke("project.validate", context, {"path": str(root)})
    engine_check = next(item for item in validated["checks"] if item["name"] == "engine")
    assert engine_check["status"] == "ok"
    assert "项目内" in engine_check["message"]
