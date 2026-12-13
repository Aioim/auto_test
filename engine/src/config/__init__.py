import warnings

from config.env_loader import EnvLoader, load_default
from config.locators_i18n import get_text
from config.path import ENGINE_ROOT, PROJECT_ROOT

# CI/容器/操作系统自适应必须在首次访问 settings 之前完成，否则
# AUTOTEST_BROWSER__HEADLESS 等 setdefault 永远赶不上 from_env()。
# 失败不能让配置层整体起不来（例如企业环境里 psutil 被禁）。
try:
    load_default()
except Exception as exc:  # pragma: no cover - 环境相关，难以稳定触发
    warnings.warn(f"[配置] 环境自适应加载失败，已忽略: {exc}", UserWarning, stacklevel=2)

from config.settings import AppConfig, ConfigManager, settings  # noqa: E402
from config.yaml_loader import YamlLoader  # noqa: E402

__all__ = [
    "settings",
    "ConfigManager",
    "AppConfig",
    "EnvLoader",
    "YamlLoader",
    "PROJECT_ROOT",
    "ENGINE_ROOT",
    "get_text",
    "load_default",
]
