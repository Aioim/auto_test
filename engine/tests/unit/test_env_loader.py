"""EnvLoader 接线测试（B14）。

``EnvLoader.load()`` 此前只在它自己的 ``__main__`` 和单测里调用，CI 自动
headless / 自动 Allure 目录全部不生效。现在 ``import config`` 时自动执行。
"""

from __future__ import annotations

import os
import subprocess
import sys

from config import PROJECT_ROOT
from config.env_loader import EnvLoader, load_default


def test_default_loader_is_wired_at_import_time():
    import config.env_loader as env_loader_mod

    assert env_loader_mod._auto_loader is not None
    assert env_loader_mod._auto_loader._loaded is True
    assert load_default() is env_loader_mod._auto_loader


def test_ci_detection_sets_headless_but_keeps_explicit_value(monkeypatch):
    clean = {
        key: value for key, value in os.environ.items() if key not in {"GITHUB_ACTIONS", "AUTOTEST_BROWSER__HEADLESS"}
    }
    clean["GITHUB_ACTIONS"] = "1"
    monkeypatch.setattr(os, "environ", clean)

    loader = EnvLoader()
    loader._detect_ci_environment()
    assert clean["AUTOTEST_BROWSER__HEADLESS"] == "true"

    # 显式值优先：setdefault 不能覆盖用户设置
    clean["AUTOTEST_BROWSER__HEADLESS"] = "false"
    loader._detect_ci_environment()
    assert clean["AUTOTEST_BROWSER__HEADLESS"] == "false"


def test_restricted_mode_disables_video(monkeypatch):
    clean = {key: value for key, value in os.environ.items() if key not in {"OFFLINE_MODE", "AUTOTEST_VIDEO_RECORDING"}}
    clean["OFFLINE_MODE"] = "1"
    monkeypatch.setattr(os, "environ", clean)

    EnvLoader._apply_restricted_mode()

    assert clean["AUTOTEST_VIDEO_RECORDING"] == "off"


def test_load_is_idempotent():
    loader = EnvLoader(enable_auto_optimize=False)
    loader.load()
    loader.load()
    assert loader._loaded is True


def test_dotenv_wins_over_ci_defaults(tmp_path, monkeypatch):
    """``.env`` 里显式写的值不能被 CI 检测的 setdefault 抢掉。

    历史问题：``load_default()`` 在 ``settings`` 之前执行，而 setdefault 写在
    任何 .env 加载之前，导致 CI 里永远无法用 .env 关掉 headless。
    """
    import config.env_loader as env_loader_mod

    (tmp_path / ".env").write_text("AUTOTEST_BROWSER__HEADLESS=false\n", encoding="utf-8")
    monkeypatch.setattr(env_loader_mod, "PROJECT_ROOT", tmp_path)
    clean = {
        key: value for key, value in os.environ.items() if key not in {"GITHUB_ACTIONS", "AUTOTEST_BROWSER__HEADLESS"}
    }
    clean["GITHUB_ACTIONS"] = "1"
    monkeypatch.setattr(os, "environ", clean)

    EnvLoader().load()

    assert clean["AUTOTEST_BROWSER__HEADLESS"] == "false"


def test_ci_defaults_apply_when_dotenv_is_absent(tmp_path, monkeypatch):
    import config.env_loader as env_loader_mod

    monkeypatch.setattr(env_loader_mod, "PROJECT_ROOT", tmp_path)  # 没有 .env
    clean = {
        key: value for key, value in os.environ.items() if key not in {"GITHUB_ACTIONS", "AUTOTEST_BROWSER__HEADLESS"}
    }
    clean["GITHUB_ACTIONS"] = "1"
    monkeypatch.setattr(os, "environ", clean)

    EnvLoader().load()

    assert clean["AUTOTEST_BROWSER__HEADLESS"] == "true"


def test_import_config_applies_ci_environment_end_to_end():
    """真实子进程验证：import config 时 EnvLoader 已经跑过。"""
    code = (
        "import os;"
        "os.environ['GITHUB_ACTIONS']='1';"
        "os.environ.pop('AUTOTEST_BROWSER__HEADLESS', None);"
        "import config;"
        "from config import settings;"
        "print(settings.browser.headless)"
    )
    env = {key: value for key, value in os.environ.items() if key != "AUTOTEST_BROWSER__HEADLESS"}
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines()[-1] == "True"
