"""
E2E 测试专用 fixtures（基于 Playwright）
提供：
- playwright
- browser
- context
- page
- logged_in_page
- multi_users_pages
"""

import os
from collections.abc import Generator
from typing import Any

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright

from config import settings
from core.browser_launcher import BrowserLaunchError, launch_browser, to_plain
from core.cache_utils import (
    LOGIN_FALLBACK_ENABLED,
    get_role_credentials,
    get_storage_state_path,
    is_storage_state_valid,
    save_storage_state,
    wait_for_login_success,
)
from logger import logger
from pages.components.login_page import login_page
from security import decrypt_env_key

# 修正 geolocation 配置来源
# 注意：配置里的 viewport/geolocation 是 pydantic 模型，必须转原生 dict。
# 历史上这里直接传模型实例，Playwright 会抛
# ``Object of type ViewportConfig is not JSON serializable``
# ——因为 tests/e2e 下一直没有测试文件，这个错误从未被触发过。
CONTEXT_KWARGS = {
    "viewport": to_plain(getattr(settings.browser, "viewport", {"width": 1920, "height": 1080})),
    "permissions": getattr(settings.browser, "permissions", ["geolocation", "notifications", "clipboard-read"]),
    "geolocation": to_plain(getattr(settings.browser, "geolocation", {"latitude": 31.2304, "longitude": 121.4737})),
}


# ==================== Playwright 基础 fixtures ====================
@pytest.fixture(scope="session")
def playwright():
    with sync_playwright() as p:
        yield p


@pytest.fixture(scope="session")
def browser(playwright):
    """
    启动浏览器（会话级别）。

    浏览器查找顺序：``browser.channel``（若配置了）→ playwright 自带浏览器
    → 本机 Edge → 本机 Chrome。升级 playwright 包后若忘记 ``playwright install``，
    这里会自动回退到本机通道，而不是让整个 e2e 套装直接起不来。
    全部失败才 exit（并给出可执行的修复命令）。
    """
    try:
        browser = launch_browser(playwright)
    except BrowserLaunchError as e:
        pytest.exit(str(e), returncode=1)

    # close 放在 finally：用例内部异常不应被 setup 的 try/except 吞成 pytest.exit
    try:
        yield browser
    finally:
        browser.close()


@pytest.fixture(scope="function")
def context(browser: Browser) -> Generator[BrowserContext, Any, None]:
    """创建浏览器上下文（函数级别，隔离 cookies/storage）"""
    context = browser.new_context(**CONTEXT_KWARGS)
    yield context
    context.close()


@pytest.fixture(scope="function")
def page(context: BrowserContext) -> Generator[Page, Any, None]:
    """创建页面对象"""
    page = context.new_page()
    page.set_default_timeout(settings.timeouts.page_load)
    yield page


# ==================== 已登录页面 fixture ====================
@pytest.fixture(scope="function")
def logged_in_page(browser: Browser, request) -> Generator[Page, Any, None]:
    """
    返回已登录的 Page 对象。
    优先从缓存恢复，若缓存无效且允许回退则实时登录。
    可通过 request.param 传入自定义凭证字典。
    """
    # 获取凭证
    if hasattr(request, "param") and request.param:
        username = request.param.get("username")
        password = request.param.get("password")
    else:
        username = os.getenv("USERNAME")
        password = decrypt_env_key("PASSWORD")

    if not username or not password:
        pytest.skip("缺少用户名或密码")

    base_url = getattr(settings, "base_url", None)
    if not base_url:
        pytest.skip("settings 中未配置 base_url")

    storage_path = get_storage_state_path(username)

    # 尝试从缓存恢复
    if storage_path and is_storage_state_valid(storage_path):
        context = browser.new_context(storage_state=str(storage_path), **CONTEXT_KWARGS)
        page = context.new_page()
        page.set_default_timeout(settings.timeouts.page_load)
        logger.info(f"从缓存恢复登录态: {storage_path}")
        yield page
        context.close()
        return

    # 缓存无效，检查是否允许回退
    if not LOGIN_FALLBACK_ENABLED:
        pytest.fail(
            f"登录缓存无效且 fallback 登录已禁用，请运行:\n"
            f"python scripts/generate_login_state.py --username {username} --password <password> --env {settings.ENV}"
        )

    # 实时登录
    logger.info(f"缓存无效，实时登录: {username}")
    context = browser.new_context(**CONTEXT_KWARGS)
    page = context.new_page()
    page.set_default_timeout(settings.timeouts.page_load)
    try:
        login_page(page, username, password)
        wait_for_login_success(page)
        save_storage_state(page, username)
        yield page
    except Exception as e:
        pytest.fail(f"实时登录失败: {e}")
    finally:
        context.close()


# ==================== 多角色页面 fixture ====================
@pytest.fixture(scope="function")
def multi_users_pages(browser: Browser, request) -> Generator[dict[str, Page], Any, None]:
    """
    为多个角色创建独立的已登录页面对象。
    支持两种输入方式（通过 request.param）：
    1. multi_users: {角色名: {username, password}}
    2. roles: {角色名: 角色key}，从环境变量获取凭证
    """
    base_url = getattr(settings, "base_url", None)
    if not base_url:
        pytest.skip("settings 中未配置 base_url")

    param = request.param if hasattr(request, "param") else {}
    multi_users = param.get("multi_users")
    if multi_users is None:
        roles = param.get("roles")
        if roles:
            multi_users = {role_name: get_role_credentials(role_key) for role_name, role_key in roles.items()}

    if not multi_users:
        pytest.skip("multi_users_pages 需要 multi_users 或 roles 参数")

    contexts: dict[str, BrowserContext] = {}
    pages: dict[str, Page] = {}
    failed: list[str] = []

    try:
        for role, creds in multi_users.items():
            username = creds.get("username")
            password = creds.get("password")
            if not username or not password:
                failed.append(f"{role}: 缺少用户名或密码")
                continue

            storage_path = get_storage_state_path(username)
            context: BrowserContext | None = None
            try:
                if storage_path and is_storage_state_valid(storage_path):
                    context = browser.new_context(storage_state=str(storage_path), **CONTEXT_KWARGS)
                    page = context.new_page()
                    logger.info(f"角色 '{role}' 从缓存恢复登录态")
                elif LOGIN_FALLBACK_ENABLED:
                    logger.info(f"角色 '{role}' 缓存无效，实时登录")
                    context = browser.new_context(**CONTEXT_KWARGS)
                    page = context.new_page()
                    login_page(page, username, password)
                    wait_for_login_success(page)
                    save_storage_state(page, username)
                    logger.info(f"角色 '{role}' 实时登录成功并保存缓存")
                else:
                    failed.append(f"{role}: 缓存无效且 fallback 禁用")
                    continue

                page.set_default_timeout(settings.timeouts.page_load)
                contexts[role] = context
                pages[role] = page

            except Exception as e:
                logger.error(f"角色 '{role}' 登录失败: {e}")
                failed.append(f"{role} ({username}) - {e}")
                if context:
                    context.close()

        if failed:
            pytest.fail("以下角色登录失败：\n" + "\n".join(failed))

        yield pages

    finally:
        # 确保所有已创建的上下文都被关闭
        for ctx in contexts.values():
            ctx.close()
