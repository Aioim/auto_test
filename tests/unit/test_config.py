"""
配置层的回归测试（不启动浏览器、不联网）。

锁住四个曾经真实出问题的行为：
- 系统级裸变量与子配置字段同名（Linux 常见的 ``BROWSER=/usr/bin/firefox``）不能把配置打崩
- ``AUTOTEST_ENV`` 要能真正选中环境，不能被 ``.env`` 的 ``ENV`` 或默认值抢走
- ``load_from_directory`` 能扫到 json/yaml（``pathlib.glob`` 不支持花括号扩展）
- 加载文案不能污染模块级默认值，``clear_cache()`` 必须真的还原
"""

from __future__ import annotations

import json
import os
import threading

import pytest
import yaml

from config import PROJECT_ROOT
from config.env_loader import EnvLoader
from config.locators_i18n import DEFAULT_LOCATORS_I18N, I18nManager
from config.settings import AppConfig, ConfigManager
from config.yaml_loader import YamlLoader


@pytest.fixture
def fresh_manager():
    """绕过单例，拿一个不受 conftest 全局 settings 影响的配置管理器"""
    manager = object.__new__(ConfigManager)
    manager._config = None
    manager._yaml_loader = YamlLoader()
    manager._overrides = {}
    manager._initialized = False
    return manager


def test_bare_env_var_named_like_sub_config_is_ignored(monkeypatch):
    """BROWSER 这类系统变量不能整体覆盖 browser 子配置（曾导致 RuntimeError）"""
    monkeypatch.setenv("BROWSER", "/usr/bin/firefox")
    monkeypatch.setenv("AUTOTEST_BROWSER__SLOW_MO", "150")

    env_data = AppConfig.from_env()

    assert isinstance(env_data["browser"], dict)  # 没有被裸字符串整体覆盖
    assert env_data["browser"]["slow_mo"] == 150  # 嵌套写法仍然生效
    assert "/usr/bin/firefox" not in env_data.values()
    assert AppConfig(**env_data).browser.type == "chromium"

    # 只留裸名时，子配置字段应被彻底忽略，而不是塞进一个非法字符串
    monkeypatch.delenv("AUTOTEST_BROWSER__SLOW_MO")
    assert "browser" not in AppConfig.from_env()


def test_env_var_selects_environment(monkeypatch, fresh_manager):
    """AUTOTEST_ENV 必须压过 .env 里的 ENV=beta，进程 ENV 也不能被吃掉"""
    monkeypatch.setenv("AUTOTEST_ENV", "prod")

    config = fresh_manager._load_full_config()

    assert config.env == "prod"
    assert config.timeouts.page_load == 20000  # 来自 environments/prod.yaml

    # CI 常见写法：直接在进程里设 ENV=alpha
    monkeypatch.delenv("AUTOTEST_ENV")
    monkeypatch.setenv("ENV", "alpha")
    assert fresh_manager._load_full_config().env == "alpha"


def test_load_from_directory_reads_json_and_yaml(tmp_path):
    """目录扫描要真的扫到文件，且忽略非国际化文件"""
    (tmp_path / "zh.json").write_text(
        json.dumps({"zh": {"login.submit": "立即登录"}}, ensure_ascii=False), encoding="utf-8"
    )
    (tmp_path / "en.yaml").write_text("en:\n  login.submit: Sign in now\n", encoding="utf-8")
    (tmp_path / "readme.txt").write_text("not a locale file", encoding="utf-8")

    manager = I18nManager()

    assert manager.load_from_directory(tmp_path) == 2
    assert manager.get_text("login.submit", "zh") == "立即登录"
    assert manager.get_text("login.submit", "en") == "Sign in now"


def test_load_and_clear_cache_do_not_pollute_defaults(tmp_path):
    """浅拷贝会让 update() 写进模块级常量，clear_cache() 也救不回来"""
    locale_file = tmp_path / "zh.json"
    locale_file.write_text(
        json.dumps({"zh": {"login.submit": "立即登录"}}, ensure_ascii=False), encoding="utf-8"
    )
    baseline = DEFAULT_LOCATORS_I18N["zh"]["login.submit"]

    manager = I18nManager()
    assert manager.load_from_file(locale_file) is True

    assert manager.get_text("login.submit", "zh") == "立即登录"
    assert DEFAULT_LOCATORS_I18N["zh"]["login.submit"] == baseline

    manager.clear_cache()
    assert manager.get_text("login.submit", "zh") == baseline


# ---------------------------------------------------------------------------
# P1
# ---------------------------------------------------------------------------

def test_to_yaml_is_plain_and_roundtrippable(fresh_manager):
    """Path 不能写成 !!python/object 标签，且凭据仍被排除"""
    fresh_manager._config = AppConfig(password="s3cr3t")
    fresh_manager._initialized = True

    text = fresh_manager.to_yaml()

    assert "!!python/object" not in text
    data = yaml.safe_load(text)
    assert data["project"]["root"] == str(PROJECT_ROOT)
    assert "password" not in data


def test_yaml_loader_does_not_leak_cache():
    """调用方改返回的嵌套 dict，不能污染 mtime 缓存"""
    loader = YamlLoader()

    first = loader.load_environment("beta")
    first["browser"]["viewport"]["width"] = 999

    assert loader.load_environment("beta")["browser"]["viewport"]["width"] == 1920


def test_apply_overrides_takes_effect_after_init(fresh_manager):
    """已初始化后调用覆盖应自动热重载，无需调用方手动 reload()"""
    fresh_manager.initialize()

    fresh_manager.apply_overrides("env=alpha")

    assert fresh_manager.env == "alpha"
    assert fresh_manager.base_url == "https://staging.example.com"


