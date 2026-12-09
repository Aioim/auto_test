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
    locale_file.write_text(json.dumps({"zh": {"login.submit": "立即登录"}}, ensure_ascii=False), encoding="utf-8")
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
    result = AppConfig.find_suspicious_keys({"browsre": {}, "browser": {"headles": True}})

    assert result["browsre"] == "browser"
    assert result["browser.headles"] == "browser.headless"


def test_to_yaml_masks_extra_section_secrets(fresh_manager):
    """``exclude=True`` 只覆盖显式字段；security 这类 extra 段也要脱敏"""
    fresh_manager._config = AppConfig(**{"security": {"api_token": "s3cr3t-token"}})
    fresh_manager._initialized = True

    text = fresh_manager.to_yaml()

    assert "s3cr3t-token" not in text
    data = yaml.safe_load(text)
    assert data["security"]["api_token"] == "******"


def test_load_from_file_warns_on_suspicious_keys(fresh_manager, tmp_path):
    """独立加载路径也要提示拼写错误（extra="allow" 会静默吞掉）"""
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        yaml.safe_dump({"base_url": "https://example.com", "browser": {"headles": True}}),
        encoding="utf-8",
    )

    with pytest.warns(UserWarning, match="疑似拼错"):
        fresh_manager.load_from_file(config_file)
    assert AppConfig.find_suspicious_keys({"browser": {"viewport": {"width": 1920}}}) == {}


def test_project_root_resolves_against_project_root(fresh_manager):
    """base.yaml 写 root: "."，必须解析成绝对路径而不是 CWD 相对"""
    config = fresh_manager._load_full_config()

    assert config.project.root == PROJECT_ROOT
    assert config.project.root.is_absolute()
    assert AppConfig(project={"root": "."}).project.root == PROJECT_ROOT


def test_get_matches_attribute_access(fresh_manager):
    """凭据能取到、中间层是模型、extra dict 段可继续取值"""
    fresh_manager._config = AppConfig(password="s3cr3t", services={"mock_server_port": 8080})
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
        "BROWSER_HEADLESS",
        "VIDEO_RECORDING",
        "ENABLE_NETWORK_TRACING",
        "LOG_LEVEL",
        "ALLURE_RESULTS_DIR",
        "WORKER_COUNT",
    ):
        assert legacy not in os.environ

    data = AppConfig.from_env()
    assert data["browser"]["headless"] is True
    assert data["video_recording"] == "failed"
    assert data["enable_network_tracing"] is False
    assert data["allure"]["results_dir"] == "/github/workspace/reports/allure-results"


def test_env_loader_keeps_explicit_values(monkeypatch):
    """setdefault 语义：用户/CI 显式设的值不能被自动优化覆盖"""
    monkeypatch.setattr(
        os,
        "environ",
        {
            "GITHUB_ACTIONS": "true",
            "AUTOTEST_BROWSER__HEADLESS": "false",
            "AUTOTEST_VIDEO_RECORDING": "always",
        },
    )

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


# ============================================================================
# Allure 配置：三处路径统一到 settings.allure
# ============================================================================
def test_allure_results_dir_comes_from_env(monkeypatch, fresh_manager):
    """AUTOTEST_ALLURE__RESULTS_DIR 必须真的进配置（之前被 pyproject 写死吞掉）"""
    monkeypatch.setenv("AUTOTEST_ALLURE__RESULTS_DIR", "reports/ci/allure")

    config = fresh_manager._load_full_config()

    assert config.allure.results_dir == "reports/ci/allure"
    assert config.allure.report_dir == "output/allure-report"  # 默认值保留
    assert config.allure.auto_clean is True
    assert config.allure.default_severity == "normal"


def test_allure_defaults_match_pyproject_expectations():
    """默认 results_dir 必须与 pyproject 曾经的硬编码值一致，避免行为回退"""
    assert AppConfig().allure.results_dir == "output/allure-results"


def test_pytest_allure_dir_follows_settings(monkeypatch, fresh_manager, tmp_path):
    """tests/conftest.allure_results_dir() 读 settings，且相对路径按项目根解析"""
    from tests import conftest as root_conftest

    monkeypatch.setattr(root_conftest, "settings", fresh_manager)
    fresh_manager.apply_overrides(f"allure.results_dir={tmp_path / 'results'}")

    assert root_conftest.allure_results_dir() == (tmp_path / "results").resolve()

    fresh_manager.apply_overrides("allure.results_dir=reports/allure")
    assert root_conftest.allure_results_dir() == (PROJECT_ROOT / "reports/allure").resolve()


# ============================================================================
# 数据库配置：fixture 不再永远 skip
# ============================================================================
def test_database_config_from_prefixed_env(monkeypatch):
    monkeypatch.setenv("AUTOTEST_DATABASE__TYPE", "postgresql")
    monkeypatch.setenv("AUTOTEST_DATABASE__HOST", "db.internal")
    monkeypatch.setenv("AUTOTEST_DATABASE__PORT", "5432")
    monkeypatch.setenv("AUTOTEST_DATABASE__NAME", "app")
    monkeypatch.setenv("AUTOTEST_DATABASE__USER", "tester")
    monkeypatch.setenv("AUTOTEST_DATABASE__PASSWORD", "secret")

    data = AppConfig.from_env()
    config = AppConfig(**data).database

    assert config.type == "postgresql"
    assert config.is_configured() is True
    assert config.connect_kwargs()["host"] == "db.internal"
    assert config.connect_kwargs()["port"] == 5432


