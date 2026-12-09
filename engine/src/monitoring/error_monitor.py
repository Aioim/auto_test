"""
Playwright 错误监控装饰器（优化版 v2，依赖 ScreenshotHelper）

提供错误监控能力：捕获页面弹窗、控制台错误、请求失败、页面自定义错误元素。
截图功能完全委托给 ScreenshotHelper，实现统一管理。

P0/P1 修复：
- 移除失效的 selector_timeout 参数
- 明确 auto_continue_after_screenshot 与 raise_on_error 的优先级
- 使用批量 evaluate 检查错误元素，性能提升
- 支持错误忽略模式（正则）
- 支持交互模式与自动继续模式

v2 优化：
- 增加 log_immediately 参数，实时输出错误信息，消除反馈延迟
- 修复 check_errors 重复调用时仅截一次图的问题
- 增加 fast_screenshot 选项，使用视口截图提升速度
- 优化监听器移除的异常处理，避免误捕获

P2 修复：
- dialog 监听默认只记录，不再无条件 accept（避免抢在 BasePage.expect_dialog 之前）；
  需要自动放行时显式传 auto_accept_dialogs=True
- check_errors 增加消费游标：旧错误不会让 has_error 持续为 True
- 同一错误只截图一次；截图文件按 max_screenshots 保留最近 N 份
"""

import re
import time
import traceback
from collections import deque
from collections.abc import Callable
from functools import wraps
from pathlib import Path
from typing import Any

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from core.screenshot import ScreenshotHelper, ScreenshotMetadata, ScreenshotType
from logger import logger