def test_suspicious_keys_checks_nested_models_too():
    """拼错的嵌套键也要提示，且合法嵌套键不误报"""
    result = AppConfig.find_suspicious_keys(
        {"browsre": {}, "browser": {"headles": True}}
    )

    assert result["browsre"] == "browser"
    assert result["browser.headles"] == "browser.headless"
    assert AppConfig.find_suspicious_keys(
        {"browser": {"viewport": {"width": 1920}}}
    ) == {}


def test_project_root_resolves_against_project_root(fresh_manager):
    """base.yaml 写 root: "."，必须解析成绝对路径而不是 CWD 相对"""
    config = fresh_manager._load_full_config()

    assert config.project.root == PROJECT_ROOT
    assert config.project.root.is_absolute()
    assert AppConfig(project={"root": "."}).project.root == PROJECT_ROOT


def test_get_matches_attribute_access(fresh_manager):
    """凭据能取到、中间层是模型、extra dict 段可继续取值"""
    fresh_manager._config = AppConfig(
        password="s3cr3t", services={"mock_server_port": 8080}
    )
    fresh_manager._initialized = True

    assert fresh_manager.get("password") == "s3cr3t" == fresh_manager.password
    assert fresh_manager.get("log") is fresh_manager.log
    assert fresh_manager.get("browser.viewport.width") == fresh_manager.browser.viewport.width
    assert fresh_manager.get("services.mock_server_port") == 8080
    assert fresh_manager.get("nope.deep", "fallback") == "fallback"


# ---------------------------------------------------------------------------
# P2
# ---------------------------------------------------------------------------

def test_env_loader_writes_autotest_prefixed_keys(monkeypatch):
    """CI 优化变量必须能被 AppConfig.from_env() 真正读到，且不再有旧裸名"""
    monkeypatch.setattr(os, "environ", {"GITHUB_ACTIONS": "true"})

    EnvLoader().load()

    for legacy in (
        "BROWSER_HEADLESS", "VIDEO_RECORDING", "ENABLE_NETWORK_TRACING",
        "LOG_LEVEL", "ALLURE_RESULTS_DIR", "WORKER_COUNT",
    ):
        assert legacy not in os.environ

    data = AppConfig.from_env()
    assert data["browser"]["headless"] is True
    assert data["video_recording"] == "failed"
    assert data["enable_network_tracing"] is False
    assert data["allure"]["results_dir"] == "/github/workspace/reports/allure-results"


def test_env_loader_keeps_explicit_values(monkeypatch):
    """setdefault 语义：用户/CI 显式设的值不能被自动优化覆盖"""
    monkeypatch.setattr(os, "environ", {
        "GITHUB_ACTIONS": "true",
        "AUTOTEST_BROWSER__HEADLESS": "false",
        "AUTOTEST_VIDEO_RECORDING": "always",
    })

    EnvLoader().load()

    assert os.environ["AUTOTEST_BROWSER__HEADLESS"] == "false"
    assert os.environ["AUTOTEST_VIDEO_RECORDING"] == "always"


def test_relative_log_dir_resolves_to_project_root():
    """配置里写 logs 必须是 <项目根>/logs，不随 CWD 漂移"""
    assert AppConfig(log={"log_dir": "custom_logs"}).log.log_dir == PROJECT_ROOT / "custom_logs"
    assert AppConfig().log.log_dir == PROJECT_ROOT / "logs"


def test_yaml_loader_defaults_to_beta():
    """默认环境名与 ConfigManager 一致，不再是仓库里不存在的 dev"""
    assert YamlLoader().load_environment()["base_url"] == "https://dev.example.com"


def test_empty_values_do_not_override(monkeypatch, fresh_manager):
    """空串/纯空白视为未配置，且不在嵌套路径上留下空字典"""
    monkeypatch.setenv("AUTOTEST_LOGIN_SUCCESS_SELECTOR", "")
    monkeypatch.setenv("AUTOTEST_BROWSER__SLOW_MO", "")
    monkeypatch.setenv("AUTOTEST_BASE_URL", "   ")

    data = AppConfig.from_env()

    assert "login_success_selector" not in data
    assert "slow_mo" not in data.get("browser", {})
    assert "base_url" not in data
    assert AppConfig._parse_env_value("") is None
    assert AppConfig._parse_env_value("  ") is None

    fresh_manager.apply_overrides("base_url=,browser.slow_mo=")
    assert fresh_manager._overrides == {}


def test_singleton_and_initialize_are_thread_safe(monkeypatch):
    """并发首次访问只能建出一个实例，配置也只加载一次"""
    monkeypatch.setattr(ConfigManager, "_instance", None)
    barrier = threading.Barrier(8)
    instances: list[ConfigManager] = []

    def worker():
        barrier.wait()
        instances.append(ConfigManager())

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len({id(item) for item in instances}) == 1

    manager = instances[0]
    calls: list[int] = []
    real_load = manager._load_full_config

    def counted_load():
        calls.append(1)
        return real_load()

    monkeypatch.setattr(manager, "_load_full_config", counted_load)
    manager._config = None
    manager._initialized = False

    init_barrier = threading.Barrier(8)

    def init_worker():
        init_barrier.wait()
        manager.initialize()

    init_threads = [threading.Thread(target=init_worker) for _ in range(8)]
    for thread in init_threads:
        thread.start()
    for thread in init_threads:
        thread.join()

    assert len(calls) == 1