def test_database_password_is_not_dumped():
    """凭据字段必须 exclude，避免 model_dump / to_yaml 泄露"""
    config = AppConfig(database={"host": "h", "name": "n", "user": "u", "password": "p"})
    assert "password" not in config.database.model_dump()


def test_resolve_db_config_prefers_settings_then_legacy_env(monkeypatch, fresh_manager):
    from data.db_helper import resolve_db_config

    # 1) 配置系统里默认没有 database 段
    config = fresh_manager._load_full_config()
    assert config.database.is_configured() is False

    # 2) 旧 DB_* 变量仍然可用（CI 里的历史写法）
    monkeypatch.setenv("DB_HOST", "127.0.0.1")
    monkeypatch.setenv("DB_PORT", "3306")
    monkeypatch.setenv("DB_NAME", "app")
    monkeypatch.setenv("DB_USER", "root")
    monkeypatch.setenv("DB_PASSWORD", "pwd")

    resolved = resolve_db_config()
    assert resolved is not None
    assert resolved["host"] == "127.0.0.1"
    assert resolved["database"] == "app"
    assert resolved["db_type"] == "mysql"


def test_resolve_db_config_returns_none_when_unconfigured(monkeypatch):
    from data.db_helper import resolve_db_config

    for key in ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD", "DB_TYPE"):
        monkeypatch.delenv(key, raising=False)

    assert resolve_db_config() is None


