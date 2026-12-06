"""生产环境 restrictions 门禁测试（B14）。

``environments/prod.yaml`` 的 ``allow_ui_tests: false`` 此前零消费，
``pytest --env prod tests/e2e`` 照跑。现在由收集期钩子直接报 UsageError。
"""

from __future__ import annotations

import os
import subprocess
import sys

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


def test_prod_collection_fails_loudly():
    """真实 pytest 子进程：``--env prod`` 收集 e2e 必须退出码 4。"""
    env = {key: value for key, value in os.environ.items() if key not in {"PYTEST_ADDOPTS", "AUTOTEST_ENV"}}
    # 内层 pytest 不应清理外层用例已经写入的 Allure 结果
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

    assert result.returncode == 4, result.stdout + result.stderr
    assert "allow_ui_tests" in result.stdout + result.stderr
