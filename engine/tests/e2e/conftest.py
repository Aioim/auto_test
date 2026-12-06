"""
E2E 测试专用 fixtures（基于 Playwright）
提供：
- playwright
- browser
- context
- page
- error_monitor
- logged_in_page
- multi_users_pages

注意：浏览器不可用时**跳过**（不是让整个测试会话 exit），否则单元测试会被
一个缺失的浏览器二进制一起拖死。需要硬失败时用 `-W error` 或 CI 里单独检查。
"""

import shutil
from collections.abc import Generator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from playwright.sync_api import Browser, BrowserContext, Page

from config import PROJECT_ROOT, settings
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
from monitoring import ErrorMonitor
from pages.components.login_page import login_page
from security import default_credentials


# ==================== 上下文参数（每次现取，随 --env 热重载） ====================
def context_kwargs() -> dict[str, Any]:
    """把配置转成 Playwright new_context 参数。

    历史问题：这里原来在**导入时**就算了 CONTEXT_KWARGS，`pytest --env prod`
    重载配置后仍然是旧环境的视口/地理定位。改为每次创建上下文时现取。

    另外配置里的 viewport/geolocation 是 pydantic 模型，必须转原生 dict，
    否则 Playwright 会抛 ``Object of type ViewportConfig is not JSON serializable``。
    """
    return {
        "viewport": to_plain(getattr(settings.browser, "viewport", {"width": 1920, "height": 1080})),
        "permissions": getattr(settings.browser, "permissions", ["geolocation", "notifications", "clipboard-read"]),
        "geolocation": to_plain(getattr(settings.browser, "geolocation", {"latitude": 31.2304, "longitude": 121.4737})),
        # browser.enable_js 之前只有声明没人消费，这里真正落到上下文参数上
        "java_script_enabled": getattr(settings.browser, "enable_js", True),
        "locale": getattr(settings.browser, "locale", None),
    }


# ==================== 可选产物目录（消费 video_recording / enable_network_tracing） ====================
def _output_dir(kind: str) -> Path:
    target = PROJECT_ROOT / "output" / kind
    target.mkdir(parents=True, exist_ok=True)
    return target


def _video_mode() -> str:
    """把 video_recording 归一化成 always / failed / off"""
    raw = str(getattr(settings, "video_recording", "failed") or "off").strip().lower()
    if raw in ("always", "on", "true", "1"):
        return "always"
    if raw in ("failed", "retain-on-failure", "on-failure"):
        return "failed"
    return "off"


@pytest.fixture(scope="session")
def video_supported(browser: Browser) -> bool:
    """探测当前 Playwright 是否真的能录制视频。

    录制依赖 playwright 自带 ffmpeg；只装了 ``playwright install chromium``
    的机器上（或 ffmpeg 版本与 playwright 包不匹配时，例如包要 ffmpeg-1011
    而本地只有 ffmpeg-1013）``new_page()`` 会直接抛
    "Executable doesn't exist ... ffmpeg"。

    这里用一个一次性 context 真跑一遍探测，而不是猜目录名 —— 猜目录名对
    版本不匹配的情况会误判（目录在、可执行文件不对），仍然把 e2e 打红。
    """
    probe_dir = _output_dir("videos") / "_probe"
    probe_dir.mkdir(parents=True, exist_ok=True)
    try:
        probe = browser.new_context(record_video_dir=str(probe_dir))
        try:
            probe.new_page()
        finally:
            probe.close()
        return True
    except Exception as e:
        logger.warning(
            "浏览器不支持录制视频（通常是缺 ffmpeg），本次 e2e 不录制: %s。"
            "需要视频请执行: python -m playwright install ffmpeg",
            str(e).splitlines()[0],
        )
        return False
    finally:
        shutil.rmtree(probe_dir, ignore_errors=True)


def _effective_video_mode(supported: bool) -> str:
    mode = _video_mode()
    if mode != "off" and not supported:
        return "off"
    return mode


def _memory_guard() -> None:
    """消费 ``resource_cleanup.max_memory_mb``：超限时告警，便于发现内存泄漏。

    这是一个"提醒"而不是硬限制：单个用例把浏览器内存打过阈值通常意味着
    上下文/页面没释放，值得在日志里留痕，但不应该让用例失败。
    """
    try:
        limit = int(settings.get("resource_cleanup.max_memory_mb") or 0)
    except (TypeError, ValueError):
        return
    if limit <= 0:
        return
    try:
        import psutil

        used_mb = psutil.Process().memory_info().rss / (1024 * 1024)
    except Exception:  # psutil 缺失或读取失败都不影响用例
        return
    if used_mb > limit:
        logger.warning(
            "当前进程内存 %.0fMB 超过 resource_cleanup.max_memory_mb=%d，请检查页面/上下文是否及时释放",
            used_mb,
            limit,
        )


def _node_slug(node) -> str:
    """把 nodeid 变成安全的目录名"""
    raw = getattr(node, "nodeid", "unknown")
    return "".join(c if (c.isalnum() or c in "-_.") else "_" for c in raw)[:120]


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """记录每个阶段的结果，供 fixture 决定"失败才保留"的产物如何处置"""
    outcome = yield
    rep = outcome.get_result()
    setattr(item, f"rep_{rep.when}", rep)