class ErrorMonitor:
    """
    错误监控器，用于捕获页面各类错误

    依赖 ScreenshotHelper 实现截图，功能丰富（全屏/元素/高亮、元数据、Allure 集成）
    """

    def __init__(
        self,
        page: Page,
        screenshot_helper: ScreenshotHelper | None = None,
        screenshot_on_error: bool = True,
        screenshot_dir: str = "errors",
        func_name: str = "unknown",
        max_errors: int = 100,
        ignore_errors: list[str] | None = None,
        interactive_mode: bool = False,
        auto_continue_after_screenshot: bool = False,
        log_immediately: bool = False,  # 新增：是否实时输出错误日志
        fast_screenshot: bool = False,  # 新增：是否使用快速截图模式（视口截图）
        auto_accept_dialogs: bool = False,  # 新增：默认只记录，不抢在 expect_dialog 前 accept
        max_screenshots: int = 20,  # 新增：错误截图保留数量上限（最近 N 份）
        monitor_dialogs: bool = False,  # 新增：是否注册 dialog 监听
    ):
        """
        初始化错误监控器

        Args:
            page: Playwright Page 对象
            screenshot_helper: 可选的 ScreenshotHelper 实例（推荐传入）
            screenshot_on_error: 是否在错误时截图
            screenshot_dir: 截图保存目录（仅在未提供 screenshot_helper 时生效）
            func_name: 被监控的函数名，用于日志和截图标签
            max_errors: 每种类型最多记录的错误数量（防止内存溢出）
            ignore_errors: 忽略的错误消息模式列表（支持正则表达式字符串）
            interactive_mode: 交互模式，出现错误时暂停并等待用户按键继续
            auto_continue_after_screenshot: 自动继续模式，截图后自动继续执行（不抛出异常，优先级高于 raise_on_error）
            log_immediately: 是否在监听到错误时立即打印日志（减少反馈延迟）
            fast_screenshot: 使用视口截图代替全页截图，提升截图速度
            auto_accept_dialogs: 是否自动 accept 所有 dialog。默认 False，只记录不处理，
                避免抢在 ``BasePage.expect_dialog`` 之前把 confirm 变成 True、prompt 变成空串。
                独占 page 且不自行处理弹窗的脚本再显式打开。
            max_screenshots: 错误截图最多保留的份数（按截图时间淘汰最旧的）
            monitor_dialogs: 是否注册 dialog 监听。默认 False：Playwright 在
                **没有任何 dialog 监听器**时会自动 dismiss，未预期弹窗不会把页面卡死；
                只有确实要记录弹窗（且能接受自行处理）时才打开。
        """
        self.page = page
        self.func_name = func_name
        self.max_errors = max_errors
        self.ignore_patterns = [re.compile(pattern) for pattern in (ignore_errors or [])]
        self.interactive_mode = interactive_mode
        self.auto_continue_after_screenshot = auto_continue_after_screenshot
        self.log_immediately = log_immediately
        self.fast_screenshot = fast_screenshot
        self.auto_accept_dialogs = auto_accept_dialogs
        self.monitor_dialogs = monitor_dialogs
        self.max_screenshots = max(1, max_screenshots)

        # 错误记录容器（使用 deque 限制最大长度）
        self.dialogs: deque = deque(maxlen=max_errors)
        self.console_errors: deque = deque(maxlen=max_errors)
        self.failed_requests: deque = deque(maxlen=max_errors)

        # 消费游标：只有上次 check_errors 之后新增的错误才算 has_error
        self._pending_error_count = 0
        self._latest_error_type = "PageError"
        # 已检查过的页面错误元素签名，避免同一错误反复触发截图
        self._seen_page_errors: set[tuple[str, str]] = set()
        # 本实例产生的截图文件（只淘汰自己截的图）
        self._screenshot_files: deque = deque()

        # 截图相关
        self.screenshot_on_error = screenshot_on_error
        self.screenshot_helper = screenshot_helper
        self.screenshot_taken = False
        self.screenshot_metadata: ScreenshotMetadata | None = None

        # 如果启用了截图但未提供 helper，则创建默认实例
        if self.screenshot_on_error and self.screenshot_helper is None:
            self.screenshot_helper = ScreenshotHelper(
                page=page,
                screenshot_dir=screenshot_dir,
                auto_cleanup=True,
                max_screenshots=self.max_screenshots,
                enable_allure=True,
                context_tags={"func": func_name},
            )
            logger.debug(f"Created default ScreenshotHelper for {func_name}")

        # 保存事件处理器引用，便于移除
        self._dialog_handler = self._create_dialog_handler()
        self._console_handler = self._create_console_handler()
        self._request_failed_handler = self._create_request_failed_handler()

        self._setup_listeners()

    def _should_ignore(self, text: str) -> bool:
        """判断是否应该忽略该错误消息"""
        for pattern in self.ignore_patterns:
            if pattern.search(text):
                logger.debug(f"Ignoring error matching pattern '{pattern.pattern}': {text[:100]}")
                return True
        return False

    def _maybe_accept_dialog(self, dialog) -> None:
        """处理已被监听的弹窗：开启 auto_accept 时接受，否则 dismiss。

        只要注册了 dialog 监听器，Playwright 就不再自动 dismiss；因此这个
        分支必须产生 accept/dismiss，否则页面会卡在弹窗上直到超时。
        """
        if not self.monitor_dialogs:
            return
        try:
            if self.auto_accept_dialogs:
                dialog.accept()
                logger.debug("弹窗已自动接受")
            else:
                dialog.dismiss()
                logger.debug("弹窗已自动取消（仅记录模式）")
        except Exception as e:
            logger.error(f"接受弹窗失败：{e}")

    def _create_dialog_handler(self):
        """创建对话框事件处理器（仅记录，不截图，因为原生弹窗无法被截图捕获）"""

        def on_dialog(dialog):
            dialog_info = {"type": dialog.type, "message": dialog.message, "timestamp": time.time()}
            if self._should_ignore(dialog.message):
                self._maybe_accept_dialog(dialog)
                return

            self.dialogs.append(dialog_info)
            self._pending_error_count += 1
            self._latest_error_type = f"Dialog_{dialog.type}"

            # 实时日志输出（若启用）
            if self.log_immediately:
                logger.warning(f"⚠️ [实时] 检测到弹窗 [{dialog.type}]: {dialog.message}")
            else:
                logger.debug(f"检测到弹窗 [{dialog.type}]: {dialog.message}")

            # 默认只记录；需要独占 page 并自动放行时才显式开启 auto_accept_dialogs。
            # 这样 BasePage.expect_dialog 注册的 once 监听器仍能拿到真实 dialog。
            self._maybe_accept_dialog(dialog)

        return on_dialog

    def _create_console_handler(self):
        """创建控制台事件处理器"""

        def on_console(msg):
            if msg.type not in ("error", "warning"):
                return

            error_info = {"type": msg.type, "text": msg.text, "timestamp": time.time()}

            if self._should_ignore(msg.text):
                return

            self.console_errors.append(error_info)
            self._pending_error_count += 1
            self._latest_error_type = "ConsoleError"

            if self.log_immediately:
                logger.warning(f"⚠️ [实时] 控制台 {msg.type}: {msg.text}")
            else:
                logger.debug(f"控制台 {msg.type}: {msg.text}")

        return on_console

    def _create_request_failed_handler(self):
        """创建请求失败事件处理器"""

        def on_request_failed(request):
            failure = request.failure
            error_text = f"{request.url} - {failure}"
            if self._should_ignore(error_text):
                return

            error_info = {"url": request.url, "failure": failure, "timestamp": time.time()}
            self.failed_requests.append(error_info)
            self._pending_error_count += 1
            self._latest_error_type = "RequestFailed"

            if self.log_immediately:
                logger.warning(f"⚠️ [实时] 请求失败：{request.url} - {failure}")
            else:
                logger.debug(f"请求失败：{request.url} - {failure}")

        return on_request_failed

    def _setup_listeners(self):
        """设置事件监听器"""
        # dialog 默认不监听：注册监听器会禁用 Playwright 的自动 dismiss，
        # 未预期弹窗会让后续动作等到超时（见 monitor_dialogs 参数说明）
        if self.monitor_dialogs:
            self.page.on("dialog", self._dialog_handler)
        self.page.on("console", self._console_handler)
        self.page.on("requestfailed", self._request_failed_handler)
        logger.debug(f"ErrorMonitor 监听器已设置 (func={self.func_name})")

    def remove_listeners(self):
        """移除事件监听器，防止泄漏"""
        try:
            if self.monitor_dialogs:
                self.page.remove_listener("dialog", self._dialog_handler)
            self.page.remove_listener("console", self._console_handler)
            self.page.remove_listener("requestfailed", self._request_failed_handler)
            logger.debug(f"ErrorMonitor 监听器已移除 (func={self.func_name})")
        except PlaywrightError as e:
            # 页面已关闭等正常情况，静默处理
            if "closed" in str(e).lower() or "target" in str(e).lower():
                logger.debug(f"页面已关闭，监听器移除时忽略异常: {e}")
            else:
                logger.warning(f"移除监听器时发生 Playwright 异常: {e}")
        except Exception as e:
            # 其他未知异常，记录警告但不抛出
            logger.warning(f"移除监听器时发生未预期异常: {e}")

    def _take_error_screenshot(self, error_type: str, error_message: str = "") -> ScreenshotMetadata | None:
        """
        使用 ScreenshotHelper 截取错误截图

        支持快速模式（视口截图），提升截图速度。
        """
        if not self.screenshot_on_error or self.screenshot_helper is None:
            return None

        if self.screenshot_taken:
            logger.debug("本次检查已截取过截图，跳过重复截图")
            return self.screenshot_metadata

        try:
            screenshot_type = ScreenshotType.VIEWPORT if self.fast_screenshot else ScreenshotType.FULL_PAGE
            metadata = self.screenshot_helper.take_error_screenshot(
                error_type=error_type,
                func_name=self.func_name,
                error_message=error_message[:200] if error_message else None,
                screenshot_type=screenshot_type,
                additional_tags={"source": "error_monitor", "fast": str(self.fast_screenshot)},
                add_timestamp=True,
            )
            self.screenshot_taken = True
            self.screenshot_metadata = metadata
            self._remember_screenshot_file(metadata.filepath)
            logger.info(f"📸 错误截图已保存：{metadata.name} ({metadata.size} bytes)")
            return metadata
        except Exception as e:
            logger.error(f"截图失败：{e}\n{traceback.format_exc()}")
            return None

    def _remember_screenshot_file(self, filepath: str | Path) -> None:
        """登记截图文件并淘汰超出上限的最旧文件（只清理本实例截的图）"""
        path = Path(filepath)
        self._screenshot_files.append(path)
        while len(self._screenshot_files) > self.max_screenshots:
            oldest = self._screenshot_files.popleft()
            try:
                oldest.unlink(missing_ok=True)
                logger.debug(f"已清理旧错误截图: {oldest}")
            except OSError as e:
                logger.warning(f"清理旧错误截图失败 {oldest}: {e}")

    def check_errors(
        self,
        error_selectors: list[str] | None = None,
    ) -> dict[str, Any]:
        """
        检查各类错误（不再支持 selector_timeout，因为使用批量 evaluate 无超时）

        ``has_error`` 只反映**上次调用之后新出现**的错误：已消费过的旧错误仍保留在
        返回的列表中，但不会让后续轮次持续为 True。同一错误也只会在首次发现时截图。

        Args:
            error_selectors: 页面上错误元素的 CSS 选择器列表

        Returns:
            包含所有错误信息的字典
        """
        # 本轮截图结果只属于本轮，避免把上一轮路径重复上报
        self.screenshot_taken = False
        self.screenshot_metadata = None

        # 消费游标：取走并清零待消费计数，本轮之后才到的错误留给下一轮
        new_recorded_errors = self._pending_error_count
        self._pending_error_count = 0

        logger.debug(f"开始检查错误 (func={self.func_name})...")

        # 收集页面错误元素（一次性 evaluate，性能最优）
        page_errors: list[dict[str, str]] = []
        if error_selectors:
            try:
                js_code = """
                (selectors) => {
                    const results = [];
                    for (const selector of selectors) {
                        const elements = document.querySelectorAll(selector);
                        if (elements.length > 0) {
                            const texts = Array.from(elements).map(el => el.textContent || '').join(' | ');
                            results.push({ selector: selector, text: texts });
                        }
                    }
                    return results;
                }
                """
                page_errors = self.page.evaluate(js_code, error_selectors) or []
                for err in page_errors:
                    logger.warning(f"发现页面错误元素 [{err['selector']}]: {err['text'][:100]}")
            except Exception as e:
                logger.warning(f"检查页面错误元素失败：{e}")

        # 页面错误元素每次都会重新计算；只有内容/选择器组合首次出现才算新错误
        new_page_errors: list[dict[str, str]] = []
        for err in page_errors:
            signature = (err["selector"], err["text"])
            if signature not in self._seen_page_errors:
                self._seen_page_errors.add(signature)
                new_page_errors.append(err)

        has_any_error = new_recorded_errors > 0 or bool(new_page_errors)

        # 只有新错误才截图；同一批错误在下一次调用不会再触发
        if has_any_error:
            error_type = self._latest_error_type if new_recorded_errors else "PageError"
            error_msg = self.format_error_message(
                {
                    "dialogs": self.dialogs,
                    "console_errors": self.console_errors,
                    "failed_requests": self.failed_requests,
                    "page_errors": page_errors,
                }
            )
            self._take_error_screenshot(error_type=error_type, error_message=error_msg)

        result = {
            "dialogs": list(self.dialogs),
            "console_errors": list(self.console_errors),
            "failed_requests": list(self.failed_requests),
            "page_errors": page_errors,
            "screenshot": self.screenshot_metadata.name if self.screenshot_metadata else None,
            "screenshot_path": self.screenshot_metadata.filepath if self.screenshot_metadata else None,
            "has_error": has_any_error,
            "new_error_count": new_recorded_errors + len(new_page_errors),
        }

        # 交互模式：如果有错误且未自动继续，则等待用户确认
        if has_any_error and self.interactive_mode and not self.auto_continue_after_screenshot:
            input("\n⚠️ 检测到错误，截图已保存。按 Enter 继续执行...")

        logger.debug(f"错误检查完成：has_error={has_any_error}, screenshot={result['screenshot']}")
        return result

    def format_error_message(self, errors: dict[str, Any]) -> str:
        """格式化错误信息，生成清晰的错误报告"""
        error_summary = []

        if errors.get("dialogs"):
            dialog_types = [d["type"] for d in errors["dialogs"]]
            error_summary.append(f"弹窗：{len(errors['dialogs'])} 个 ({', '.join(set(dialog_types))})")

        if errors.get("console_errors"):
            error_count = sum(1 for e in errors["console_errors"] if e["type"] == "error")
            warning_count = sum(1 for e in errors["console_errors"] if e["type"] == "warning")
            error_summary.append(f"控制台：{error_count} 个错误，{warning_count} 个警告")

        if errors.get("failed_requests"):
            error_summary.append(f"失败请求：{len(errors['failed_requests'])} 个")

        if errors.get("page_errors"):
            error_summary.append(f"页面错误元素：{len(errors['page_errors'])} 个")

        return ", ".join(error_summary) if error_summary else "无错误"

    def clear(self):
        """清理数据并移除监听器（实例不可再用）"""
        logger.debug(f"清理 ErrorMonitor (func={self.func_name})...")
        self.remove_listeners()
        self.dialogs.clear()
        self.console_errors.clear()
        self.failed_requests.clear()
        self._pending_error_count = 0
        self._latest_error_type = "PageError"
        self._seen_page_errors.clear()
        self._screenshot_files.clear()
        self.screenshot_taken = False
        self.screenshot_metadata = None

    # 上下文管理器支持
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.clear()


