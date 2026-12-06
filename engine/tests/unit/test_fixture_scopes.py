"""
fixture 作用域契约检查（静态）

pytest 不允许「长生命周期的 fixture 依赖短生命周期的 fixture」——那会在
setup 阶段直接 ``ScopeMismatch``。这类错误只在 fixture 真正被请求时爆发，
很容易被 skip 掩盖（``auth_token_session`` 就是因此潜伏下来的）。

这里用 AST 扫描 conftest，不导入、不执行，纯静态保证。
"""

import ast
from pathlib import Path

import pytest

_TESTS_DIR = Path(__file__).resolve().parents[1]
_CONFTESTS = [
    _TESTS_DIR / "conftest.py",
    _TESTS_DIR / "api" / "conftest.py",
    _TESTS_DIR / "e2e" / "conftest.py",
]

# 数值越大活得越久
_SCOPE_RANK = {"function": 0, "class": 1, "module": 2, "package": 3, "session": 4}


def _fixture_scopes(path: Path) -> dict[str, tuple[str, list[str]]]:
    """返回 {fixture 名: (scope, [参数名...])}"""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    fixtures: dict[str, tuple[str, list[str]]] = {}
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        for decorator in node.decorator_list:
            call = decorator if isinstance(decorator, ast.Call) else None
            target = call.func if call is not None else decorator
            if getattr(target, "attr", None) != "fixture":
                continue
            scope = "function"
            if call is not None:
                for keyword in call.keywords:
                    if keyword.arg == "scope" and isinstance(keyword.value, ast.Constant):
                        scope = str(keyword.value.value)
            fixtures[node.name] = (scope, [arg.arg for arg in node.args.args])
    return fixtures


@pytest.mark.parametrize("conftest_path", _CONFTESTS, ids=lambda p: p.parent.name or "root")
def test_no_fixture_depends_on_shorter_scoped_fixture(conftest_path):
    fixtures = _fixture_scopes(conftest_path)
    problems = []
    for name, (scope, params) in fixtures.items():
        for param in params:
            if param not in fixtures:
                continue
            dep_scope = fixtures[param][0]
            if _SCOPE_RANK[dep_scope] < _SCOPE_RANK[scope]:
                problems.append(f"{name}({scope}) 依赖 {param}({dep_scope})")
    assert not problems, f"{conftest_path.name} 存在作用域倒挂: {problems}"


def test_auth_token_session_is_function_scoped():
    """B5 的直接回归：它依赖 function 级的 api_client / user_credentials"""
    fixtures = _fixture_scopes(_TESTS_DIR / "api" / "conftest.py")
    assert fixtures["auth_token_session"][0] == "function"
