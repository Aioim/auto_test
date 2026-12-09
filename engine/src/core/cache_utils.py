"""
浏览器登录状态与 Token 缓存公共工具模块

提供统一的：
- 缓存路径生成（浏览器状态按账号 + 环境，Token 按 key，均与环境绑定）
- 缓存有效性验证（认证 cookie 的 domain/path/账号/绝对过期时间 + 缓存 TTL 兜底）
- 线程/进程安全的缓存读写（同一个 filelock 实现、全程持锁、写后 fsync + 原子替换）
- 环境变量加载（支持 .env 和 .env.<env>）
- 从环境变量获取角色凭证
- 统一的登录成功等待机制（支持 SPA 选择器或 URL）

``core.login_cache`` 是本模块 Token 缓存的**薄兼容层**，两套缓存共用这里的
目录解析、TTL 判断、文件锁与原子写实现，不再各写一份。
"""

import contextlib
import hashlib
import json
import os
import time
from enum import Enum
from functools import partial
from pathlib import Path
from urllib.parse import urljoin, urlparse

from dotenv import load_dotenv
from filelock import FileLock as _FileLock
from playwright.sync_api import Page

from config import PROJECT_ROOT, settings
from logger import logger
from security import SecureEnvLoader, decrypt_env_key

# FileLock 默认 timeout=-1 会无限等待：某个 worker 持锁卡死时整套用例一起挂死。
# 统一 30s 超时，超时抛 filelock.Timeout，由调用方按缓存读写失败处理。
_LOCK_TIMEOUT = 30
FileLock = partial(_FileLock, timeout=_LOCK_TIMEOUT)

# ==================== 默认值与可调参数 ====================
DEFAULT_BROWSER_CACHE_MAX_AGE = 24 * 60 * 60  # .browser_cache 的总 TTL 兜底（24h）
DEFAULT_SESSION_COOKIE_MAX_AGE = 12 * 60 * 60  # session cookie（expires=-1）上限（12h）
DEFAULT_TOKEN_CACHE_DIR = ".token_cache"
DEFAULT_TOKEN_MAX_AGE = 3600
REPLACE_RETRIES = 3
REPLACE_BACKOFF_SECONDS = 0.02  # 第 1 次失败后 20ms，第 2 次后 40ms


class CacheWriteError(RuntimeError):
    """缓存写入/原子替换最终失败（带路径，调用方不能再静默忽略）"""


# ==================== 配置读取（实时，不缓存快照） ====================
# 历史问题：这里在导入时把 settings 的值烤成了模块常量，``pytest --env prod``
# 或 ``settings.reload()`` 之后缓存目录 / 登录开关 / 认证 cookie 名单仍然是旧
# 环境的值。现在改为"用的时候再取"，保留模块常量名只是为了兼容旧导入
# （见文件末尾的模块级 ``__getattr__``）。
def _resolve_project_path(configured: object, default: str) -> Path:
    """把配置里的路径解析成绝对路径：相对路径一律按 PROJECT_ROOT 解析"""
    raw = Path(str(configured or default))
    return raw if raw.is_absolute() else PROJECT_ROOT / raw


def _resolve_env(env: str | None = None) -> str:
    """当前环境名（显式优先，否则 settings.env），空值回退 beta"""
    return str(env or getattr(settings, "env", "beta") or "beta").strip() or "beta"


def _cache_dir() -> Path:
    """浏览器状态缓存目录（相对路径按 PROJECT_ROOT 解析）"""
    browser_cfg = getattr(settings, "browser", None)
    configured = getattr(browser_cfg, "cache_dir", ".browser_cache")
    return _resolve_project_path(configured, ".browser_cache")


def _cache_enabled() -> bool:
    return bool(getattr(settings, "browser_state_cache_enabled", True))


def _login_fallback_enabled() -> bool:
    return bool(getattr(settings, "login_enabled", True))


def _auth_cookie_names() -> frozenset[str]:
    names = getattr(settings, "auth_cookie_names", None) or ["sessionid", "token", "auth_token", "jwt"]
    return frozenset(str(n).lower() for n in names)


def _login_success_selector() -> str | None:
    return getattr(settings, "login_success_selector", None)


def _login_timeout() -> int:
    return int(getattr(settings, "login_timeout", 10000))


def _positive_seconds(value: object, default: float) -> float:
    """把配置值转成正秒数；非法/非正值一律回退默认值（安全优先）"""
    try:
        seconds = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return float(default)
    return seconds if seconds > 0 else float(default)


def browser_cache_ttl() -> float:
    """浏览器状态缓存的总 TTL（秒）：即使 cookie 未过期，缓存文件也不能无限复用"""
    browser_cfg = getattr(settings, "browser", None)
    value = getattr(browser_cfg, "cache_max_age", None)
    if value is None:
        value = getattr(settings, "browser_cache_max_age", DEFAULT_BROWSER_CACHE_MAX_AGE)
    return _positive_seconds(value, DEFAULT_BROWSER_CACHE_MAX_AGE)


def session_cookie_ttl() -> float:
    """session cookie（``expires=-1``）允许复用的最长时间（秒）"""
    browser_cfg = getattr(settings, "browser", None)
    value = getattr(browser_cfg, "session_cookie_max_age", None)
    if value is None:
        value = getattr(settings, "session_cookie_max_age", DEFAULT_SESSION_COOKIE_MAX_AGE)
    return _positive_seconds(value, DEFAULT_SESSION_COOKIE_MAX_AGE)