def test_resolve_db_config_merges_partial_settings_with_legacy(monkeypatch):
    """配置系统少一个键时，缺的字段由 DB_* 补位，而不是整段回退"""

    class _FakeDatabase:
        def connect_kwargs(self):
            return {
                "db_type": "mysql",
                "host": "db.internal",
                "port": 3306,
                "database": None,  # 故意缺 name
                "user": "app",
                "password": None,  # 故意缺 password
            }

    class _FakeSettings:
        database = _FakeDatabase()

    from data.db_helper import resolve_db_config

    monkeypatch.setattr("config.settings", _FakeSettings())
    for key in ("DB_HOST", "DB_PORT", "DB_USER", "DB_TYPE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("DB_NAME", "appdb")
    monkeypatch.setenv("DB_PASSWORD", "pwd")

    resolved = resolve_db_config()

    assert resolved is not None
    assert resolved["host"] == "db.internal"  # 来自配置系统
    assert resolved["database"] == "appdb"  # 由 DB_* 补位
    assert resolved["password"] == "pwd"  # 由 DB_* 补位
    assert resolved["port"] == 3306


# ============================================================================
# 配置重载订阅：日志目录/轮转参数要跟着 --env 走
# ============================================================================
def test_reload_hooks_are_called_and_isolated(fresh_manager):
    calls: list[str] = []
    bad: list[str] = []

    def good_hook():
        calls.append("good")

    def bad_hook():
        bad.append("bad")
        raise RuntimeError("hook 失败不应影响重载")

    ConfigManager.add_reload_hook(good_hook)
    ConfigManager.add_reload_hook(bad_hook)
    try:
        with pytest.warns(UserWarning, match="重载回调"):
            fresh_manager.reload()
        # 重复注册同一个函数是幂等的
        ConfigManager.add_reload_hook(good_hook)
        with pytest.warns(UserWarning, match="重载回调"):
            fresh_manager.reload()
    finally:
        ConfigManager.remove_reload_hook(good_hook)
        ConfigManager.remove_reload_hook(bad_hook)

    assert calls == ["good", "good"]
    assert bad == ["bad", "bad"]
    assert fresh_manager.env == "beta"  # 回调失败没有打断重载


def test_live_log_config_proxy_tracks_settings(monkeypatch):
    """logger 各模块的 LogConfig 必须是实时代理，不能是导入时的快照"""
    from logger.live_config import LogConfig

    class _Log:
        def __init__(self, log_dir):
            self.log_dir = log_dir
            self.backup_count = 7
            self.quiet = True

    class _Settings:
        def __init__(self, log_dir):
            self.log = _Log(log_dir)

    monkeypatch.setattr("config.settings", _Settings("/old/logs"))
    assert str(LogConfig.log_dir) == "/old/logs"

    # 模拟 settings.reload() 换掉整个 AppConfig
    monkeypatch.setattr("config.settings", _Settings("/new/logs"))
    assert str(LogConfig.log_dir) == "/new/logs"
    assert LogConfig.backup_count == 7


# ============================================================================
# 环境变量解析：按目标字段类型决定是否做数字转换（A7）
# ============================================================================
def test_numeric_password_env_stays_string(monkeypatch, fresh_manager):
    """纯数字口令不能被转成 int —— pydantic v2 不做 int→str 宽松转换，会直接崩"""
    monkeypatch.setenv("AUTOTEST_DATABASE__PASSWORD", "12345678")

    data = AppConfig.from_env()
    assert data["database"]["password"] == "12345678"

    config = fresh_manager._load_full_config()
    assert config.database.password == "12345678"


def test_numeric_log_level_env_is_not_coerced(monkeypatch):
    monkeypatch.setenv("AUTOTEST_LOG__LOG_LEVEL", "10")

    assert AppConfig.from_env()["log"]["log_level"] == "10"


def test_prefixed_sub_config_scalar_is_ignored(monkeypatch):
    """AUTOTEST_BROWSER=chromium 会让 BrowserConfig 校验失败，必须忽略并告警"""
    monkeypatch.setenv("AUTOTEST_BROWSER", "chromium")

    with pytest.warns(UserWarning, match="子配置"):
        data = AppConfig.from_env()

    assert "browser" not in data
    assert AppConfig(**data).browser.type == "chromium"


def test_list_env_value_is_parsed(monkeypatch):
    monkeypatch.setenv("AUTOTEST_BROWSER__ARGS", "[--no-sandbox,--disable-gpu]")

    data = AppConfig.from_env()

    assert data["browser"]["args"] == ["--no-sandbox", "--disable-gpu"]
    assert AppConfig(**data).browser.args == ["--no-sandbox", "--disable-gpu"]


def test_validation_error_does_not_leak_input_value(monkeypatch, fresh_manager):
    """pydantic 的 input_value 会把口令/原文带进 traceback，必须剥离"""
    monkeypatch.setenv("AUTOTEST_TIMEOUTS__PAGE_LOAD", "not-a-number")

    with pytest.raises(RuntimeError) as excinfo:
        fresh_manager.initialize()

    message = str(excinfo.value)
    assert "timeouts.page_load" in message
    assert "input_value" not in message
    assert "not-a-number" not in message


def test_override_numeric_password_stays_string(fresh_manager):
    fresh_manager.apply_overrides("database.password=12345678")

    config = fresh_manager._load_full_config()

    assert config.database.password == "12345678"


def test_env_option_defaults_to_none(pytestconfig):
    """--env 默认必须是 None，否则会经 apply_overrides 压过 AUTOTEST_ENV"""
    assert pytestconfig.getoption("--env") is None


def test_apply_overrides_accumulates_instead_of_resetting(fresh_manager):
    """第二次 apply_overrides 不能把第一次的 env 覆盖悄悄回滚"""
    fresh_manager.initialize()

    fresh_manager.apply_overrides("env=alpha")
    fresh_manager.apply_overrides("base_url=https://override.example.com")

    assert fresh_manager.env == "alpha"
    assert fresh_manager.base_url == "https://override.example.com"


def test_clear_overrides_restores_environment(fresh_manager):
    fresh_manager.initialize()
    fresh_manager.apply_overrides("env=alpha")
    assert fresh_manager.env == "alpha"

    fresh_manager.clear_overrides()

    assert fresh_manager.env == "beta"
    assert fresh_manager._overrides == {}


def test_assign_warns_on_path_conflict_instead_of_silently_dropping():
    target: dict = {}
    AppConfig._assign(target, ["log"], "DEBUG")

    with pytest.warns(UserWarning, match="已是标量"):
        AppConfig._assign(target, ["log", "level"], "INFO")

    assert target == {"log": "DEBUG"}


def test_legacy_logging_section_is_merged_into_log(fresh_manager, monkeypatch):
    """base.yaml 总带 log，旧的 logging: 段不能因"log 已存在"被静默吞掉"""
    monkeypatch.setattr(
        fresh_manager._yaml_loader,
        "load_environment",
        lambda env: {"log": {"log_level": "info"}, "logging": {"level": "debug", "max_bytes": 123}},
    )

    with pytest.warns(UserWarning, match="logging"):
        config = fresh_manager._load_full_config()

    assert config.log.log_level == "DEBUG"
    assert config.log.max_bytes == 123


def test_dotenv_bare_credentials_are_loaded(monkeypatch):
    """`.env` 里的 USERNAME/PASSWORD 不能被导入期清空（C1 回归）"""
    import importlib

    settings_module = importlib.import_module("config.settings")
    monkeypatch.setitem(settings_module._DOTENV_VALUES, "username", "dotenv-user")
    monkeypatch.setenv("PASSWORD", "dotenv-pass")

    data = AppConfig.from_env()

    assert data["username"] == "dotenv-user"
    assert data["password"] == "dotenv-pass"


def test_reload_failure_keeps_old_config(fresh_manager):
    """非法覆盖不能让配置永久不可用（H16 回归）"""
    fresh_manager.initialize()
    old_env = fresh_manager.env
    old_timeout = fresh_manager.get("timeouts.page_load")

    with pytest.raises(RuntimeError):
        fresh_manager.apply_overrides("timeouts.page_load=not-a-number")

    assert fresh_manager.env == old_env
    assert fresh_manager.get("timeouts.page_load") == old_timeout
