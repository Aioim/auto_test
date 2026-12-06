"""
E2E / API 测试专用 fixtures（基于 Playwright / requests）
提供：
- API 客户端相关：api_client, auth_token, authenticated_client
- 数据库相关：db
- 用户凭证：user_credentials
- Playwright 相关（如需）请另行组合
"""

from collections.abc import Generator

import pytest

from api_client import APIClient
from config import settings
from core import login_cache  # 指向上面的 login_cache 模块
from data.db_helper import DatabaseHelper, resolve_db_config
from logger import logger
from security import default_credentials


# ==================== API 客户端 fixture ====================
@pytest.fixture(scope="function")
def api_client() -> Generator[APIClient, None, None]:
    """返回 API 客户端实例，测试结束后自动关闭"""
    api_base_url = getattr(settings, "api_base_url", None)
    if not api_base_url:
        pytest.skip("api_base_url 未配置")
    # timeouts.api 的单位是毫秒（与 environments/*.yaml 一致），requests 需要秒。
    # 之前直接透传 15000，等于把超时放大成 4 小时。
    timeout = max(1, int(round(getattr(settings.timeouts, "api", 15000) / 1000)))
    client = APIClient(base_url=api_base_url, timeout=timeout)
    yield client
    client.close()


# ==================== 用户凭证 fixture ====================
@pytest.fixture(scope="function")
def user_credentials(request) -> dict[str, str]:
    """获取用户凭证，优先使用参数化传入，否则使用 settings 默认账号"""
    if hasattr(request, "param") and request.param:
        return request.param
    # 统一走配置系统：os.getenv("USERNAME") 在 Windows 上是登录用户名
    username, password = default_credentials()
    if not username or not password:
        pytest.skip("默认凭证未配置")
    return {"username": username, "password": password}


# ==================== Token 获取辅助函数 ====================
def _fetch_token(api_client: APIClient, username: str, password: str) -> str | None:
    """实时获取 token，区分 skip 与 fail"""
    login_endpoint = getattr(settings, "api_login_endpoint", None)
    if not login_endpoint:
        pytest.skip("api_login_endpoint 未配置")

    try:
        resp = api_client.post(login_endpoint, json={"username": username, "password": password})
    except Exception as e:
        pytest.fail(f"登录请求异常: {e}")

    if resp.status_code in (401, 403):
        # 环境已显式启用（api_base_url 不是模板域名）时，凭据过期/权限错误
        # 必须让用例变红；skip 会让整套 API 测试静默消失。
        pytest.fail(f"凭证无效或无权登录: {username} (HTTP {resp.status_code})")
    elif resp.status_code != 200:
        pytest.fail(f"登录失败: {resp.status_code} {resp.text}")

    token = resp.json().get("access_token")
    if not token:
        pytest.fail("登录响应中未包含 access_token")
    return token


# ==================== Token（login_cache 去重，跨进程只登录一次） ====================
@pytest.fixture(scope="function")
def auth_token_session(api_client: APIClient, user_credentials: dict[str, str]) -> str | None:
    """
    获取认证 token，支持 pytest-xdist 并行。

    scope 必须是 function：它依赖的 ``api_client`` / ``user_credentials``
    都是 function 级，session 级 fixture 依赖 function 级会直接
    ``ScopeMismatch``（此前被模块级 skipif 掩盖）。重复登录由
    ``login_cache`` 的 filelock 缓存抵消，实际开销只有一次 HTTP 请求。
    """
    username = user_credentials.get("username")
    password = user_credentials.get("password")
    if not username or not password:
        pytest.skip("缺少用户名或密码")

    # 尝试从缓存获取（filelock 保证并发安全）
    cached_token = login_cache.get_token(username)
    if cached_token:
        logger.debug(f"使用缓存的 token: {username}")
        return cached_token

    # 实时登录
    token = _fetch_token(api_client, username, password)
    login_cache.save_token(token, username)
    logger.info(f"获取并缓存新 token: {username}")
    return token


@pytest.fixture(scope="function")
def auth_token(auth_token_session: str) -> str:
    """函数级 token 代理，直接复用会话级 token"""
    return auth_token_session


@pytest.fixture(scope="function")
def authenticated_client(api_client: APIClient, auth_token: str) -> APIClient:
    """返回已自动添加认证头的 API 客户端"""
    api_client.set_auth_token(auth_token)
    return api_client


# ==================== 数据库 fixture ====================
@pytest.fixture(scope="function")
def db() -> Generator[DatabaseHelper, None, None]:
    """数据库 helper，默认在事务中执行、退出时回滚（不污染数据库）。

    连接参数来源（按优先级）：
        1. ``environments/*.yaml`` 的 ``database:`` 段
        2. ``AUTOTEST_DATABASE__HOST`` 等前缀环境变量
        3. 兼容旧写法：``DB_HOST`` / ``DB_PORT`` / ``DB_NAME`` / ``DB_USER`` / ``DB_PASSWORD``

    历史问题：只读裸 ``DB_*`` 变量，而配置文件里没有任何数据库段，
    该 fixture 因此在所有环境永远 skip。现在配置齐全就真正建立事务。
    """
    conf = resolve_db_config()
    if not conf:
        pytest.skip(
            "未配置数据库：请在 environments/*.yaml 的 database: 段填写 "
            "type/host/name/user，或设置 AUTOTEST_DATABASE__HOST 等环境变量"
        )

    db_helper = DatabaseHelper(defaults=conf)
    try:
        # transaction() 退出时回滚，避免测试数据落库
        with db_helper.transaction():
            yield db_helper
    finally:
        db_helper.close_all()
