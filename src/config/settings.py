"""
配置管理模块

分层加载顺序（后者覆盖前者）：
    1. environments/base.yaml          基础配置
    2. environments/{env}.yaml         环境配置
    3. 操作系统环境变量 / .env          环境变量覆盖
    4. apply_overrides()               命令行覆盖（优先级最高）

约定：
    * 配置键统一使用 **小写 + 下划线**（``base_url`` / ``log_level``）
    * 嵌套覆盖使用双下划线（``BASE_URL`` 覆盖顶层，``BROWSER__HEADLESS=true`` 覆盖嵌套）
    * 只接受「已知配置名 + 显式别名」，系统环境变量（PATH/HOSTNAME 等）不再污染配置
"""
from __future__ import annotations

import difflib
import os
import sys
import threading
import warnings
from pathlib import Path
from typing import Any, ClassVar, Literal

from dotenv import load_dotenv
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from config.path import PROJECT_ROOT
from config.yaml_loader import YamlLoader

# ============================================================================
# .env 统一加载入口
#
# 之前 load_dotenv 散落在 cache_utils / env_encryptor / secure_env_loader 三处，
# 而主配置链路从未调用，导致 .env 里的 BASE_URL / 凭证全部不生效。
# 这里在 config 包导入时加载一次；override=False 表示不覆盖真实环境变量。
# ============================================================================
_DOTENV_PATH = PROJECT_ROOT / ".env"
if _DOTENV_PATH.exists():
    load_dotenv(_DOTENV_PATH, override=False)

# 记录 .env 中显式定义的键值：用于区分「用户主动配置」与「系统环境变量撞名」。
# 由于 load_dotenv(override=False) 不会覆盖已存在的系统变量（如 Windows 的
# USERNAME），高风险裸名必须回读 .env 原始值，否则会拿到系统登录用户名。
try:
    from dotenv import dotenv_values as _dotenv_values

    _DOTENV_VALUES: dict[str, str] = {
        str(k).lower(): str(v)
        for k, v in (_dotenv_values(_DOTENV_PATH) or {}).items()
        if v is not None
    }
except Exception:  # pragma: no cover - .env 缺失或格式异常时不影响启动
    _DOTENV_VALUES = {}

_DOTENV_KEYS: frozenset = frozenset(_DOTENV_VALUES)


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """递归合并两个字典（override 优先），不修改入参"""
    result = dict(base)
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _sub_config_model(model: type[BaseModel], name: str) -> type[BaseModel] | None:
    """返回某字段对应的子配置模型类；非子配置字段返回 None"""
    field = model.model_fields.get(name)
    if field is None:
        return None
    annotation = field.annotation
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return annotation
    return None


# ============================================================================
# 配置模型定义
# ============================================================================
class ProjectConfig(BaseModel):
    """项目基础信息"""

    name: str = "auto_test"
    root: Path = PROJECT_ROOT
    version: str = "0.1.0"

    @field_validator("root", mode="before")
    @classmethod
    def _resolve_root(cls, value: Any) -> Any:
        """base.yaml 写的是 ``root: "."``，注释承诺「由 PROJECT_ROOT 解析」。

        不解析的话值就是 CWD 相对的 ``Path('.')``，换个工作目录含义就变了。
        """
        if isinstance(value, (str, Path)):
            path = Path(value)
            if not path.is_absolute():
                return (PROJECT_ROOT / path).resolve()
        return value

    model_config = ConfigDict(extra="allow")


class TimeoutsConfig(BaseModel):
    """超时配置（单位：毫秒）"""

    page_load: int = 30000
    element_wait: int = 10000
    api: int = 15000
    navigation: int = 30000

    model_config = ConfigDict(extra="allow")


class ViewportConfig(BaseModel):
    """浏览器视口尺寸"""

    width: int = 1920
    height: int = 1080

    model_config = ConfigDict(extra="allow")