def token_cache_dir(settings_obj: object | None = None) -> Path:
    """Token 缓存目录（未显式传入 settings 时实时读取全局 settings）"""
    source = settings_obj if settings_obj is not None else settings
    configured = getattr(source, "token_cache_dir", DEFAULT_TOKEN_CACHE_DIR)
    return _resolve_project_path(configured, DEFAULT_TOKEN_CACHE_DIR)


def token_max_age(settings_obj: object | None = None) -> int:
    """Token 默认有效期（秒）"""
    source = settings_obj if settings_obj is not None else settings
    try:
        value = int(getattr(source, "token_max_age", DEFAULT_TOKEN_MAX_AGE) or DEFAULT_TOKEN_MAX_AGE)
    except (TypeError, ValueError):
        return DEFAULT_TOKEN_MAX_AGE
    return value if value > 0 else DEFAULT_TOKEN_MAX_AGE


# ==================== 锁 / fsync / 原子替换 ====================
def _lock_path(cache_path: Path) -> Path:
    """缓存文件对应的锁文件路径（与路径同目录、同 stem）"""
    return cache_path.with_suffix(".lock")


def _sanitize_key(key: object) -> str:
    """保留字母数字与 ``._-``；空结果由调用方决定是报错还是拒绝"""
    return "".join(c for c in str(key) if c.isalnum() or c in "._-")


def _safe_key(key: object, label: str = "key") -> str:
    safe = _sanitize_key(key)
    if not safe:
        raise ValueError(f"{label} 不能为空或只包含非法字符: {key!r}")
    return safe


def _key_digest(value: object) -> str:
    """键名的稳定短摘要（sha256 前 8 位十六进制）

    只靠 :func:`_sanitize_key` 会把不同账号映射成同一个文件名：
    ``qa+admin@corp.com`` 与 ``qaadmin@corp.com`` 清洗后都是
    ``qaadmincorp.com``，两者会共用同一份登录态/Token（跨账号复用 cookie）。
    摘要取自**完整原值**，不同账号必然得到不同文件名。
    """
    return hashlib.sha256(str(value).strip().encode("utf-8")).hexdigest()[:8]


def _fsync_path(path: Path) -> None:
    """把已写好的文件刷到磁盘（Windows 下用可读写句柄更稳妥）"""
    with open(path, "rb+") as fh:
        fh.flush()
        os.fsync(fh.fileno())


def _replace_with_retry(source: Path, target: Path) -> None:
    """
    原子替换缓存文件。

    Windows 上并发读者/杀毒软件会短暂占用目标文件，``os.replace`` 抛
    ``PermissionError``。这里做有限重试（3 次，20ms 递增），最终仍失败则抛
    ``CacheWriteError``，把路径和重试次数带出来，避免静默丢缓存。
    """
    last_error: OSError | None = None
    for attempt in range(1, REPLACE_RETRIES + 1):
        try:
            os.replace(source, target)
            return
        except PermissionError as exc:
            last_error = exc
            if attempt < REPLACE_RETRIES:
                time.sleep(REPLACE_BACKOFF_SECONDS * attempt)
        except OSError as exc:
            raise CacheWriteError(f"替换缓存文件失败: {target}: {exc}") from exc
    raise CacheWriteError(f"替换缓存文件失败: {target}（已重试 {REPLACE_RETRIES} 次）: {last_error}") from last_error


def _unlink_quietly(path: Path) -> None:
    # 清理临时文件失败不应覆盖真正的写入异常
    with contextlib.suppress(OSError):
        path.unlink(missing_ok=True)


