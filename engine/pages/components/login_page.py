"""
登录页面操作封装，支持多环境配置
"""

from urllib.parse import urljoin

from playwright.sync_api import Page, TimeoutError

from config import settings
from core.cache_utils import is_login_url, wait_for_login_success
from core.screenshot import save_failure_screenshot
from logger import logger


def login_page(
    page: Page,
    username: str,
    password: str,
    env: str | None = None,
    *,
    timeout: int | None = None,
) -> None:
    """
    执行标准登录流程（可根据环境动态选择选择器）

    登录地址/选择器优先级（逐级回退）：
        1. ``settings.login_config[env]`` 里的 ``url`` / ``*_selector``
        2. ``settings.login_url``（顶层登录地址）
        3. ``settings.base_url + /login``

    Args:
        page: Playwright Page
        username: 用户名
        password: 明文密码
        env: 环境标识，默认取 ``settings.env``
        timeout: 等待登录成功的超时（毫秒），默认取 ``settings.login_timeout``

    Raises:
        RuntimeError: 未配置登录地址 / 登录表单未加载 / 提交后未检测到登录成功
    """
    env = str(env or getattr(settings, "env", "beta"))
    env_config = (getattr(settings, "login_config", None) or {}).get(env) or {}

    login_url = str(env_config.get("url") or getattr(settings, "login_url", "") or "").strip()
    if not login_url:
        base_url = str(getattr(settings, "base_url", "") or "").strip()
        if base_url:
            login_url = urljoin(base_url.rstrip("/") + "/", "login")
    if not login_url:
        raise RuntimeError(
            "未配置登录地址：请设置 settings.login_url 或 settings.base_url"
            "（也可在 environments/*.yaml 的 login_config.<env>.url 指定）"
        )

    username_sel = env_config.get("username_selector", "#username")
    password_sel = env_config.get("password_selector", "#password")
    submit_sel = env_config.get("submit_selector", "button[type=submit]")

    logger.info(f"🔐 正在登录 {env} 环境: {username}")

    # 已登录（服务端把已认证用户重定向走）时不必再跳登录页
    if not is_login_url(page.url, login_url) and _has_login_indicator(page, env_config, login_url):
        logger.info("已处于登录状态，跳过登录")
        return

    # 跳转登录页（已经在登录页则不重复导航）
    if not is_login_url(page.url, login_url):
        page.goto(login_url, wait_until="domcontentloaded")

    # 登录页可能再次 302 回站内（已登录），此时不该继续填表
    if not is_login_url(page.url, login_url) and _has_login_indicator(page, env_config, login_url):
        logger.info("已处于登录状态，跳过登录")
        return

    # 等待表单加载
    try:
        page.wait_for_selector(username_sel, state="visible", timeout=10000)
    except TimeoutError as e:
        # 可能已被重定向或页面异常，先留存现场再抛错
        # （落到 visual.screenshot_dir，避免污染当前工作目录）
        save_failure_screenshot(page, f"login_form_missing_{env}")
        raise RuntimeError(f"登录表单未加载，当前 URL: {page.url}") from e

    # 填写并提交
    page.fill(username_sel, username)
    page.fill(password_sel, password)

    # 可选：勾选“记住我”
    if env_config.get("remember_me_selector"):
        page.check(env_config["remember_me_selector"])

    page.click(submit_sel)
    logger.debug("登录表单已提交")

    # 提交后必须校验结果：旧实现 click 完就 return，密码错误/风控页也算登录成功
    try:
        wait_for_login_success(page, timeout=timeout, login_url=login_url)
    except Exception as e:
        save_failure_screenshot(page, f"login_failed_{env}")
        raise RuntimeError(f"登录未成功（当前 URL: {page.url}）") from e


def _has_login_indicator(page: Page, env_config: dict, login_url: str) -> bool:
    """页面已离开登录页且出现了「已登录」标志（头像/用户菜单）"""
    if is_login_url(page.url, login_url):
        return False
    indicator = env_config.get("logged_in_indicator", ".user-avatar")
    try:
        page.wait_for_selector(indicator, timeout=2000)
        return True
    except TimeoutError:
        return False
