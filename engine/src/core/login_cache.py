"""
登录 Token 缓存模块（API 测试用）

**薄兼容层**：真正的实现已合并到 :mod:`core.cache_utils`（同一套 filelock、
目录解析、TTL 判断与原子写）。这里只保留历史导入路径：

    from core.login_cache import get_token, save_token, TokenCache, TOKEN_CACHE_DIR

配置读取约定：目录与有效期**不在导入时快照**，每次访问都从本模块的
``settings`` 现取；因此 monkeypatch ``core.login_cache.settings`` 后，
``TOKEN_CACHE_DIR`` / ``TOKEN_MAX_AGE`` 立即反映新值。
"""

from config import settings
from core import cache_utils as _cache_utils
from core.cache_utils import DEFAULT_TOKEN_MAX_AGE, CacheWriteError
from core.cache_utils import TokenCache as _CoreTokenCache

# 兼容旧常量名；真正的默认值只在 core.cache_utils 维护
DEFAULT_MAX_AGE = DEFAULT_TOKEN_MAX_AGE

__all__ = [
    "DEFAULT_MAX_AGE",
    "CacheWriteError",
    "TokenCache",
    "cache_dir",
    "clear_all",
    "clear_token",
    "default_max_age",
    "get_token",
    "save_token",
]


def cache_dir():
    """token 缓存目录（随本模块 ``settings`` 实时变化）"""
    return _cache_utils.token_cache_dir(settings)


def default_max_age() -> int:
    """token 默认有效期（秒）"""
    return _cache_utils.token_max_age(settings)


def get_token(key: str, max_age: int | None = None) -> str | None:
    """获取缓存的 token（实现见 ``core.cache_utils.get_token``）"""
    return _cache_utils.get_token(key, max_age, settings_obj=settings, env=getattr(settings, "env", None))


def save_token(token: str, key: str) -> None:
    """保存 token 到缓存（实现见 ``core.cache_utils.save_token``）"""
    _cache_utils.save_token(token, key, settings_obj=settings, env=getattr(settings, "env", None))


def clear_token(key: str) -> None:
    """清除指定 key 的 token 缓存"""
    _cache_utils.clear_token(key, settings_obj=settings)


def clear_all() -> None:
    """清除所有 token 缓存文件"""
    _cache_utils.clear_all_tokens(settings_obj=settings)


class TokenCache(_CoreTokenCache):
    """Token 缓存类封装；目录/TTL 随本模块 ``settings`` 动态解析"""

    def _settings(self) -> object:
        return settings


def __getattr__(name: str):
    """向后兼容旧常量名：``from core.login_cache import TOKEN_CACHE_DIR``"""
    if name == "TOKEN_CACHE_DIR":
        return cache_dir()
    if name == "TOKEN_MAX_AGE":
        return default_max_age()
    if name == "default_cache":
        # 延迟创建默认实例：导入时不再有 mkdir 副作用
        instance = TokenCache()
        globals()["default_cache"] = instance
        return instance
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