def _atomic_write_json(path: Path, payload: object) -> None:
    """
    原子写入 JSON：临时文件 → flush + fsync → ``os.replace`` 重试。

    调用方必须已经持有 ``_lock_path(path)`` 的 FileLock；这里不重复加锁，
    避免同一进程内重入锁。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        try:
            with open(temp_path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False)
                fh.flush()
                os.fsync(fh.fileno())
            if os.name != "nt":
                # 缓存里的 token/cookie 是凭据：POSIX 上收紧到仅属主可读
                os.chmod(temp_path, 0o600)
        except OSError as exc:
            raise CacheWriteError(f"写入缓存临时文件失败: {temp_path}: {exc}") from exc
        _replace_with_retry(temp_path, path)
    finally:
        _unlink_quietly(temp_path)


def _read_json_file(path: Path) -> object:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


# ==================== 浏览器缓存路径管理 ====================
def get_storage_state_path(username: str, env: str | None = None) -> Path | None:
    """
    生成 storage_state 缓存文件路径（与环境绑定）

    Args:
        username: 用户名
        env: 环境标识（如 beta, prod），默认从 settings.env 获取

    Returns:
        缓存文件路径，若缓存被禁用则返回 None
    """
    if not _cache_enabled():
        return None
    safe_username = _safe_key(username, "username")
    cache_dir = _cache_dir()
    cache_dir.mkdir(parents=True, exist_ok=True)
    env = _resolve_env(env)
    # env 也参与文件名清洗：旧实现直接拼接，env 含 ..\\ 时可越出缓存目录
    safe_env = _safe_key(env, "env")
    # {可读前缀}_{账号摘要}_{env}.json：前缀方便人工排查，摘要保证不碰撞
    # （``qa+admin@corp.com`` 与 ``qaadmin@corp.com`` 清洗后同名）。
    return cache_dir / f"{safe_username[:32]}_{_key_digest(username)}_{safe_env}.json"


def _storage_meta_path(storage_path: Path) -> Path:
    """缓存元数据 sidecar：账号/环境/domain/path/写入时间"""
    return storage_path.with_suffix(".meta.json")


def _storage_digest(storage_path: Path, env: str | None = None) -> str | None:
    """解析新命名 ``{prefix}_{digest}_{env}.json`` 里的账号摘要

    不符合新命名（历史缓存）返回 None，由调用方回落到旧逻辑，避免升级后
    把整批缓存判为无效、触发全量重新登录。
    """
    env_name = _safe_key(_resolve_env(env), "env")
    suffix = f"_{env_name}.json"
    name = storage_path.name
    if not name.endswith(suffix):
        return None
    body = name[: -len(suffix)]
    head, sep, digest = body.rpartition("_")
    if not sep or not head or len(digest) != 8 or any(c not in "0123456789abcdef" for c in digest):
        return None
    return digest


def _legacy_username_from_filename(storage_path: Path, env: str | None = None) -> str | None:
    """从**历史命名** ``{username}_{env}.json`` 推断账号；不符合时返回 None

    新命名（带摘要）一律返回 None：前缀被截断到 32 字符，不能唯一代表账号。
    """
    env_name = _safe_key(_resolve_env(env), "env")
    suffix = f"_{env_name}.json"
    name = storage_path.name
    if not name.endswith(suffix):
        return None
    candidate = name[: -len(suffix)]
    return candidate or None


# ==================== 缓存有效性验证 ====================
def _domain_matches(cookie_domain: str, request_host: str) -> bool:
    """
    cookie domain 是否适用于请求 host（RFC 6265 的后缀匹配）。

    ``.example.com`` 适用于 ``dev.example.com``，但不适用于 ``example.com.evil``。
    """
    cookie = (cookie_domain or "").strip().lower().lstrip(".")
    host = (request_host or "").strip().lower()
    if host.startswith("["):  # IPv6 字面量
        return host == cookie
    host = host.split(":", 1)[0]
    return bool(cookie and host and (host == cookie or host.endswith("." + cookie)))


def _path_matches(cookie_path: str, request_path: str) -> bool:
    """cookie path 是否适用于请求 path（RFC 6265 的路径前缀匹配）"""
    cookie = (cookie_path or "/").strip() or "/"
    request = (request_path or "/").strip() or "/"
    if not cookie.startswith("/"):
        cookie = "/" + cookie
    if not request.startswith("/"):
        request = "/" + request
    if request == cookie:
        return True
    prefix = cookie if cookie.endswith("/") else cookie + "/"
    return request.startswith(prefix)


def _cookie_is_alive(
    cookie: dict,
    now: float,
    *,
    cache_age: float = 0.0,
    session_max_age: float | None = None,
) -> bool:
    """
    判断单个 cookie 是否仍然可复用。

    ``expires == -1``（以及部分浏览器导出的 ``0`` / ``None``）是**会话
    cookie**：只在当前浏览器会话内有效，缓存文件放久了不能当成永久有效。
    这里给一个可配置上限（默认 12h），超过则视为过期。
    """
    session_max_age = _positive_seconds(session_max_age, session_cookie_ttl())
    expires = cookie.get("expires", -1)
    if expires is None:
        return cache_age <= session_max_age
    try:
        expires = float(expires)
    except (TypeError, ValueError):
        return cache_age <= session_max_age
    if expires <= 0:  # -1（Playwright）/ 0（部分导出格式）= session cookie
        return cache_age <= session_max_age
    return expires > now and cache_age <= browser_cache_ttl()


def _expected_host_path(env: str | None = None) -> tuple[str | None, str | None]:
    """从 login_config[env] / base_url / login_url 取当前环境期望的 host 与 path"""
    if env:
        env_cfg = (getattr(settings, "login_config", None) or {}).get(env) or {}
        configured = str(env_cfg.get("url") or "").strip()
        if configured:
            parsed = urlparse(configured)
            if parsed.netloc:
                return parsed.hostname or None, parsed.path or "/"
    for attr in ("base_url", "login_url"):
        raw = str(getattr(settings, attr, "") or "").strip()
        if not raw:
            continue
        parsed = urlparse(raw)
        if parsed.netloc:
            return parsed.hostname or None, parsed.path or "/"
    return None, None


def _cache_age_seconds(storage_path: Path, meta: dict, now: float) -> float:
    """缓存年龄：优先用保存时写入的 created_at，旧缓存回退到文件 mtime"""
    created = meta.get("created_at")
    try:
        created_at = float(created) if created is not None else 0.0
    except (TypeError, ValueError):
        created_at = 0.0
    if created_at > 0:
        return max(0.0, now - created_at)
    try:
        return max(0.0, now - storage_path.stat().st_mtime)
    except OSError:
        return float("inf")


def _load_cache_meta(storage_path: Path) -> dict | None:
    """读取 sidecar 元数据；没有返回 {}，损坏返回 None（严格判无效）"""
    meta_path = _storage_meta_path(storage_path)
    if not meta_path.exists():
        return {}
    try:
        meta = _read_json_file(meta_path)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        logger.warning(f"缓存元数据损坏: {meta_path}, 错误: {exc}")
        return None
    if not isinstance(meta, dict):
        logger.warning(f"缓存元数据格式非法: {meta_path}")
        return None
    return meta


def _metadata_consistent(
    storage_path: Path,
    username: str | None,
    meta: dict,
    expected_domain: str | None,
    expected_path: str | None,
    env: str | None = None,
) -> bool:
    """校验 sidecar 里的账号/环境/domain/path 与当前调用上下文一致"""
    meta_user = str(meta.get("username") or "").strip()
    digest = _storage_digest(storage_path, env)
    # 历史缓存靠可读文件名 + meta 双重印证；新命名靠账号摘要（更强，不依赖 meta）
    legacy_user = None if digest is not None else _legacy_username_from_filename(storage_path, env)

    if username is not None:
        requested = str(username).strip()
        if not requested:
            return False
        if meta_user and meta_user != requested:
            return False
        if digest is not None:
            # 摘要 = 完整账号的 sha256 前 8 位，比"清洗后的可读前缀"更严格
            if digest != _key_digest(requested):
                return False
        elif legacy_user is not None:
            if legacy_user != _sanitize_key(requested):
                return False
        elif not meta_user:
            # 显式给了账号但文件里没有任何账号证据：无法确认归属，按无效处理
            return False

    # 文件名与 meta 必须互相印证（防止把 A 的缓存换成 B 的名字）
    if digest is not None:
        if meta_user and digest != _key_digest(meta_user):
            return False
    elif meta_user and legacy_user and _sanitize_key(meta_user) != legacy_user:
        return False

    env_now = _resolve_env(env)
    meta_env = str(meta.get("env") or "").strip()
    if meta_env and meta_env != env_now:
        return False

    config_domain, config_path = _expected_host_path(env_now)
    expected_domain = str(expected_domain or config_domain or "").strip()
    expected_path = str(expected_path or config_path or "").strip()
    meta_domain = str(meta.get("domain") or "").strip()
    meta_path = str(meta.get("path") or "").strip()
    if meta_domain and expected_domain and not _domain_matches(meta_domain, expected_domain):
        return False
    return not (meta_path and expected_path and not _path_matches(meta_path, expected_path))


def _cookie_in_scope(cookie: dict, expected_domain: str | None, expected_path: str | None) -> bool:
    """cookie 的 domain/path 必须存在，且在已知期望值范围内"""
    cookie_domain = str(cookie.get("domain") or "").strip()
    if not cookie_domain:
        return False
    if expected_domain and not _domain_matches(cookie_domain, expected_domain):
        return False
    cookie_path = str(cookie.get("path") or "/").strip() or "/"
    return not (expected_path and not _path_matches(cookie_path, expected_path))


def _validate_storage_state_locked(
    storage_path: Path,
    username: str | None,
    expected_domain: str | None,
    expected_path: str | None,
    max_session_age: float | None,
    env: str | None = None,
) -> bool:
    try:
        state = _read_json_file(storage_path)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        logger.warning(f"缓存文件无效: {storage_path}, 错误: {exc}")
        return False
    if not isinstance(state, dict):
        logger.warning(f"缓存文件格式非法: {storage_path}")
        return False
    cookies = state.get("cookies")
    if not isinstance(cookies, list) or not cookies:
        return False

    meta = _load_cache_meta(storage_path)
    if meta is None:
        return False
    if not _metadata_consistent(storage_path, username, meta, expected_domain, expected_path, env):
        logger.warning(f"缓存账号/环境/domain 不匹配，拒绝使用: {storage_path}")
        return False

    now = time.time()
    cache_age = _cache_age_seconds(storage_path, meta, now)
    cache_ttl = browser_cache_ttl()
    if cache_age > cache_ttl:
        logger.info(f"缓存已超过 TTL（{cache_age:.0f}s > {cache_ttl:.0f}s），拒绝使用: {storage_path}")
        return False

    config_domain, config_path = _expected_host_path(_resolve_env(env))
    domain = str(expected_domain or meta.get("domain") or config_domain or "").strip() or None
    path = str(expected_path or meta.get("path") or config_path or "").strip() or None
    session_age = _positive_seconds(max_session_age, session_cookie_ttl())
    auth_names = _auth_cookie_names()

    for cookie in cookies:
        if not isinstance(cookie, dict):
            continue
        name = str(cookie.get("name", "")).lower()
        if name not in auth_names:
            continue
        if not _cookie_in_scope(cookie, domain, path):
            continue
        if _cookie_is_alive(cookie, now, cache_age=cache_age, session_max_age=session_age):
            return True
    logger.info(f"缓存中没有可用的认证 cookie（domain/path/过期时间均需匹配）: {storage_path}")
    return False


class StorageStateStatus(Enum):
    """缓存校验结果的三态。

    旧实现把「锁超时/IO 异常」也当成无效（False），调用方随即把缓存重命名
    归档并重新登录——并发首测时各 worker 会互相废掉对方刚写好的有效缓存。
    无法校验 ≠ 无效，必须区分开。
    """

    VALID = "valid"
    INVALID = "invalid"
    UNKNOWN = "unknown"


def check_storage_state(
    storage_path: Path,
    username: str | None = None,
    *,
    expected_domain: str | None = None,
    expected_path: str | None = None,
    max_session_age: float | None = None,
    env: str | None = None,
) -> StorageStateStatus:
    """验证缓存文件，返回三态（VALID / INVALID / UNKNOWN）。

    判定条件（全部满足才算 VALID）：
    - 至少一个认证 cookie（``settings.auth_cookie_names``）
    - cookie 的 ``domain`` 存在且匹配期望 host（显式参数 / sidecar / base_url）
    - cookie 的 ``path`` 适用于期望 path
    - cookie 未绝对过期；``expires=-1`` 的 session cookie 年龄不超过上限
    - 缓存文件总年龄不超过 ``browser_cache_ttl()``（默认 24h）
    - sidecar 元数据里的账号/环境与当前调用上下文一致

    读取全程持有与写入相同的文件锁，避免读到写了一半的文件。
    锁超时/IO 异常返回 UNKNOWN（不要当成"缓存坏了"去删）。

    Args:
        storage_path: 缓存文件路径
        username: 期望账号；不传则用 sidecar/文件名推断，仅在能确认时校验
        expected_domain: 期望 cookie domain；默认取 sidecar → settings.base_url
        expected_path: 期望 cookie path；默认取 sidecar → settings.base_url
        max_session_age: session cookie 上限（秒），默认取配置/12h
        env: 环境名，默认取配置
    """
    storage_path = Path(storage_path)
    if not storage_path.exists():
        return StorageStateStatus.INVALID
    try:
        with FileLock(_lock_path(storage_path)):
            if not storage_path.exists():
                return StorageStateStatus.INVALID
            valid = _validate_storage_state_locked(
                storage_path,
                username,
                expected_domain,
                expected_path,
                max_session_age,
                env,
            )
            return StorageStateStatus.VALID if valid else StorageStateStatus.INVALID
    except Exception as exc:  # 锁/IO 异常：无法校验，不能据此认为缓存坏了
        logger.warning(f"校验缓存时出错，状态未知（保留缓存）: {storage_path}, 错误: {exc}")
        return StorageStateStatus.UNKNOWN


def is_storage_state_valid(
    storage_path: Path,
    username: str | None = None,
    *,
    expected_domain: str | None = None,
    expected_path: str | None = None,
    max_session_age: float | None = None,
    env: str | None = None,
) -> bool:
    """验证缓存是否有效（兼容旧 API：仅 VALID 返回 True）

    需要区分"无法校验"时请用 :func:`check_storage_state`。
    """
    return (
        check_storage_state(
            storage_path,
            username,
            expected_domain=expected_domain,
            expected_path=expected_path,
            max_session_age=max_session_age,
            env=env,
        )
        is StorageStateStatus.VALID
    )


# ==================== 等待登录成功（供登录流程使用） ====================
def login_page_url() -> str | None:
    """解析登录页地址：``settings.login_url`` → ``base_url + /login`` → None"""
    explicit = str(getattr(settings, "login_url", "") or "").strip()
    if explicit:
        return explicit
    base = str(getattr(settings, "base_url", "") or "").strip()
    if not base:
        return None
    return urljoin(base.rstrip("/") + "/", "login")


def is_login_url(url: str, login_url: str | None = None) -> bool:
    """判断 ``url`` 是否仍停留在登录页（只比较 host + path，忽略 query/hash）

    旧实现用 ``page.url.startswith(login_url)``：``/login-help`` 会被误判成
    登录页，相对路径登录地址则永远匹配不上。
    """
    target = login_url or login_page_url()
    if not target or not url:
        return False
    try:
        target_parts = urlparse(target)
        url_parts = urlparse(url)
    except ValueError:
        return False
    if target_parts.netloc and url_parts.netloc and target_parts.netloc != url_parts.netloc:
        return False
    login_path = (target_parts.path or "/").rstrip("/") or "/"
    current_path = (url_parts.path or "/").rstrip("/") or "/"
    return current_path == login_path or current_path.startswith(login_path + "/")


_AUTH_CHALLENGE_HINTS = ("/mfa", "/2fa", "/verify", "/captcha", "/error", "/403", "/account-locked", "/signin")


def _is_auth_challenge(url: str) -> bool:
    """明显的认证挑战/错误页：不能当作「已离开登录页 = 登录成功」"""
    path = urlparse(url).path.lower()
    return any(hint in path for hint in _AUTH_CHALLENGE_HINTS)


def wait_for_login_success(page: Page, timeout: int | None = None, login_url: str | None = None) -> None:
    """
    等待页面登录成功。

    优先使用 ``settings.login_success_selector``（SPA 场景），否则等待
    "离开登录页"（非 SPA 场景）。

    历史问题：旧实现在无 selector 时调用 ``page.wait_for_url(f"{base_url}**")``，
    而 Playwright 的 glob 里 ``**`` 匹配任意字符（含 ``/``），``https://host**``
    连登录页自身都能命中，于是该函数**立即返回**——密码错误、验证码、跳转未完成
    全都算"登录成功"，未认证的 storage_state 随后被写进缓存。

    Args:
        page: Playwright Page 对象
        timeout: 超时时间（毫秒），默认使用 settings.login_timeout
        login_url: 登录页地址；不传则按 ``settings.login_url`` → ``base_url + /login`` 解析

    Raises:
        TimeoutError: 超时仍停留在登录页
        RuntimeError: 既没有 selector 也没有可用的登录地址，无法判断
    """
    timeout = timeout or _login_timeout()
    selector = _login_success_selector()
    if selector:
        page.wait_for_selector(selector, timeout=timeout)
        logger.debug(f"检测到登录成功标志: {selector}")
        return

    login_url = login_url or login_page_url()
    if not login_url:
        raise RuntimeError(
            "无法判断登录是否成功：settings.login_url 与 settings.base_url 均未配置。"
            "请设置 login_success_selector（SPA）或 login_url/base_url。"
        )

    deadline = time.monotonic() + timeout / 1000
    while True:
        current = str(getattr(page, "url", "") or "")
        # 只把「真正的 http(s) 页面、已离开登录页、且不是认证挑战/错误页」
        # 当成成功，避免 /mfa、/error、/signin 等误判
        if (
            current.startswith(("http://", "https://"))
            and not is_login_url(current, login_url)
            and not _is_auth_challenge(current)
        ):
            logger.debug(f"检测到已离开登录页: {current}")
            return
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"登录未成功：{timeout}ms 后仍停留在 {current or '<unknown>'}。"
                "若站点登录后不改变 URL（SPA），请配置 AUTOTEST_LOGIN_SUCCESS_SELECTOR。"
            )
        time.sleep(0.2)


# ==================== 保存登录状态（全程持锁 + fsync + 原子替换） ====================
def save_storage_state(page: Page, username: str, env: str | None = None) -> None:
    """
    保存当前页面的登录状态到缓存文件。

    写缓存全程持有与读取相同的文件锁；临时文件 flush + fsync 后再
    ``os.replace``（Windows 下遇 PermissionError 自动重试）。同时写入
    sidecar 元数据（账号/环境/domain/path/写入时间），供读取时做归属校验。

    序列化（``page.context.storage_state``）在**锁外**完成：大 SPA 的
    cookie/localStorage 可达数秒，持锁序列化会让其他 worker 的读取全部
    撞 30s 锁超时、被误判成缓存无效。锁只保护"替换 + meta 一致性"。

    Args:
        page: 已登录的 Playwright Page 对象
        username: 用户名
        env: 环境标识，默认从 settings.env 获取

    Raises:
        CacheWriteError: 临时文件写入/替换最终失败
    """
    storage_path = get_storage_state_path(username, env)
    if not storage_path:
        logger.warning("浏览器状态缓存已禁用，无法保存登录态")
        return
    cache_env = env or getattr(settings, "env", "beta")
    storage_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = _lock_path(storage_path)
    temp_path = storage_path.with_name(f".{storage_path.name}.{os.getpid()}.{time.time_ns()}.tmp")

    try:
        # 1) 锁外序列化（慢操作不占用锁）
        page.context.storage_state(path=str(temp_path))
        _fsync_path(temp_path)
        if os.name != "nt":
            os.chmod(temp_path, 0o600)

        # 2) 锁内只做原子替换 + meta 写入
        with FileLock(lock_path):
            try:
                _replace_with_retry(temp_path, storage_path)
            except CacheWriteError:
                raise
            except OSError as exc:
                raise CacheWriteError(f"保存登录状态失败: {storage_path}: {exc}") from exc

            domain, path = _expected_host_path(cache_env)
            meta = {
                "version": 1,
                "username": username,
                "env": cache_env,
                "created_at": time.time(),
                "domain": domain,
                "path": path,
            }
            try:
                _atomic_write_json(_storage_meta_path(storage_path), meta)
            except Exception:
                # 没有元数据的缓存无法校验账号归属：删掉半成品，宁可重新登录
                _unlink_quietly(storage_path)
                raise
    except OSError as exc:
        raise CacheWriteError(f"保存登录状态失败: {storage_path}: {exc}") from exc
    finally:
        _unlink_quietly(temp_path)
    logger.info(f"已保存登录状态到 {storage_path}")


# ==================== Token 缓存（原 core.login_cache 的实现） ====================
def _token_stem(key: object) -> str:
    """Token 缓存文件名主干 ``{可读 key}_{摘要}``（避免不同账号碰撞）"""
    return f"{_safe_key(key)[:32]}_{_key_digest(key)}"


def _token_paths(key: object, settings_obj: object | None = None) -> tuple[Path, Path]:
    # 与登录态缓存同理：只清洗可读部分会碰撞，这里补上账号摘要
    stem = _token_stem(key)
    directory = token_cache_dir(settings_obj)
    return directory / f"{stem}.json", directory / f"{stem}.lock"


def _read_token_locked(
    cache_file: Path,
    max_age: float,
    expected_username: str | None = None,
    expected_env: str | None = None,
) -> str | None:
    """在已持有文件锁的前提下读取 token，并校验账号/环境归属"""
    if not cache_file.exists():
        return None
    try:
        data = _read_json_file(cache_file)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        logger.warning(f"Token 缓存损坏，忽略: {cache_file}, 错误: {exc}")
        return None
    if not isinstance(data, dict):
        return None
    token = data.get("token")
    if not isinstance(token, str) or not token:
        return None

    # 旧缓存没有归属字段：无法确认是哪个账号/环境，按无效处理（重新登录）
    stored_env = str(data.get("env") or "").strip()
    stored_user = str(data.get("username") or "").strip()
    if not stored_env or not stored_user:
        return None
    if expected_env is not None and stored_env != expected_env:
        logger.info(f"Token 缓存环境不匹配（{stored_env} != {expected_env}），忽略: {cache_file}")
        return None
    if expected_username is not None and stored_user != expected_username:
        logger.warning(f"Token 缓存账号不匹配，拒绝使用: {cache_file}")
        return None

    try:
        timestamp = float(data.get("timestamp", 0))
    except (TypeError, ValueError):
        return None
    age = time.time() - timestamp
    if age < 0 or age > max_age:
        return None
    return token


def get_token(
    key: str,
    max_age: int | None = None,
    *,
    settings_obj: object | None = None,
    env: str | None = None,
) -> str | None:
    """
    获取缓存的 token（读也持锁，跨进程安全）。

    Args:
        key: 唯一标识，例如用户名
        max_age: token 有效期（秒），默认使用 settings.token_max_age
        settings_obj: 兼容层注入的 settings；默认使用本模块的 settings

    Returns:
        token 字符串；不存在、损坏或已过期返回 None
    """
    cache_file, lock_path = _token_paths(key, settings_obj)
    if not cache_file.parent.exists():
        return None
    ttl = _positive_seconds(max_age, token_max_age(settings_obj))
    with FileLock(lock_path):
        return _read_token_locked(cache_file, ttl, expected_username=str(key), expected_env=_resolve_env(env))


def save_token(
    token: str,
    key: str,
    *,
    settings_obj: object | None = None,
    env: str | None = None,
) -> None:
    """
    保存 token 到缓存（持锁 + fsync + 原子替换）。

    Args:
        token: 要缓存的 token
        key: 唯一标识
        settings_obj: 兼容层注入的 settings；默认使用本模块的 settings

    Raises:
        CacheWriteError: 写入/替换最终失败
        ValueError: token 或 key 为空
    """
    if not isinstance(token, str) or not token:
        raise ValueError("token 不能为空")
    cache_file, lock_path = _token_paths(key, settings_obj)
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(lock_path):
        _atomic_write_json(
            cache_file,
            {
                "token": token,
                "timestamp": time.time(),
                "username": str(key),
                "env": _resolve_env(env),
            },
        )


def clear_token(key: str, *, settings_obj: object | None = None) -> None:
    """清除指定 key 的 token 缓存（删除与写入共用同一把锁）"""
    cache_file, lock_path = _token_paths(key, settings_obj)
    if not cache_file.parent.exists():
        return
    with FileLock(lock_path):
        cache_file.unlink(missing_ok=True)


def clear_all_tokens(*, settings_obj: object | None = None) -> None:
    """清除所有 token 缓存文件（逐个持锁删除；不再删除锁文件，避免破坏互斥）"""
    directory = token_cache_dir(settings_obj)
    if not directory.exists():
        return
    for cache_file in list(directory.glob("*.json")):
        lock_path = cache_file.with_suffix(".lock")
        with FileLock(lock_path):
            cache_file.unlink(missing_ok=True)


class TokenCache:
    """Token 缓存的类封装，便于依赖注入；目录/TTL 默认随 settings 实时变化"""

    def __init__(
        self,
        cache_dir_path: Path | None = None,
        max_age: int | None = None,
        env: str | None = None,
    ):
        self._cache_dir_override = cache_dir_path
        self._max_age_override = max_age
        self._env = env

    def _settings(self) -> object:
        return settings

    @property
    def max_age(self) -> int:
        if self._max_age_override is not None:
            return int(self._max_age_override)
        return token_max_age(self._settings())

    @property
    def cache_dir(self) -> Path:
        target = Path(self._cache_dir_override) if self._cache_dir_override else token_cache_dir(self._settings())
        target.mkdir(parents=True, exist_ok=True)
        return target

    def _paths(self, key: str) -> tuple[Path, Path]:
        stem = _token_stem(key)
        return self.cache_dir / f"{stem}.json", self.cache_dir / f"{stem}.lock"

    def get(self, key: str) -> str | None:
        cache_file, lock_path = self._paths(key)
        with FileLock(lock_path):
            return _read_token_locked(
                cache_file,
                self.max_age,
                expected_username=str(key),
                expected_env=_resolve_env(self._env),
            )

    def set(self, key: str, token: str) -> None:
        if not isinstance(token, str) or not token:
            raise ValueError("token 不能为空")
        cache_file, lock_path = self._paths(key)
        with FileLock(lock_path):
            _atomic_write_json(
                cache_file,
                {
                    "token": token,
                    "timestamp": time.time(),
                    "username": str(key),
                    "env": _resolve_env(self._env),
                },
            )

    def delete(self, key: str) -> None:
        cache_file, lock_path = self._paths(key)
        with FileLock(lock_path):
            cache_file.unlink(missing_ok=True)

    def clear(self) -> None:
        for cache_file in list(self.cache_dir.glob("*.json")):
            with FileLock(cache_file.with_suffix(".lock")):
                cache_file.unlink(missing_ok=True)


# ==================== 环境变量加载 ====================
def load_env_by_name(env_name: str) -> None:
    """
    根据环境名加载对应的 .env 文件

    优先加载 .env.<env_name>，若不存在则尝试加载 .env

    Args:
        env_name: 环境标识（如 beta, prod）
    """
    # 按 PROJECT_ROOT 解析：从子目录启动脚本时也能找到项目根下的 .env
    env_file = PROJECT_ROOT / f".env.{env_name}"
    if env_file.exists():
        load_dotenv(env_file)
        logger.info(f"已加载环境文件: {env_file}")
    else:
        default_env = PROJECT_ROOT / ".env"
        if default_env.exists():
            load_dotenv(default_env)
            logger.info(f"已加载默认环境文件: {default_env}")
        else:
            logger.warning("未找到 .env 文件，将仅使用系统环境变量")


# ==================== 从环境变量获取角色凭证 ====================
def get_role_credentials(role: str, env: str | None = None) -> dict[str, str]:
    """
    根据角色名从环境变量获取用户名密码。

    环境变量命名规则（以 beta 环境为例）：
        BETA_{role}_USER, BETA_{role}_PASS
    或回退到单账号变量：
        BETA_USERNAME, BETA_PASSWORD

    Args:
        role: 角色名（如 employee, manager, admin）
        env: 环境标识，默认从 settings.env 获取

    Returns:
        包含 username 和 password 的字典

    Raises:
        ValueError: 未找到对应的环境变量配置
    """
    env = str(env or getattr(settings, "env", "beta"))
    prefix = env.upper()
    user_key = f"{prefix}_{role.upper()}_USER"
    pass_key = f"{prefix}_{role.upper()}_PASS"
    username = os.getenv(user_key)
    password = os.getenv(pass_key)
    if username and password:
        if SecureEnvLoader.is_encrypted_value(password):
            password = decrypt_env_key(pass_key)
        return {"username": username, "password": password}
    # 回退到单账号变量
    single_user = os.getenv(f"{prefix}_USERNAME")
    single_pass = os.getenv(f"{prefix}_PASSWORD")
    if single_user and single_pass:
        if SecureEnvLoader.is_encrypted_value(single_pass):
            single_pass = decrypt_env_key(f"{prefix}_PASSWORD")
        return {"username": single_user, "password": single_pass}
    raise ValueError(f"未找到角色 '{role}' 的环境变量配置: {user_key}/{pass_key}")


def get_all_accounts_from_env(env_name: str) -> list:
    """
    从环境变量中提取所有账号（用于 generate_login_state 多账号模式）

    支持三种命名模式：
    1. 数字后缀多账号：{ENV}_USER_1, {ENV}_PASS_1, {ENV}_USER_2, ...
    2. 单账号：{ENV}_USERNAME, {ENV}_PASSWORD
    3. 特定角色：{ENV}_ADMIN_USER, {ENV}_ADMIN_PASS（可扩展）

    Args:
        env_name: 环境标识

    Returns:
        账号字典列表 [{"username": "...", "password": "..."}, ...]
    """
    accounts = []
    prefix = env_name.upper()

    # 方式1：数字后缀多账号
    idx = 1
    while True:
        user_key = f"{prefix}_USER_{idx}"
        pass_key = f"{prefix}_PASS_{idx}"
        username = os.getenv(user_key)
        password = os.getenv(pass_key)
        if username is None and password is None:
            break
        if username and password:
            if SecureEnvLoader.is_encrypted_value(password):
                password = decrypt_env_key(pass_key)
            accounts.append({"username": username, "password": password})
        else:
            logger.warning(f"跳过不完整的账号组: {user_key}/{pass_key}")
        idx += 1

    # 方式2：单账号变量
    single_user = os.getenv(f"{prefix}_USERNAME")
    single_pass = os.getenv(f"{prefix}_PASSWORD")
    if single_user and single_pass:
        if SecureEnvLoader.is_encrypted_value(single_pass):
            # 解密结果必须写回并落库：此前只赋给局部变量，append 的仍是密文
            single_pass = decrypt_env_key(f"{prefix}_PASSWORD")
        accounts.append({"username": single_user, "password": single_pass})

    # 方式3：特定角色（可在此扩展，例如 admin, manager, employee）
    for role in ["admin", "manager", "employee"]:
        try:
            cred = get_role_credentials(role, env_name)
            # 避免重复添加（如果与已有账号相同）
            if cred not in accounts:
                accounts.append(cred)
        except ValueError:
            pass

    # 去重（基于 (username, password) 元组）
    seen = set()
    unique = []
    for acc in accounts:
        key = (acc["username"], acc["password"])
        if key not in seen:
            seen.add(key)
            unique.append(acc)
    return unique


# ==================== 辅助：清理缓存 ====================
def clear_all_browser_caches(env: str | None = None) -> None:
    """
    清除指定环境（或所有环境）的浏览器缓存文件。

    每个缓存文件先取与读写相同的锁再删除，避免和并发写入互相踩踏；
    锁文件本身不删除（删掉正在使用的锁会破坏跨进程互斥）。
    """
    cache_dir = _cache_dir()
    if not cache_dir.exists():
        return
    pattern = f"*_{env}.json" if env else "*.json"
    for cache_file in list(cache_dir.glob(pattern)):
        if cache_file.name.endswith(".meta.json"):
            continue
        with FileLock(_lock_path(cache_file)):
            cache_file.unlink(missing_ok=True)
            _storage_meta_path(cache_file).unlink(missing_ok=True)
        logger.info(f"已删除缓存: {cache_file}")


# ==================== 向后兼容：模块级常量名 ====================
# 这些名字早期是导入时求值的常量，现在通过 PEP 562 的模块级 __getattr__
# 动态解析，保证 ``from core.cache_utils import LOGIN_FALLBACK_ENABLED`` 仍然
# 可用，同时不会把旧环境的配置烤死。
_LAZY_CONSTANTS = {
    "BROWSER_CACHE_DIR": _cache_dir,
    "BROWSER_STATE_CACHE_ENABLED": _cache_enabled,
    "LOGIN_FALLBACK_ENABLED": _login_fallback_enabled,
    "AUTH_COOKIE_NAMES": _auth_cookie_names,
    "LOGIN_SUCCESS_SELECTOR": _login_success_selector,
    "LOGIN_TIMEOUT": _login_timeout,
    "BROWSER_CACHE_TTL": browser_cache_ttl,
    "SESSION_COOKIE_TTL": session_cookie_ttl,
    "TOKEN_CACHE_DIR": token_cache_dir,
    "TOKEN_MAX_AGE": token_max_age,
}


def __getattr__(name: str):
    factory = _LAZY_CONSTANTS.get(name)
    if factory is not None:
        return factory()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