class GeolocationConfig(BaseModel):
    """地理定位坐标"""

    latitude: float = 0.0
    longitude: float = 0.0

    model_config = ConfigDict(extra="allow")


class BrowserConfig(BaseModel):
    """浏览器行为配置"""

    type: Literal["chromium", "firefox", "webkit"] = "chromium"
    headless: bool = False
    enable_js: bool = True
    permissions: list[str] = Field(
        default_factory=lambda: ["geolocation", "notifications", "clipboard-read"]
    )
    locale: str = "zh-CN"
    geolocation: GeolocationConfig = Field(default_factory=GeolocationConfig)
    viewport: ViewportConfig = Field(default_factory=ViewportConfig)
    auth_dir: str = "output/auth_dir"
    cache_dir: str = ".browser_cache"
    slow_mo: int = 0
    args: list[str] = Field(default_factory=list)

    model_config = ConfigDict(extra="allow")


class AllureConfig(BaseModel):
    """Allure 报告配置"""

    auto_clean: bool = True
    results_dir: str = "output/allure-results"
    report_dir: str = "output/allure-report"
    default_severity: str = "normal"

    model_config = ConfigDict(extra="allow")


class VisualConfig(BaseModel):
    """视觉回归配置"""

    baseline_dir: str = "test_data/visual/baseline"
    diff_dir: str = "test_data/visual/diff"
    screenshot_dir: str = "output/screenshots"
    threshold: float = 0.92
    algorithm: str = "ssim"

    model_config = ConfigDict(extra="allow")


class ResourceCleanupConfig(BaseModel):
    """资源清理配置"""

    timeout: int = 5
    max_memory_mb: int = 1024

    model_config = ConfigDict(extra="allow")


class LogConfig(BaseModel):
    """日志配置（与 logger 模块兼容）"""

    log_dir: Path = PROJECT_ROOT / "logs"
    log_level: str = "INFO"
    log_file: str = "auto_test.log"
    backup_count: int = 7
    max_bytes: int = 10 * 1024 * 1024
    perf_max_bytes: int = 5 * 1024 * 1024
    enable_colors: bool = False
    enable_emergency_response: bool = False
    quiet: bool = False
    replace_main_with_filename: bool = True
    structured: bool = False  # 是否输出结构化日志（JSON）

    # 敏感字段名集合（供 masking 复用，避免与 api_client 重复定义）
    SENSITIVE_KEYS: ClassVar[set[str]] = {
        "password", "pwd", "pass", "secret", "token", "api_key", "apikey",
        "authorization", "cookie", "x-api-key", "access_token", "refresh_token",
        "new_password", "old_password", "confirm_password", "credit_card",
        "ssn", "social_security", "passport", "cvv", "pin", "private_key",
    }

    @field_validator("log_dir", mode="before")
    @classmethod
    def _resolve_log_dir(cls, value: Any) -> Any:
        """相对路径按 PROJECT_ROOT 解析，避免日志目录随 CWD 漂移。

        与 ``ProjectConfig.root`` 保持同一套约定：配置里写 ``logs`` 就一定是
        ``<项目根>/logs``，而不是当前工作目录下的 logs。
        """
        if isinstance(value, (str, Path)):
            path = Path(value)
            if not path.is_absolute():
                return (PROJECT_ROOT / path).resolve()
        return value

    @model_validator(mode="before")
    @classmethod
    def _normalize_level_alias(cls, data: Any) -> Any:
        """
        兼容 YAML 里常见的 ``log.level`` 写法。

        模型字段叫 ``log_level``，但配置文件和文档一直写 ``level``，
        导致 ``log: {level: debug}`` 被静默忽略 —— 这里做一次别名归一化。
        """
        if isinstance(data, dict):
            data = dict(data)
            if "level" in data and "log_level" not in data:
                data["log_level"] = data.pop("level")
        return data

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, v: str) -> str:
        v = v.upper()
        valid = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if v not in valid:
            raise ValueError(f"无效日志级别: {v}, 必须是 {valid}")
        return v

    def initialize(self) -> None:
        """初始化日志目录（由日志模块调用）"""
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            if not self.quiet:
                print(f"⚠️ 无法创建日志目录: {e}", file=sys.stderr)

    model_config = ConfigDict(protected_namespaces=(), extra="allow")


