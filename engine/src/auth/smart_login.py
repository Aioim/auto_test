"""
智能登录模块

提供 SmartLogin 类，支持：
- 自动缓存登录状态（基于文件锁，支持并行）
- 缓存有效性验证（基于认证 cookie 过期时间戳检查）
- 统一的登录成功等待机制（支持 SPA 选择器或 URL 变化）
- 批量执行任务、装饰器、上下文管理器等便捷用法
"""

import functools
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, cast
from uuid import uuid4

from playwright.sync_api import Browser, BrowserContext, Page, Playwright, sync_playwright

from config import settings
from core.browser_launcher import launch_browser, to_plain
from core.cache_utils import (
    StorageStateStatus,
    check_storage_state,
    get_storage_state_path,
    save_storage_state,
    wait_for_login_success,
)
from logger import logger
from pages.components.login_page import login_page
from security.credentials import default_credentials

# 常量定义
DEFAULT_LOGIN_SUCCESS_TIMEOUT = 3000  # 毫秒
DEFAULT_VIEWPORT = {"width": 1920, "height": 1080}


class SmartLogin:
    """
    智能登录类，自动管理浏览器生命周期和登录状态缓存

    注意：password 参数应为已解密的明文密码。建议调用方在使用后立即清除敏感变量。
    """

    def __init__(
        self,
        username: str,
        password: str,
        login_func: Callable[[Page, str, str], None] | None = None,
        env: str | None = None,
    ):
        """
        初始化 SmartLogin

        Args:
            username: 用户名
            password: 已解密的明文密码（不会长期持有，登录后立即清除）
            login_func: 登录函数，接受 (page, username, password) 参数，
                        默认使用 pages.components.login_page.login_page
            env: 环境标识（如 beta, prod），用于区分缓存文件，默认从 settings.env 获取
        """
        self.username = username
        self._password: str | None = password  # 临时持有，登录后清除
        self.env = env or getattr(settings, "env", "beta")
        # 默认登录函数绑定环境：旧实现直接调用 login_page(page, u, p)，
        # login_page 的 env 形参因此恒为 "beta"，prod 用的是 beta 的选择器。
        self.login_func = login_func or functools.partial(login_page, env=self.env)

        # 浏览器相关属性
        self.playwright: Playwright | None = None
        self.browser: Browser | None = None
        self.context: BrowserContext | None = None
        self.page: Page | None = None
        self.is_browser_started = False

        # 验证必要配置项
        self._validate_config()

        # 浏览器上下文参数（从配置安全读取）
        self.context_options = self._build_context_options()

    @staticmethod
    def _validate_config():
        """校验配置项完整性，防止运行时属性缺失"""
        if not hasattr(settings, "base_url") or not settings.base_url:
            raise AttributeError("settings.base_url 未配置，无法启动浏览器")
        # 可以继续添加其他必要配置校验

    @staticmethod
    def _build_context_options() -> dict[str, Any]:
        """
        安全构建浏览器上下文参数，提供合理默认值。

        注意：配置里的 viewport/geolocation 是 pydantic 模型，必须转成原生
        dict —— Playwright 的参数要走 JSON 序列化，直接传模型实例会抛
        ``Object of type ViewportConfig is not JSON serializable``。
        """
        browser_cfg = getattr(settings, "browser", None) or {}
        options = {
            "viewport": getattr(browser_cfg, "viewport", DEFAULT_VIEWPORT),
            "permissions": getattr(browser_cfg, "permissions", []),
            "geolocation": getattr(browser_cfg, "geolocation", None),
            "java_script_enabled": getattr(browser_cfg, "enable_js", True),
        }
        return {k: to_plain(v) for k, v in options.items() if v is not None}

    def _clear_password(self):
        """清除内存中的密码，降低泄露风险"""
        if hasattr(self, "_password"):
            self._password = None
            delattr(self, "_password")

    # ==================== 浏览器生命周期管理 ====================
    def start_browser(self, headless: bool | None = None):
        """
        启动浏览器。

        走统一的 ``launch_browser``：playwright 自带浏览器缺失时自动回退到
        本机 Edge / Chrome（升级依赖后忘记 ``playwright install`` 的常见情形）。

        Args:
            headless: 是否无头运行。``None``（默认）表示跟随配置
                ``settings.browser.headless``；显式传 True/False 则覆盖配置。
        """
        if self.is_browser_started:
            return
        try:
            self.playwright = sync_playwright().start()
            self.browser = launch_browser(
                self.playwright,
                headless=headless,
                extra_args=["--no-sandbox", "--disable-dev-shm-usage"],
            )
            self.is_browser_started = True
            logger.info("✅ 浏览器已启动")
        except Exception as e:
            logger.error(f"❌ 浏览器启动失败：{e}")
            self._stop_playwright_safely()
            raise

    def stop_browser(self):
        """关闭浏览器并释放资源"""
        self._close_page_safely()
        self._close_context_safely()
        if self.browser:
            try:
                self.browser.close()
                logger.info("🛑 浏览器已关闭")
            except Exception as e:
                logger.error(f"❌ 关闭浏览器失败：{e}")
        self._stop_playwright_safely()
        self.is_browser_started = False
        self._clear_password()

    def _close_page_safely(self):
        if self.page:
            try:
                self.page.close()
            except Exception as e:
                logger.warning(f"⚠️ 关闭页面失败: {e}")
            finally:
                self.page = None

    def _close_context_safely(self):
        if self.context:
            try:
                self.context.close()
            except Exception as e:
                logger.warning(f"⚠️ 关闭上下文失败: {e}")
            finally:
                self.context = None

    def _stop_playwright_safely(self):
        if self.playwright:
            try:
                self.playwright.stop()
                logger.info("🛑 Playwright 已停止")
            except Exception as e:
                logger.error(f"❌ 停止 Playwright 失败：{e}")
            finally:
                self.playwright = None

    # ==================== 登录状态缓存管理 ====================
    def _get_cache_path(self) -> Path:
        """获取当前账号/环境的缓存文件路径"""
        return get_storage_state_path(self.username, self.env)

    def load_state(self) -> bool:
        """从缓存文件加载登录状态，若有效则返回 True。

        先校验/清理缓存，**再**启动浏览器：过期或损坏的缓存不应白拉起一个
        浏览器进程，也不该因浏览器启动失败而把坏缓存留在磁盘上。
        """
        cache_path = self._get_cache_path()
        if not cache_path or not cache_path.exists():
            logger.info(f"📁 未找到缓存文件：{cache_path}")
            return False

        status = check_storage_state(cache_path, self.username, env=self.env)
        if status is StorageStateStatus.UNKNOWN:
            # 锁超时/IO 异常：无法校验不等于缓存坏了。保留文件（其他 worker
            # 可能正在用），本进程直接走重新登录。
            logger.warning(f"⚠️ 无法校验缓存（锁/IO 异常），已保留缓存并重新登录：{cache_path}")
            return False
        if status is StorageStateStatus.INVALID:
            # 缓存无效，备份后删除（此时不碰浏览器）。
            # 备份名带随机后缀：同秒并发不会再 FileExistsError / 互相覆盖。
            time_now = datetime.now().strftime("%Y%m%d%H%M%S")
            bak_path = cache_path.with_name(f"{cache_path.name}.bak.{time_now}_{uuid4().hex[:8]}")
            cache_path.rename(bak_path)
            logger.warning(f"⚠️ 缓存无效，已备份至 {bak_path}")
            return False

        if not self.is_browser_started:
            self.start_browser()

        try:
            # start_browser() 成功后 browser 必然存在（运行期前提）
            assert self.browser is not None
            self._close_page_safely()
            self._close_context_safely()
            self.context = self.browser.new_context(storage_state=str(cache_path), **self.context_options)
            self.page = self.context.new_page()
            logger.info(f"✅ 已加载账号 {self.username} 的登录状态（缓存：{cache_path.name}）")
            return True
        except Exception as e:
            logger.warning(f"⚠️ 加载缓存时出错: {e}")
            # 缓存文件可能损坏，删除并重新登录
            cache_path.unlink(missing_ok=True)
            logger.info(f"🗑️ 已删除损坏缓存文件：{cache_path}")
            return False

    def save_state(self):
        """保存当前登录状态到缓存文件"""
        # 注意：save_storage_state 接受 Page 参数，内部会获取 page.context
        if self.page:
            save_storage_state(self.page, self.username, self.env)
            logger.debug(f"💾 已保存登录状态：{self.username}@{self.env}")
        else:
            logger.warning("无法保存登录状态：页面对象不存在")

    # ==================== 登录流程 ====================
    def login(self):
        """执行实时登录（不依赖缓存）"""
        if not hasattr(self, "_password") or self._password is None:
            raise ValueError("密码不可用，请重新初始化 SmartLogin 实例")
        try:
            # 直接调用 login() 时也要求浏览器已启动（否则原实现会 AttributeError）
            assert self.browser is not None
            self._close_page_safely()
            self._close_context_safely()
            self.context = self.browser.new_context(**self.context_options)
            self.page = self.context.new_page()
            self.login_func(self.page, self.username, self._password)
            # 等待登录成功（与 login_page 共用 settings.login_timeout）
            wait_for_login_success(
                self.page,
                timeout=int(getattr(settings, "login_timeout", DEFAULT_LOGIN_SUCCESS_TIMEOUT)),
            )
            logger.info(f"✅ 账号 {self.username} 登录成功")
            # 登录成功后立即清除密码
            self._clear_password()
        except Exception as e:
            logger.error(f"❌ 登录失败：{e}")
            raise

    def smart_login(self) -> Page:
        """
        智能登录：优先尝试缓存，若无效则执行实时登录并保存缓存
        返回已登录的 Page 对象
        """
        try:
            self.start_browser()
            if not self.load_state():
                logger.info(f"🔄 缓存不可用，执行实时登录：{self.username}")
                self.login()
                self.save_state()
            # load_state()/login() 成功后 page 必然存在
            assert self.page is not None
            return self.page
        except Exception as e:
            self.stop_browser()
            raise RuntimeError(f"智能登录失败: {e}") from e

    # ==================== 任务执行便捷方法 ====================
    def execute_with_login(self, task_func: Callable[..., Any], *args, **kwargs) -> Any:
        """
        执行带登录的任务，任务完成后自动关闭浏览器

        Args:
            task_func: 任务函数，签名 (page, context, *args, **kwargs) -> Any
            *args, **kwargs: 传递给任务函数的额外参数

        Returns:
            任务函数的返回值
        """
        try:
            self.start_browser()
            page = self.smart_login()
            # smart_login() 成功后浏览器上下文必然存在
            assert self.context is not None
            result = task_func(page, self.context, *args, **kwargs)
            return result
        except Exception as e:
            logger.error(f"❌ execute_with_login 失败：{e}")
            raise
        finally:
            self.stop_browser()

    def execute_multiple_tasks(self, tasks: list[Callable[[Page, BrowserContext], Any]]) -> list[dict[str, Any]]:
        """
        批量执行多个任务，每个任务独立启动浏览器（共用账号）
        收集每个任务的结果和异常

        Args:
            tasks: 任务函数列表，每个函数签名 (page, context) -> Any

        Returns:
            结果列表，每个元素为 {"task": index, "success": bool, "result": Any, "error": str}
        """
        results = []
        for i, task in enumerate(tasks, 1):
            logger.info(f"开始执行任务 {i}/{len(tasks)}...")
            try:
                res = self.execute_with_login(task)
                results.append({"task": i, "success": True, "result": res})
                logger.info(f"任务 {i} 执行完成")
            except Exception as e:
                results.append({"task": i, "success": False, "error": str(e)})
                logger.error(f"任务 {i} 执行失败: {e}")
        return results

    # ==================== 上下文管理器支持 ====================
    def __enter__(self) -> tuple[Page, BrowserContext]:
        """支持 with 语句：自动登录并返回 (page, context)"""
        try:
            self.start_browser()
            page = self.smart_login()
            # 真实登录流程必定创建 context（测试中 monkeypatch 的假流程除外，
            # 保持既有 "未建 context 时返回 None" 的行为不变）
            return page, cast(BrowserContext, self.context)
        except Exception as e:
            self.stop_browser()
            raise RuntimeError(f"登录失败: {e}") from e

    def __exit__(self, exc_type, exc_val, exc_tb) -> Literal[False]:
        """退出 with 块时自动关闭浏览器"""
        self.stop_browser()
        return False  # 不吞异常


