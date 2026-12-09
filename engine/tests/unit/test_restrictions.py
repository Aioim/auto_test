"""生产环境 restrictions 门禁测试（B14）。

``environments/prod.yaml`` 的 ``allow_ui_tests: false`` 此前零消费，
``pytest --env prod tests/e2e`` 照跑。现在由收集期钩子直接报 UsageError。
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from config import PROJECT_ROOT
from tests.conftest import _restriction_violations


class _FakeItem:
    def __init__(self, nodeid: str, markers: set[str]):
        self.nodeid = nodeid
        self._markers = markers

    def get_closest_marker(self, name: str):
        return object() if name in self._markers else None


def test_ui_violation_detected():
    items = [
        _FakeItem("tests/e2e/test_baidu_search.py::test_search", {"e2e", "network"}),
        _FakeItem("tests/unit/test_x.py::test_y", set()),
    ]

    violations = _restriction_violations(items, {"allow_ui_tests": False, "allow_api_tests": True})

    assert len(violations) == 1
    assert "allow_ui_tests" in violations[0]


def test_api_violation_detected():
    items = [_FakeItem("tests/api/test_example.py::test_login", {"api"})]

    violations = _restriction_violations(items, {"allow_ui_tests": False, "allow_api_tests": False})

    assert len(violations) == 1
    assert "allow_api_tests" in violations[0]


def test_no_restrictions_means_no_violation():
    items = [_FakeItem("tests/e2e/test_x.py::test_a", {"e2e"})]
    assert _restriction_violations(items, {}) == []


def test_prod_collection_only_is_not_blocked():
    """``--collect-only`` 不执行用例，不能被 restrictions 拦下。

    sidecar 的语义 worker 用 ``--collect-only`` 扫描 tests；如果这里退出码 4，
    桌面端的 cases 索引在 prod 配置下会整体不可用。
    """
    env = {key: value for key, value in os.environ.items() if key not in {"PYTEST_ADDOPTS", "AUTOTEST_ENV"}}
    env["AUTOTEST_ALLURE__AUTO_CLEAN"] = "false"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--env",
            "prod",
            "--collect-only",
            "-q",
            "tests/e2e",
            "-p",
            "no:cacheprovider",
        ],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        timeout=180,
        env=env,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "allow_ui_tests" not in result.stdout + result.stderr


def test_prod_real_run_still_fails_loudly(monkeypatch):
    """真正执行时 restrictions 仍然是硬门禁（收集期 UsageError，用例一条都不会跑）"""
    from tests import conftest as engine_conftest

    class _Settings:
        env = "beta"

        def get(self, key, default=None):
            if key == "restrictions":
                return {"allow_ui_tests": False, "allow_api_tests": True}
            return default

    class _Config:
        def getoption(self, name, default=None):
            return False if name == "collectonly" else default

    monkeypatch.setattr(engine_conftest, "settings", _Settings())
    items = [_FakeItem("tests/e2e/test_x.py::test_a", {"e2e"})]

    with pytest.raises(pytest.UsageError, match="allow_ui_tests"):
        engine_conftest.pytest_collection_modifyitems(_Config(), items)


def test_collect_only_skips_restrictions(monkeypatch):
    """``--collect-only`` 直接放行：不执行用例，就不该被运行门禁拦住"""
    from tests import conftest as engine_conftest

    class _Settings:
        env = "beta"

        def get(self, key, default=None):
            if key == "restrictions":
                return {"allow_ui_tests": False, "allow_api_tests": True}
            return default

    class _Config:
        def getoption(self, name, default=None):
            return True if name == "collectonly" else default

    monkeypatch.setattr(engine_conftest, "settings", _Settings())
    items = [_FakeItem("tests/e2e/test_x.py::test_a", {"e2e"})]

    engine_conftest.pytest_collection_modifyitems(_Config(), items)  # 不应抛异常