class AppConfig(BaseModel):
    """应用主配置"""

    # ----- 运行时 -----
    env: str = "beta"
    debug: bool = False

    # ----- 服务端点 -----
    base_url: str = ""
    api_base_url: str = ""
    login_url: str = ""

    # ----- 子配置 -----
    project: ProjectConfig = Field(default_factory=ProjectConfig)
    timeouts: TimeoutsConfig = Field(default_factory=TimeoutsConfig)
    browser: BrowserConfig = Field(default_factory=BrowserConfig)
    allure: AllureConfig = Field(default_factory=AllureConfig)
    log: LogConfig = Field(default_factory=LogConfig)
    visual: VisualConfig = Field(default_factory=VisualConfig)
    resource_cleanup: ResourceCleanupConfig = Field(default_factory=ResourceCleanupConfig)

    # ----- 行为开关 -----
    selector_strategy: str = "lenient"
    video_recording: str = "failed"
    enable_network_tracing: bool = False

    # ----- 凭据（exclude=True：不参与 model_dump / to_yaml，避免泄露）-----
    username: str | None = Field(default=None, exclude=True)
    password: str | None = Field(default=None, exclude=True)
    api_secret_key: str | None = Field(default=None, exclude=True)
    oauth_client_id: str | None = None
    oauth_client_secret: str | None = Field(default=None, exclude=True)

    # ----- 登录与缓存（cache_utils / smart_login 消费）-----
    login_enabled: bool = True
    login_success_selector: str | None = None
    login_timeout: int = 10000
    auth_cookie_names: list[str] = Field(
        default_factory=lambda: ["sessionid", "token", "auth_token", "jwt"]
    )
    browser_state_cache_enabled: bool = True

    # 环境变量前缀：AUTOTEST_BROWSER__HEADLESS=true
    ENV_PREFIX: ClassVar[str] = "autotest_"

    # 高风险裸变量名：与操作系统内置变量同名（Windows 的 USERNAME、
    # Linux 的 ENV/PATH 等）。除非 .env 里显式定义，否则一律不采纳，
    # 否则会把「当前登录用户」误当成测试账号。
    UNSAFE_BARE_NAMES: ClassVar[frozenset] = frozenset({
        "username", "user", "password", "passwd", "pwd",
        "api_secret_key", "oauth_client_id", "oauth_client_secret",
        "env", "debug", "path", "home", "lang", "tmp", "temp",
        "shell", "term", "hostname", "cookie",
    })

    # 显式别名：环境变量名 -> 配置路径（点号表示嵌套）
    # 仅白名单内的变量才会进入配置，避免 PATH/HOSTNAME 等系统变量污染
    ENV_ALIASES: ClassVar[dict[str, str]] = {
        "admin_username": "username",
        "admin_password": "password",
        "api_secret_key": "api_secret_key",
        "oauth_client_id": "oauth_client_id",
        "oauth_client_secret": "oauth_client_secret",
        "visual_threshold": "visual.threshold",
        "visual_baseline_dir": "visual.baseline_dir",
        "visual_diff_dir": "visual.diff_dir",
        "screenshot_dir": "visual.screenshot_dir",
    }

    # ----- 向后兼容属性：visual_validator 等模块按顶层名访问 -----
    @property
    def screenshot_dir(self) -> str:
        return self.visual.screenshot_dir

    @property
    def visual_baseline_dir(self) -> str:
        return self.visual.baseline_dir

    @property
    def visual_diff_dir(self) -> str:
        return self.visual.diff_dir

    @property
    def visual_threshold(self) -> float:
        return self.visual.threshold

    @field_validator("env")
    @classmethod
    def validate_env(cls, v: str) -> str:
        return v.lower().strip()

    # ----- 环境变量解析 -----
    @staticmethod
    def _assign(target: dict[str, Any], path: list[str], value: Any) -> None:
        """按路径把值写入嵌套字典；None 表示「未配置」，直接跳过（空值不覆盖）"""
        if value is None:
            return
        cursor = target
        for part in path[:-1]:
            nxt = cursor.setdefault(part, {})
            if not isinstance(nxt, dict):  # 防御：路径冲突时放弃
                return
            cursor = nxt
        cursor[path[-1]] = value

    @classmethod
    def _is_sub_config(cls, name: str) -> bool:
        """顶层字段是否为子配置模型（这类字段只能是 dict，不能是裸字符串）"""
        return _sub_config_model(cls, name) is not None

    @classmethod
    def from_env(cls) -> dict[str, Any]:
        """
        从环境变量构建配置覆盖字典。

        只接受三类变量（其余一律忽略，不再把整个 os.environ 塞进配置）：
            1. 带前缀：AUTOTEST_BASE_URL / AUTOTEST_BROWSER__HEADLESS
            2. 显式别名：ADMIN_USERNAME / ADMIN_PASSWORD …
            3. 与顶层字段同名：ENV / BASE_URL / DEBUG / USERNAME

        三类之间的优先级：AUTOTEST_* > ADMIN_* > 裸名。前缀写法最显式，
        否则 ``.env`` 里的 ``ENV=beta`` 会抢走 ``AUTOTEST_ENV=prod``。
        """
        known = set(cls.model_fields.keys())
        env_data: dict[str, Any] = {}
        # ADMIN_* 别名代表管理员专用凭据，优先级高于普通同名变量
        admin_data: dict[str, Any] = {}
        # AUTOTEST_* 是用户最显式的意图，最后合并、优先级最高
        prefixed_data: dict[str, Any] = {}

        for key, raw in os.environ.items():
            low = key.lower()
            value = cls._parse_env_value(raw)

            # 1) 带前缀：AUTOTEST_*
            if low.startswith(cls.ENV_PREFIX):
                raw_path = low[len(cls.ENV_PREFIX):]
                if raw_path:
                    cls._assign(prefixed_data, raw_path.split("__"), value)
                continue

            # 2) 显式别名
            if low in cls.ENV_ALIASES:
                target = cls.ENV_ALIASES[low].split(".")
                bucket = admin_data if low.startswith("admin_") else env_data
                cls._assign(bucket, target, value)
                continue

            # 3) 顶层字段同名（高风险裸名只从 .env 原始值读取）
            if low in known:
                if low in cls.UNSAFE_BARE_NAMES:
                    if low in _DOTENV_VALUES:
                        parsed = cls._parse_env_value(_DOTENV_VALUES[low])
                        if parsed is not None:
                            env_data[low] = parsed
                    continue
                # 子配置字段（browser / log / timeouts …）的值必须是 dict，
                # 裸字符串不能当成整个子配置 —— 否则 Linux 桌面常见的
                # BROWSER=/usr/bin/firefox 会让 AppConfig 校验直接失败。
                if cls._is_sub_config(low) or value is None:
                    continue
                env_data[low] = value
                continue

            # 3b) 顶层字段同名 + 嵌套（BROWSER__HEADLESS）
            if "__" in low:
                head, _, rest = low.partition("__")
                if head in known and rest:
                    cls._assign(env_data, [head, *rest.split("__")], value)
                    continue

            # 其余系统环境变量忽略
        return deep_merge(deep_merge(env_data, admin_data), prefixed_data)

    @staticmethod
    def _parse_env_value(value: str) -> Any:
        """将环境变量字符串转换为合适的 Python 类型"""
        if not isinstance(value, str):
            return value
        text = value.strip()
        if not text:
            return None  # 空串 / 纯空白 = 未配置，与 null/none 同义
        low = text.lower()
        if low in ("true", "false"):
            return low == "true"
        if low in ("null", "none"):
            return None

        try:
            return int(text)
        except ValueError:
            pass
        try:
            # 仅当整体是合法浮点数时才转换，避免 "v2024.01" 之类被误判
            return float(text)
        except ValueError:
            return text

    @classmethod
    def from_env_full(cls) -> AppConfig:
        """从环境变量构建完整 AppConfig（含默认值），主要用于测试"""
        default_instance = cls()
        merged = deep_merge(default_instance.model_dump(), cls.from_env())
        return cls(**merged)

    @classmethod
    def find_suspicious_keys(
        cls,
        data: dict[str, Any],
        *,
        _model: type[BaseModel] | None = None,
        _prefix: str = "",
    ) -> dict[str, str]:
        """
        递归找出疑似拼错的键，包含子配置内部（如 ``browser.headles``）。

        子模型是 ``extra="allow"``，只查顶层的话嵌套拼错会被静默吞掉。

        Returns:
            {错误键路径: 最接近的正确键路径}
        """
        model = _model or cls
        known = set(model.model_fields.keys())
        suspicious: dict[str, str] = {}
        for key, value in data.items():
            full = f"{_prefix}{key}"
            if key.startswith("_"):
                continue
            if key in known:
                sub_model = _sub_config_model(model, key)
                if sub_model is not None and isinstance(value, dict):
                    suspicious.update(
                        cls.find_suspicious_keys(value, _model=sub_model, _prefix=f"{full}.")
                    )
                continue
            matches = difflib.get_close_matches(key, known, n=1, cutoff=0.75)
            if matches:
                suspicious[full] = f"{_prefix}{matches[0]}"
        return suspicious

    model_config = ConfigDict(
        protected_namespaces=(),
        extra="allow",  # 允许环境特有扩展（security / monitoring / restrictions…）
    )