def monitor_errors(
    page: Page,
    error_selectors: list[str] | None = None,
    raise_on_error: bool = True,
    screenshot_on_error: bool = True,
    screenshot_dir: str = "errors",
    interactive_mode: bool = False,
    auto_continue_after_screenshot: bool = False,
    max_errors: int = 100,
    ignore_errors: list[str] | None = None,
    screenshot_helper: ScreenshotHelper | None = None,
    log_immediately: bool = False,  # 新增
    fast_screenshot: bool = False,  # 新增
    auto_accept_dialogs: bool = False,
    max_screenshots: int = 20,
    monitor_dialogs: bool = False,
):
    """
    错误监控装饰器工厂

    Args:
        page: Playwright Page 对象
        error_selectors: 页面上错误元素的 CSS 选择器列表
        raise_on_error: 检测到错误时是否抛出 AssertionError（如果 auto_continue_after_screenshot=True，则忽略此参数）
        screenshot_on_error: 检测到错误时是否截图
        screenshot_dir: 截图保存目录（仅在未提供 screenshot_helper 时生效）
        interactive_mode: 交互模式，出现错误时等待用户确认
        auto_continue_after_screenshot: 自动继续模式，检测到页面错误时截图后不抛异常
            （优先级高于 raise_on_error）。**只作用于检测到的页面错误**：
            被测函数自身抛出的任何异常（含 AssertionError）一律原样上抛。
        max_errors: 每种类型最多记录的错误数量
        ignore_errors: 忽略的错误消息模式列表（正则表达式字符串）
        screenshot_helper: 可选的 ScreenshotHelper 实例（推荐传入）
        log_immediately: 是否在监听到错误时立即打印日志（消除反馈延迟）
        fast_screenshot: 使用视口截图代替全页截图，提升速度
        auto_accept_dialogs: 是否自动 accept 所有 dialog；默认 False，只记录
        max_screenshots: 错误截图最多保留的份数（最近 N 份）

    Returns:
        装饰器函数
    """

    def decorator(func: Callable):
        @wraps(func)
        def wrapper(*args, **kwargs):
            logger.info(f"🔍 开始监控函数：{func.__name__}")

            monitor = ErrorMonitor(
                page=page,
                screenshot_helper=screenshot_helper,
                screenshot_on_error=screenshot_on_error,
                screenshot_dir=screenshot_dir,
                func_name=func.__name__,
                max_errors=max_errors,
                ignore_errors=ignore_errors,
                interactive_mode=interactive_mode,
                auto_continue_after_screenshot=auto_continue_after_screenshot,
                log_immediately=log_immediately,
                fast_screenshot=fast_screenshot,
                auto_accept_dialogs=auto_accept_dialogs,
                max_screenshots=max_screenshots,
                monitor_dialogs=monitor_dialogs,
            )

            try:
                # 被测函数的异常必须原样上抛：吞掉断言失败等于把"失败"变成
                # "通过"。这里只补一张现场截图，不改变异常语义。
                try:
                    result = func(*args, **kwargs)
                except Exception as exc:
                    logger.error(f"函数 {func.__name__} 抛出异常：{exc}")
                    if screenshot_on_error and not monitor.screenshot_taken:
                        monitor._take_error_screenshot(error_type=type(exc).__name__, error_message=str(exc))
                    raise

                # 只有"监控自身"出错时才看 auto_continue_after_screenshot
                try:
                    errors: dict[str, Any] = monitor.check_errors(error_selectors)
                except Exception as exc:
                    logger.error(f"函数 {func.__name__} 的错误检测阶段失败：{exc}")
                    if auto_continue_after_screenshot:
                        logger.warning(f"自动继续模式：忽略错误检测阶段异常 {exc}")
                        return result
                    raise

                if errors["has_error"]:
                    error_summary = monitor.format_error_message(errors)
                    msg = f"❌ {func.__name__} 检测到错误 - {error_summary}"
                    screenshot_info = f" | 截图：{errors['screenshot']}" if errors.get("screenshot") else ""
                    full_msg = f"{msg}{screenshot_info}"

                    # auto_continue_after_screenshot 只决定"检测到的页面错误"是否上抛
                    if auto_continue_after_screenshot:
                        logger.warning(f"{full_msg} (自动继续模式，不抛出异常)")
                    elif raise_on_error:
                        raise AssertionError(full_msg)
                    else:
                        logger.warning(full_msg)

                else:
                    logger.info(f"✅ {func.__name__} 执行成功，无错误")

                return result

            finally:
                monitor.clear()
                logger.debug(f"函数 {func.__name__} 监控结束")

        return wrapper

    return decorator