# ==================== 装饰器支持 ====================
def smart_login_decorator(_func: Callable[..., Any] | None = None, **smart_login_kwargs):
    """
    智能登录装饰器，自动处理登录和资源释放

    使用方式：
        @smart_login_decorator
        def my_test(page, context):
            page.goto("...")

    或带参数：
        @smart_login_decorator(username="admin", password="123", env="prod")
        def my_test(page, context):
            ...

    注意：密码应为已解密的明文，建议通过环境变量或配置管理。
    """

    def decorator(func: Callable[[Page, BrowserContext, Any], Any]) -> Callable[[Any], Any]:
        def wrapper(*args, **kwargs):
            # 获取登录凭证：优先使用装饰器参数，其次从配置系统取，
            # 且必须经 resolve_secret 处理 ENC[...]（否则会把密文填进密码框）
            username = smart_login_kwargs.get("username")
            password = smart_login_kwargs.get("password")
            if not username or not password:
                default_user, default_password = default_credentials()
                username = username or default_user
                password = password or default_password
            env = smart_login_kwargs.get("env")

            if not username or not password:
                raise ValueError("未提供用户名或密码，请通过装饰器参数或配置文件提供")

            smart_login = SmartLogin(username, password, env=env)
            with smart_login as (page, context):
                return func(page, context, *args, **kwargs)

        return wrapper

    # 处理 @smart_login_decorator 不带括号的情况
    if _func is not None:
        return decorator(_func)
    return decorator


def smart_login(username: str, password: str):
    """快捷函数：直接执行智能登录并返回 Page 对象"""
    return SmartLogin(username, password).smart_login()