def _test_failed(item) -> bool:
    """setup/call/teardown 任一阶段失败都算失败。

    旧实现只看 ``rep_call``：fixture（浏览器启动、登录）在 setup 失败时
    rep_call 根本不存在，trace 不落盘、失败视频还会被当成"通过"删除。
    """
    for phase in ("setup", "call", "teardown"):
        rep = getattr(item, f"rep_{phase}", None)
        if rep is not None and rep.failed:
            return True
    return False


# ==================== Playwright 基础 fixtures ====================
# 注意：`playwright` fixture 定义在 tests/conftest.py（全项目共用一个
# sync_playwright 会话）。同一线程里嵌套两个 sync_playwright 会直接报错，
# 而 tests/unit/test_base_page.py 也要用浏览器 —— 共享一个实例才能
# `pytest tests` 整体跑通（此前 e2e 没有用例，所以从未暴露）。


@pytest.fixture(scope="session")
def browser(playwright):
    """
    启动浏览器（会话级别）。

    浏览器查找顺序：``browser.channel``（若配置了）→ playwright 自带浏览器
    → 本机 Edge → 本机 Chrome。升级 playwright 包后若忘记 ``playwright install``，
    这里会自动回退到本机通道，而不是让整个 e2e 套装直接起不来。
    """
    try:
        browser = launch_browser(playwright)
    except BrowserLaunchError as e:
        pytest.skip(f"无法启动浏览器，e2e 用例已跳过: {e}")

    # close 放在 finally：用例内部异常不应被 setup 的 try/except 吞成 pytest.exit
    try:
        yield browser
    finally:
        browser.close()


@pytest.fixture(scope="function")
def context(browser: Browser, request, video_supported: bool) -> Generator[BrowserContext, Any, None]:
    """创建浏览器上下文（函数级别，隔离 cookies/storage）

    同时消费两个此前"只声明不生效"的配置：
    * ``video_recording``：always 全量录制；failed 只保留失败用例的视频
    * ``enable_network_tracing``：失败时保存 trace（Playwright trace viewer 可看）
    """
    kwargs = context_kwargs()
    slug = _node_slug(request.node)
    video_mode = _effective_video_mode(video_supported)
    video_dir = _output_dir("videos") / slug
    if video_mode != "off":
        video_dir.mkdir(parents=True, exist_ok=True)
        kwargs["record_video_dir"] = str(video_dir)

    context = browser.new_context(**kwargs)

    tracing = bool(getattr(settings, "enable_network_tracing", False))
    if tracing:
        context.tracing.start(screenshots=True, snapshots=True, sources=False)

    try:
        yield context
    finally:
        failed = _test_failed(request.node)

        if tracing:
            trace_path = _output_dir("traces") / f"{slug}_{uuid4().hex[:6]}.zip"
            try:
                if failed:
                    context.tracing.stop(path=str(trace_path))
                    logger.info(f"已保存 trace: {trace_path}")
                else:
                    context.tracing.stop()
            except Exception as e:  # trace 失败不应掩盖真正的用例失败
                logger.warning(f"停止 trace 失败: {e}")

        context.close()

        # failed 模式：通过的用例把视频删掉，只留失败现场
        if video_mode == "failed" and not failed:
            shutil.rmtree(video_dir, ignore_errors=True)

        # resource_cleanup.max_memory_mb：本用例结束后检查进程内存是否越界
        _memory_guard()


@pytest.fixture(scope="function")
def page(context: BrowserContext, request) -> Generator[Page, Any, None]:
    """创建页面对象"""
    page = context.new_page()
    page.set_default_timeout(settings.timeouts.page_load)
    yield page
    if not page.is_closed():
        page.close()


# ==================== 错误监控（可选） ====================
@pytest.fixture(scope="function")
def error_monitor(page: Page) -> Generator[ErrorMonitor, Any, None]:
    """可选的页面错误监控：在用例签名里声明即启用。

    收集弹窗 / console error / 请求失败，默认不截图、不自动失败；
    需要断言时自行读取 ``monitor.check_errors()["has_error"]``。
    """
    monitor = ErrorMonitor(
        page=page,
        screenshot_on_error=False,
        func_name="e2e",
        log_immediately=True,
    )
    try:
        yield monitor
    finally:
        monitor.clear()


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
        # 统一走配置系统：os.getenv("USERNAME") 在 Windows 上是登录用户名
        username, password = default_credentials()

    if not username or not password:
        pytest.skip("缺少用户名或密码")

    base_url = getattr(settings, "base_url", None)
    if not base_url:
        pytest.skip("settings 中未配置 base_url")

    storage_path = get_storage_state_path(username)

    # 尝试从缓存恢复
    if storage_path and is_storage_state_valid(storage_path):
        context = browser.new_context(storage_state=str(storage_path), **context_kwargs())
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
            f"python scripts/generate_login_state.py --username {username} --password <password> --env {settings.env}"
        )

    # 实时登录
    logger.info(f"缓存无效，实时登录: {username}")
    context = browser.new_context(**context_kwargs())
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
                    context = browser.new_context(storage_state=str(storage_path), **context_kwargs())
                    page = context.new_page()
                    logger.info(f"角色 '{role}' 从缓存恢复登录态")
                elif LOGIN_FALLBACK_ENABLED:
                    logger.info(f"角色 '{role}' 缓存无效，实时登录")
                    context = browser.new_context(**context_kwargs())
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