# ==================== 辅助演示函数 ====================


def demo_alert_screenshot(page: Page, screenshot_dir: str = "./test_screenshots"):
    """
    演示弹窗监控功能（注意：原生弹窗无法被截图捕获，仅演示监控能力）

    用法:
        from playwright.sync_api import sync_playwright
        from core.browser_launcher import launch_browser
        with sync_playwright() as p:
            browser = launch_browser(p, headless=False)
            page = browser.new_page()
            demo_alert_screenshot(page)
            browser.close()
    """
    import os

    os.makedirs(screenshot_dir, exist_ok=True)

    @monitor_errors(
        page=page,
        screenshot_on_error=True,
        screenshot_dir=screenshot_dir,
        raise_on_error=False,
        auto_continue_after_screenshot=True,
        auto_accept_dialogs=True,  # 演示独占 page，需要放行 alert
        log_immediately=True,  # 演示实时日志
        fast_screenshot=True,  # 快速截图模式
    )
    def trigger_alert():
        page.goto("data:text/html,<h1>测试页面</h1>")
        page.evaluate("alert('测试弹窗消息（无法被截图捕获）')")
        time.sleep(0.5)

    try:
        trigger_alert()
        print(f"\n✅ 测试完成，请检查目录：{os.path.abspath(screenshot_dir)}")
        print("注意：原生弹窗无法被截图捕获，截图仅包含页面内容。")
    except Exception as e:
        print(f"\n❌ 测试失败：{e}")