# ============================================================================
# 配置管理器（单例）
# ============================================================================
class ConfigManager:
    """统一配置管理器 - 聚合 YAML、环境变量、命令行覆盖"""

    _instance: ClassVar[ConfigManager | None] = None
    # 单例创建与配置状态变更共用一把可重入锁：
    # reload() / apply_overrides() 会嵌套调用 initialize()，需要 RLock。
    _state_lock: ClassVar[threading.RLock] = threading.RLock()

    def __new__(cls) -> ConfigManager:
        if cls._instance is None:
            with cls._state_lock:
                if cls._instance is None:  # double-checked，避免并发建出两个实例
                    instance = super().__new__(cls)
                    instance._config = None
                    instance._yaml_loader = YamlLoader()
                    instance._overrides = {}
                    instance._initialized = False
                    cls._instance = instance
        return cls._instance

    @staticmethod
    def _env_name_from_process() -> str | None:
        """
        从进程环境读取显式指定的环境名（AUTOTEST_ENV > ENV）。

        不能只依赖 ``AppConfig.from_env()``：``env`` 属于 UNSAFE_BARE_NAMES，
        该方法只回读 .env 原始值，会丢掉 CI 里最常见的 ``ENV=prod``。
        无对应 yaml 时下面仍会回退并告警（可挡住 sh 的 ENV=/etc/profile）。
        """
        for target in (f"{AppConfig.ENV_PREFIX}env", "env"):
            for key, value in os.environ.items():
                if key.lower() == target and value.strip():
                    return value.strip()
        return None

    def _load_full_config(self) -> AppConfig:
        """加载并合并所有配置源"""
        # 1. 环境变量覆盖（合并顺序：裸名 <- ADMIN_* <- AUTOTEST_*）
        env_overrides = AppConfig.from_env()

        # 2. 决定环境名：命令行 > 进程显式环境名 > .env 的 ENV > 默认
        env_name = str(
            self._overrides.get("env")
            or self._env_name_from_process()
            or env_overrides.get("env")
            or "beta"
        ).lower()

        # 2b. 校验环境配置文件存在，避免系统 ENV 变量（如 sh 的 ENV=/etc/profile）
        #     被误当作环境名，导致静默加载不到任何环境配置
        env_file = self._yaml_loader.config_dir / f"{env_name}.yaml"
        if not env_file.exists():
            fallback = "beta" if (self._yaml_loader.config_dir / "beta.yaml").exists() else "base"
            warnings.warn(
                f"[配置] 环境 '{env_name}' 无对应配置文件 {env_file.name}，已回退到 '{fallback}'",
                UserWarning,
                stacklevel=2,
            )
            env_name = fallback

        # 3. 加载 YAML（base + {env}）
        yaml_config = self._yaml_loader.load_environment(env=env_name)

        # 4. 兼容历史写法：beta.yaml 用的是 logging.level
        if "logging" in yaml_config and "log" not in yaml_config:
            yaml_config = dict(yaml_config)
            yaml_config["log"] = yaml_config.pop("logging")

        # 5. 深度合并（YAML <- env <- 命令行）
        merged = deep_merge(yaml_config, env_overrides)
        final = deep_merge(merged, self._overrides)

        # 6. env 以实际选中的环境名为准（YAML 里通常不写 env）
        final["env"] = env_name

        # 7. 提示疑似拼错的键，避免配置静默失效
        suspicious = AppConfig.find_suspicious_keys(final)
        if suspicious:
            hints = ", ".join(f"'{k}' 是否应为 '{v}'？" for k, v in suspicious.items())
            warnings.warn(f"[配置] 检测到疑似拼错的配置项: {hints}", UserWarning, stacklevel=2)

        return AppConfig(**final)

    def initialize(self) -> None:
        """显式初始化（通常由属性访问自动触发）"""
        with self._state_lock:
            if not self._initialized:
                try:
                    self._config = self._load_full_config()
                    self._config.log.initialize()
                    self._initialized = True
                except Exception as e:
                    raise RuntimeError(f"配置加载失败: {e}") from e

    def __getattr__(self, name: str) -> Any:
        # 关键防御：下划线开头的内部属性若尚未初始化，直接抛 AttributeError，
        # 否则访问 self._config 会再次触发 __getattr__，造成无限递归。
        if name.startswith("_"):
            raise AttributeError(name)

        if self._config is None:
            self.initialize()

        try:
            return getattr(self._config, name)
        except AttributeError:
            available = [a for a in dir(self._config) if not a.startswith("_")]
            raise AttributeError(
                f"配置中不存在属性 '{name}'. 可用属性: {', '.join(available[:20])}"
            ) from None

    def get(self, path: str, default: Any = None) -> Any:
        """通过点号路径获取配置，如 settings.get('browser.viewport.width')

        走属性访问而非 ``model_dump()``：一是 ``exclude=True`` 的凭据字段
        （如 password）与 ``settings.password`` 保持同一语义，二是中间层
        返回配置模型本身而不是字典。环境特有的 extra 字段本身是 dict，
        下一段按 key 取值。
        """
        if self._config is None:
            self.initialize()
        current: Any = self._config
        for key in path.split("."):
            if isinstance(current, dict):
                if key not in current:
                    return default
                current = current[key]
            else:
                try:
                    current = getattr(current, key)
                except AttributeError:
                    return default
        return current

    def apply_overrides(self, overrides_str: str) -> None:
        """解析命令行覆盖字符串 'key=value,key2.subkey=value2'

        配置若已初始化会自动热重载，覆盖立即生效（调用方无需再手动 ``reload()``）。
        """
        with self._state_lock:
            if not overrides_str:
                return
            self._overrides = {}
            for pair in overrides_str.split(","):
                if "=" not in pair:
                    continue
                key, value = pair.split("=", 1)
                keys = [k.strip() for k in key.strip().split(".")]
                AppConfig._assign(self._overrides, keys, self._parse_override_value(value.strip()))

            if self._initialized:
                self.reload()

    @staticmethod
    def _parse_override_value(value: str) -> Any:
        """解析命令行覆盖的值（支持布尔、数字、列表、简单字典）"""
        if not value.strip():
            return None  # 空值不覆盖，交给 _assign 跳过
        low = value.lower()
        if low in ("true", "false"):
            return low == "true"
        try:
            return int(value)
        except ValueError:
            pass
        try:
            return float(value)
        except ValueError:
            pass
        if value.startswith("[") and value.endswith("]"):
            items = value[1:-1].split(",")
            return [
                ConfigManager._parse_override_value(it.strip())
                for it in items
                if it.strip()
            ]
        if value.startswith("{") and value.endswith("}"):
            result: dict[str, Any] = {}
            content = value[1:-1].strip()
            if content:
                for item in content.split(","):
                    if ":" in item:
                        k, v = item.split(":", 1)
                        result[k.strip().strip("\"'")] = ConfigManager._parse_override_value(v.strip())
            return result
        return value

    def load_from_file(self, config_path: Path) -> None:
        """直接加载指定的配置文件（忽略环境区分）"""
        import yaml

        if not config_path.exists():
            raise FileNotFoundError(f"配置文件不存在: {config_path}")
        with open(config_path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        with self._state_lock:
            self._config = AppConfig(**data)
            self._config.log.initialize()
            self._initialized = True

    def validate(self) -> None:
        """显式验证配置（初始化时已做）"""
        if self._config is None:
            self.initialize()

    def to_yaml(self) -> str:
        """导出当前配置为 YAML（敏感字段已在模型中 exclude）"""
        import yaml

        if self._config is None:
            self.initialize()
        # mode="json" 把 Path 等对象转成基础类型：否则 PyYAML 会输出
        # !!python/object/apply:pathlib... 标签，yaml.safe_load 无法回读，
        # 换成 safe_dump 更是直接抛 RepresenterError。
        data = self._config.model_dump(mode="json")
        return yaml.safe_dump(data, default_flow_style=False, sort_keys=False, allow_unicode=True)

    def reload(self) -> None:
        """热重载配置（清空缓存并重新加载）"""
        with self._state_lock:
            self._yaml_loader.clear_cache()
            self._config = None
            self._initialized = False
            self.initialize()  # 同一把 RLock，可重入


# ============================================================================
# 全局单例导出
# ============================================================================
settings = ConfigManager()

__all__ = [
    "settings",
    "ConfigManager",
    "AppConfig",
    "ProjectConfig",
    "TimeoutsConfig",
    "ViewportConfig",
    "GeolocationConfig",
    "BrowserConfig",
    "AllureConfig",
    "VisualConfig",
    "ResourceCleanupConfig",
    "LogConfig",
    "deep_merge",
]


if __name__ == "__main__":
    print("=== 配置自检 ===")
    print(f"环境        : {settings.env}")
    print(f"项目        : {settings.project.name} v{settings.project.version}")
    print(f"基础 URL    : {settings.base_url}")
    print(f"API URL     : {settings.api_base_url}")
    print(f"浏览器      : {settings.browser.type} headless={settings.browser.headless}")
    print(f"视口        : {settings.browser.viewport.width}x{settings.browser.viewport.height}")
    print(f"超时(ms)    : page_load={settings.timeouts.page_load} element_wait={settings.timeouts.element_wait}")
    print(f"日志级别    : {settings.log.log_level}")
    print(f"日志目录    : {settings.log.log_dir}")
    print(f"截图目录    : {settings.visual.screenshot_dir}")
    print(f"脱敏字段数  : {len(settings.log.SENSITIVE_KEYS)}")