# ==================== 使用示例 ====================

if __name__ == "__main__":
    print("✅ ErrorMonitor 模块加载成功（P0/P1 修复版 v2，依赖 ScreenshotHelper）")
    print("\n=== 基本使用示例 ===")
    print("""
from playwright.sync_api import sync_playwright
from monitoring.error_monitor import monitor_errors
from core.screenshot import ScreenshotHelper
from core.browser_launcher import launch_browser

with sync_playwright() as p:
    browser = launch_browser(p, headless=False)
    page = browser.new_page()

    # 推荐：创建共享的 ScreenshotHelper 实例
    screenshot_helper = ScreenshotHelper(page, screenshot_dir="screenshots")

    @monitor_errors(
        page=page,
        screenshot_helper=screenshot_helper,
        raise_on_error=True,
        screenshot_on_error=True,
        ignore_errors=[r"404 Not Found", r"favicon\\.ico"],
        auto_continue_after_screenshot=False,
        log_immediately=True,      # 实时输出错误，消除延迟
        fast_screenshot=False      # 默认全屏，可设为 True 提速
    )
    def test_login():
        page.goto("https://example.com/login")
        page.fill("#username", "test")
        page.fill("#password", "wrong")
        page.click("#login-button")
        page.wait_for_selector(".error-message", timeout=3000)

    test_login()
    browser.close()
    """)
