"""
BasePage - Page Object Pattern 基类（重构版）

提供通用的页面操作方法，通过 Mixin 组合各功能模块。
所有页面对象类应继承此类。
"""
from __future__ import annotations

import re
import time
import uuid
from collections import deque
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager, suppress
from pathlib import Path
from re import Pattern
from typing import Any, Literal
from urllib.parse import parse_qs, urlencode, urljoin, urlparse, urlunparse

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Locator, Page, Response
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import expect as playwright_expect

from config import PROJECT_ROOT, settings
from logger import logger, mask_dict_values

# ============================================================================
# 本地定义（原 core.selector 迁移）
# ============================================================================

class FrameNotFoundError(Exception):
    """Frame not found"""
    pass


class PageActionError(Exception):
    """页面操作失败（区别于 AssertionError 的框架级异常基类）"""


class NetworkActionError(PageActionError):
    """网络请求/响应相关操作失败"""


class ElementNotFoundError(PageActionError):
    """元素在预算时间内未达到期望状态"""


class FrameContextUnsupportedError(PageActionError):
    """在 Frame 上下文中调用了仅 Page 支持的能力"""


SelectorArg = str | Locator

# 选择器中出现这些词时，视为敏感输入框，日志中不打印真实值
_SENSITIVE_SELECTOR_HINTS = (
    "password", "passwd", "pwd", "secret", "token",
    "apikey", "api_key", "credit", "cvv", "otp", "captcha",
)

# 日志用的长文本截断长度（非敏感值）
_LOG_VALUE_LIMIT = 50


def _is_sensitive_selector(selector: SelectorArg) -> bool:
    """判断选择器是否指向敏感输入框"""
    text = str(selector).lower()
    return any(hint in text for hint in _SENSITIVE_SELECTOR_HINTS)


def _mask_value(value: str, visible: int = 3) -> str:
    """日志用的值掩码：只保留首尾少量字符"""
    if value is None:
        return ""
    text = str(value)
    if len(text) <= visible * 2:
        return "*" * max(len(text), 6)
    return f"{text[:visible]}{'*' * 6}{text[-visible:]}"


def _truncate(value: Any, limit: int = 1024) -> Any:
    """把过长的请求/响应体截断，避免把整页 JSON 灌进日志与内存"""
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + f"...(truncated, total={len(value)})"
    return value


def _safe_filename(name: str, limit: int = 80) -> str:
    """把任意名称清洗成安全文件名片段（Windows 不允许 \\ / : * ? " < > |）"""
    cleaned = re.sub(r"[^0-9A-Za-z0-9_\-\u4e00-\u9fff]+", "_", str(name)).strip("_")
    return (cleaned or "capture")[:limit]


def _to_url_predicate(matcher: str | Pattern | Callable[[str], bool]) -> Callable[[str], bool]:
    """
    把 URL 匹配器统一成 ``Callable[[str], bool]``。

    字符串按 **子串** 匹配（``"/api/login"`` 可命中
    ``https://host/api/login?x=1``），正则用 ``search``，可调用对象原样返回。
    """
    if callable(matcher):
        return matcher
    if isinstance(matcher, Pattern):
        return lambda url: matcher.search(url) is not None
    text = str(matcher)
    return lambda url: text in url


# ============================================================================
# Mixin 模块：按职责拆分功能
# ============================================================================

class NavigationMixin:
    """导航相关功能"""

    def goto(self, url: str, timeout: int | None = None,
             wait_until: Literal["load", "domcontentloaded", "networkidle", "commit"] = "load") -> Response | None:
        """导航到指定 URL（支持相对路径拼接 base_url）"""
        self._require_page("goto")
        if not url.startswith(("http://", "https://")) and self.base_url:
            url = urljoin(self.base_url, url)
        timeout = timeout if timeout is not None else self.DEFAULT_NAV_TIMEOUT
        logger.info("Navigate to: %s", url)
        start = time.monotonic()
        response = self.page.goto(url, timeout=timeout, wait_until=wait_until)
        self._load_time = time.monotonic() - start
        logger.info(
            "Page loaded in %.2fs (status=%s)",
            self._load_time, response.status if response is not None else "n/a",
        )
        return response

    def reload(self, timeout: int | None = None,
               wait_until: Literal["load", "domcontentloaded", "networkidle", "commit"] = "load") -> Response | None:
        self._require_page("reload")
        timeout = timeout if timeout is not None else self.DEFAULT_NAV_TIMEOUT
        logger.info("Reloading page...")
        start = time.monotonic()
        response = self.page.reload(timeout=timeout, wait_until=wait_until)
        self._load_time = time.monotonic() - start
        logger.info("Page reloaded in %.2fs", self._load_time)
        return response

    def go_back(self, timeout: int | None = None) -> Response | None:
        self._require_page("go_back")
        timeout = timeout if timeout is not None else self.DEFAULT_NAV_TIMEOUT
        logger.info("Going back...")
        return self.page.go_back(timeout=timeout)

    def go_forward(self, timeout: int | None = None) -> Response | None:
        self._require_page("go_forward")
        timeout = timeout if timeout is not None else self.DEFAULT_NAV_TIMEOUT
        logger.info("Going forward...")
        return self.page.go_forward(timeout=timeout)

    def current_url(self) -> str:
        return self.page.url

    def title(self) -> str:
        return self.page.title()


class ElementActionsMixin:
    """元素操作功能（点击、输入、获取属性等）"""

    # ----- 底层定位 -----
    def resolve(self, selector: SelectorArg) -> Locator:
        """解析选择器并返回 Locator（不等待）"""
        if isinstance(selector, str):
            return self.page.locator(selector)
        return selector

    # ----- 查找与等待 -----
    def find(self, selector: SelectorArg,
             wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
             timeout: int | None = None,
             retries: int | None = None,
             initial_delay: float = 0.2,
             backoff_factor: float = 2.0) -> Locator:
        """
        查找元素并等待到指定状态，超时后按指数退避重试。

        重试与超时的关系：``timeout`` 是 **整次查找的总预算**，而不是单次
        尝试的超时。老实现里 ``retries=3`` × ``timeout=10s`` 会让一次失败
        的元素消耗 30s+，再把后续动作自身的超时叠上去（约 40s）。

        等待基于 ``locator.first``：选择器命中多个元素时不会因为 strict 校验
        直接抛 ``Error``（那是 ``exists()`` 崩溃的根因），但返回的仍是原始
        Locator，后续 click/fill 依旧受 strict 保护，命中多个会显式报错。

        Raises:
            ElementNotFoundError: 预算耗尽仍未达到 ``wait_for`` 状态。
            PlaywrightError: 选择器语法非法等非超时类错误，原样抛出。
        """
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        attempts = max(1, retries if retries is not None else self.DEFAULT_RETRIES)
        deadline = time.monotonic() + timeout / 1000
        delay = initial_delay
        last_exc: PlaywrightTimeoutError | None = None

        for attempt in range(1, attempts + 1):
            locator = self.resolve(selector)
            remaining_ms = int((deadline - time.monotonic()) * 1000)
            if remaining_ms <= 0:
                break
            try:
                locator.first.wait_for(state=wait_for, timeout=remaining_ms)
                return locator
            except PlaywrightTimeoutError as e:
                last_exc = e
                logger.debug(
                    "等待元素 %s 到 %s 状态失败（第 %s/%s 次尝试）",
                    selector, wait_for, attempt, attempts,
                )
                if attempt >= attempts:
                    break
                sleep_for = min(delay, max(0.0, deadline - time.monotonic()))
                if sleep_for > 0:
                    time.sleep(sleep_for)
                delay *= backoff_factor

        raise ElementNotFoundError(
            f"元素在 {timeout}ms 内未达到 {wait_for} 状态（尝试 {attempts} 次）: {selector}"
        ) from last_exc

    def exists(self, selector: SelectorArg,
               timeout: int | None = None,
               retries: int | None = None) -> bool:
        """
        检查元素是否存在（默认 100ms 快速失败，返回 bool，永不抛异常）。

        注意：``timeout`` 为 None 时使用 100ms，而不是 ``DEFAULT_TIMEOUT``，
        以保持 "存在性探测" 的轻量语义。需要等待元素出现请显式传 timeout。
        """
        timeout = 100 if timeout is None else timeout
        attempts = max(1, retries if retries is not None else 1)
        deadline = time.monotonic() + timeout / 1000

        for attempt in range(1, attempts + 1):
            remaining_ms = int((deadline - time.monotonic()) * 1000)
            if remaining_ms <= 0:
                break
            try:
                self.resolve(selector).first.wait_for(state="attached", timeout=remaining_ms)
                return True
            except PlaywrightTimeoutError:
                if attempt >= attempts:
                    return False
                time.sleep(max(0.0, min(0.05, deadline - time.monotonic())))
            except PlaywrightError as e:
                # 选择器语法非法 / 页面已关闭等：属于"查不到"，但不能让 exists 崩溃
                logger.warning("exists() 检查 %s 时遇到非超时错误，按不存在处理: %s", selector, e)
                return False
        return False

    def wait_for(self, selector: SelectorArg,
                 state: Literal["attached", "detached", "hidden", "visible"] | None = None,
                 timeout: int | None = None) -> Locator:
        """等待元素达到指定状态（不重试，失败直接抛 Playwright 超时）"""
        locator = self.resolve(selector)
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator.first.wait_for(state=state, timeout=timeout)
        return locator

    # ----- 点击操作 -----
    def click(self, selector: SelectorArg,
              wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
              timeout: int | None = None,
              retries: int | None = None,
              force: bool = False,
              position: dict[str, float] | None = None,
              modifiers: Sequence[str] | None = None,
              trial: bool = False) -> None:
        """点击元素（``no_wait_after`` 已被 Playwright 标记为弃用，此处不再透传）"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        opts: dict[str, Any] = {"timeout": timeout}
        if force:
            opts["force"] = True
        if position:
            opts["position"] = position
        if modifiers:
            opts["modifiers"] = list(modifiers)
        if trial:
            opts["trial"] = True
        logger.debug("点击元素: %s", selector)
        locator.click(**opts)

    def double_click(self, selector: SelectorArg,
                     wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
                     timeout: int | None = None,
                     retries: int | None = None,
                     force: bool = False,
                     position: dict[str, float] | None = None) -> None:
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        opts: dict[str, Any] = {"timeout": timeout}
        if force:
            opts["force"] = True
        if position:
            opts["position"] = position
        logger.debug("双击元素: %s", selector)
        locator.dblclick(**opts)

    def right_click(self, selector: SelectorArg,
                    wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
                    timeout: int | None = None,
                    retries: int | None = None,
                    force: bool = False) -> None:
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        logger.debug("右键点击元素: %s", selector)
        locator.click(button="right", timeout=timeout, force=force)

    def hover(self, selector: SelectorArg,
              wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
              timeout: int | None = None,
              retries: int | None = None,
              force: bool = False) -> None:
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        logger.debug("悬停元素: %s", selector)
        locator.hover(timeout=timeout, force=force)

    def drag_to(self, source: SelectorArg,
                target: SelectorArg,
                timeout: int | None = None,
                retries: int | None = None,
                force: bool = False) -> None:
        """把 source 拖拽到 target（HTML5 拖放建议传 force=True 或改用鼠标序列）"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        src = self.find(source, wait_for="visible", timeout=timeout, retries=retries)
        dest = self.resolve(target)
        logger.debug("拖拽 %s -> %s", source, target)
        src.drag_to(dest, timeout=timeout, force=force)

    def focus(self, selector: SelectorArg,
              timeout: int | None = None) -> None:
        """把焦点移到元素上（用于校验 :focus 样式或键盘操作前置）"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        self.find(selector, wait_for="attached", timeout=timeout).focus()

    # ----- 输入操作 -----
    def _describe_value(self, selector: SelectorArg, value: str, sensitive: bool | None) -> str:
        """日志用的输入值描述：敏感字段打掩码，其余截断"""
        is_sensitive = _is_sensitive_selector(selector) if sensitive is None else sensitive
        if is_sensitive:
            return _mask_value(value)
        return str(value)[:_LOG_VALUE_LIMIT]

    def fill(self, selector: SelectorArg, value: str,
             wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
             timeout: int | None = None,
             retries: int | None = None,
             sensitive: bool | None = None) -> None:
        """
        填充输入框（先清空再输入）。

        Args:
            sensitive: 是否敏感字段。为 None 时按选择器自动判断
                       （password / token / secret 等关键词），
                       敏感字段在日志中只输出掩码值。
        """
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        logger.debug("填充 %s，值: %s", selector, self._describe_value(selector, value, sensitive))
        locator.fill(value, timeout=timeout)

    def type(self, selector: SelectorArg, text: str,
             wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
             timeout: int | None = None,
             delay: int = 0,
             sensitive: bool | None = None) -> None:
        """
        逐字符输入（向后兼容保留）。

        已弃用：Playwright 的 ``locator.type()`` 自身标记为弃用，这里改为
        ``press_sequentially()`` 实现，新代码请直接调用 ``press_sequentially()``。
        """
        logger.debug("输入 %s，值: %s", selector, self._describe_value(selector, text, sensitive))
        locator = self.find(selector, wait_for=wait_for, timeout=timeout)
        locator.press_sequentially(text, delay=delay, timeout=timeout)

    def clear(self, selector: SelectorArg,
              wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
              timeout: int | None = None,
              retries: int | None = None) -> None:
        """清空输入框"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        logger.debug("清空元素: %s", selector)
        locator.clear(timeout=timeout)

    def press(self, selector: SelectorArg, key: str,
              wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
              timeout: int | None = None,
              retries: int | None = None) -> None:
        """按下键盘按键"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        logger.debug("按键 %s -> %s", key, selector)
        locator.press(key, timeout=timeout)

    def press_sequentially(self, selector: SelectorArg, text: str,
                           wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
                           timeout: int | None = None,
                           delay: int = 100,
                           retries: int | None = None) -> None:
        """
        依次输入文本（仅用于普通字符）。

        需要输入 Enter / Tab 等功能键时请改用 ``press()``。
        """
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        locator.press_sequentially(text, delay=delay, timeout=timeout)

    # ----- 获取文本与属性 -----
    def text(self, selector: SelectorArg,
             wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
             timeout: int | None = None,
             retries: int | None = None) -> str:
        """获取元素可见文本（inner_text，已折叠空白且不含隐藏文本）"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        return locator.inner_text()

    def text_content(self, selector: SelectorArg,
                     wait_for: Literal["visible", "hidden", "attached", "detached"] = "attached",
                     timeout: int | None = None,
                     retries: int | None = None) -> str | None:
        """获取元素原始文本（textContent，含隐藏文本与未折叠空白）"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        return locator.text_content()

    def all_texts(self, selector: SelectorArg,
                  wait_for: Literal["visible", "hidden", "attached", "detached"] = "attached",
                  timeout: int | None = None,
                  retries: int | None = None) -> list[str]:
        """获取所有匹配元素的可见文本列表"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        return locator.all_inner_texts()

    def count(self, selector: SelectorArg) -> int:
        """统计匹配元素数量（不等待，选择器语法错误会抛 PlaywrightError）"""
        return self.resolve(selector).count()

    def attribute(self, selector: SelectorArg, name: str,
                  wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
                  timeout: int | None = None,
                  retries: int | None = None) -> str | None:
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        return locator.get_attribute(name)

    def all_attributes(self, selector: SelectorArg, name: str,
                       wait_for: Literal["visible", "hidden", "attached", "detached"] = "attached",
                       timeout: int | None = None,
                       retries: int | None = None) -> list[str | None]:
        """获取所有匹配元素的指定属性值列表"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        return [el.get_attribute(name) for el in locator.all()]

    def input_value(self, selector: SelectorArg,
                    timeout: int | None = None) -> str:
        """获取输入框当前值（input/textarea/select）"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        return self.resolve(selector).input_value(timeout=timeout)

    # ----- 状态检查 -----
    def is_checked(self, selector: SelectorArg,
                   timeout: int | None = None) -> bool:
        """检查复选框/单选框是否选中（元素等不到时返回 False）"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        try:
            return self.resolve(selector).first.is_checked(timeout=timeout)
        except PlaywrightError as e:
            logger.debug("检查选中状态失败，按未选中处理: %s (%s)", selector, e)
            return False

    def is_visible(self, selector: SelectorArg,
                   timeout: int | None = None) -> bool:
        """
        检查元素是否可见。

        ``timeout`` 为 0/None 时立即返回（不做任何等待）；传入正整数时最多等待
        该时长直到元素可见——旧实现把 timeout 直接传给 ``locator.is_visible()``，
        而 Playwright 对该参数是显式忽略的，等于所有调用都是即时判断。
        """
        locator = self.resolve(selector)
        try:
            if timeout:
                locator.first.wait_for(state="visible", timeout=timeout)
                return True
            return locator.first.is_visible()
        except PlaywrightError as e:
            logger.debug("检查可见性失败，按不可见处理: %s (%s)", selector, e)
            return False

    def is_enabled(self, selector: SelectorArg,
                   timeout: int | None = None) -> bool:
        """检查元素是否启用（元素等不到时返回 False）"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        try:
            return self.resolve(selector).first.is_enabled(timeout=timeout)
        except PlaywrightError as e:
            logger.debug("检查启用状态失败，按禁用处理: %s (%s)", selector, e)
            return False

    def is_disabled(self, selector: SelectorArg,
                    timeout: int | None = None) -> bool:
        return not self.is_enabled(selector, timeout)

    # ----- 表单操作 -----
    def select_option(self, selector: SelectorArg,
                      value: str | list[str] | None = None,
                      wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
                      timeout: int | None = None,
                      retries: int | None = None,
                      *,
                      label: str | list[str] | None = None,
                      index: int | list[int] | None = None) -> list[str]:
        """
        选择下拉项，返回最终选中的 value 列表。

        三种定位方式互斥，优先级：``value`` > ``label`` > ``index``。
        """
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        kwargs: dict[str, Any] = {"timeout": timeout}
        if value is not None:
            kwargs["value"] = value if isinstance(value, list) else [value]
        elif label is not None:
            kwargs["label"] = label if isinstance(label, list) else [label]
        elif index is not None:
            kwargs["index"] = index if isinstance(index, list) else [index]
        else:
            raise ValueError("select_option 需要 value / label / index 之一")
        logger.debug("选择下拉项 %s -> %s", selector, {k: v for k, v in kwargs.items() if k != "timeout"})
        return locator.select_option(**kwargs)

    def check(self, selector: SelectorArg,
              wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
              timeout: int | None = None,
              retries: int | None = None,
              force: bool = False) -> None:
        """勾选复选框/单选框（已勾选时为空操作）"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        logger.debug("勾选: %s", selector)
        locator.check(timeout=timeout, force=force)

    def uncheck(self, selector: SelectorArg,
                wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
                timeout: int | None = None,
                retries: int | None = None,
                force: bool = False) -> None:
        """取消勾选（未勾选时为空操作）"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        logger.debug("取消勾选: %s", selector)
        locator.uncheck(timeout=timeout, force=force)

    def set_checked(self, selector: SelectorArg, checked: bool = True,
                    timeout: int | None = None,
                    retries: int | None = None) -> None:
        """按目标状态勾选/取消勾选（幂等，适合数据驱动用例）"""
        if checked:
            self.check(selector, timeout=timeout, retries=retries)
        else:
            self.uncheck(selector, timeout=timeout, retries=retries)

    def upload_file(self, selector: SelectorArg,
                    file_path: str | Path | Sequence[str | Path],
                    wait_for: Literal["visible", "hidden", "attached", "detached"] = "attached",
                    timeout: int | None = None,
                    retries: int | None = None) -> None:
        """
        向 file input 设置文件。

        注意：很多站点的 ``<input type=file>`` 是隐藏的，这里默认 ``attached``
        而不是 ``visible``，避免因控件被样式隐藏而失败。
        """
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        files = [file_path] if isinstance(file_path, (str, Path)) else list(file_path)
        logger.debug("上传文件到 %s: %s", selector, [str(f) for f in files])
        locator.set_input_files([str(f) for f in files], timeout=timeout)

    def clear_file(self, selector: SelectorArg,
                   wait_for: Literal["visible", "hidden", "attached", "detached"] = "attached",
                   timeout: int | None = None,
                   retries: int | None = None) -> None:
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        logger.debug("清空已上传文件: %s", selector)
        locator.set_input_files([], timeout=timeout)

    def expect_file_chooser(self, trigger_action: Callable[..., Any],
                            *args: Any,
                            timeout: int | None = None,
                            **kwargs: Any) -> Any:
        """
        执行触发文件选择器的操作，并返回 FileChooser（可继续 set_files）。

        用法::

            chooser = page.expect_file_chooser(page.click, "#upload-btn")
            chooser.set_files("a.png")
        """
        self._require_page("expect_file_chooser")
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        with self.page.expect_file_chooser(timeout=timeout) as chooser_info:
            trigger_action(*args, **kwargs)
        return chooser_info.value


class AssertionMixin:
    """
    断言功能（基于 Playwright ``expect``，自带轮询重试）。

    与 ``ExpectMixin`` 共用同一套底层实现，区别只是"业务语义命名"。
    历史问题：老实现用 ``locator.is_visible()`` 判断可见性，而 Playwright
    对该 API 的 ``timeout`` 参数是**显式忽略**的（立即返回），因此
    ``assert_visible(selector, timeout=10000)`` 实际是瞬时判定 —— 元素晚
    200ms 渲染就假失败，``assert_hidden`` 则可能页面未渲染就假通过。
    """

    def _locator_first(self, selector: SelectorArg) -> Locator:
        """断言通常只关心"是否至少有一个"，用 first 避免 strict 校验干扰"""
        return self.resolve(selector).first

    def assert_exists(self, selector: SelectorArg,
                      message: str | None = None,
                      timeout: int | None = None) -> None:
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        playwright_expect(
            self._locator_first(selector),
            message or f"元素应存在: {selector}",
        ).to_be_attached(timeout=timeout)

    def assert_not_exists(self, selector: SelectorArg,
                          message: str | None = None,
                          timeout: int | None = None) -> None:
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        playwright_expect(
            self.resolve(selector),
            message or f"元素不应存在: {selector}",
        ).to_have_count(0, timeout=timeout)

    def assert_visible(self, selector: SelectorArg,
                       message: str | None = None,
                       timeout: int | None = None) -> None:
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        playwright_expect(
            self._locator_first(selector),
            message or f"元素应可见: {selector}",
        ).to_be_visible(timeout=timeout)

    def assert_hidden(self, selector: SelectorArg,
                      message: str | None = None,
                      timeout: int | None = None) -> None:
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        playwright_expect(
            self._locator_first(selector),
            message or f"元素应隐藏: {selector}",
        ).to_be_hidden(timeout=timeout)

    def assert_text(self, selector: SelectorArg,
                    expected: str,
                    exact: bool = False,
                    message: str | None = None,
                    timeout: int | None = None) -> None:
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        assertion = playwright_expect(
            self._locator_first(selector),
            message or f"元素文本应{'等于' if exact else '包含'} '{expected}'",
        )
        if exact:
            assertion.to_have_text(expected, timeout=timeout)
        else:
            assertion.to_contain_text(expected, timeout=timeout)

    def assert_attribute(self, selector: SelectorArg,
                         name: str,
                         expected: str,
                         message: str | None = None,
                         timeout: int | None = None) -> None:
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        playwright_expect(
            self._locator_first(selector),
            message or f"属性 {name} 应为 '{expected}'",
        ).to_have_attribute(name, expected, timeout=timeout)


class WaitMixin:
    """等待相关功能"""

    def wait_for_url(self, url: str | Pattern, timeout: int | None = None) -> None:
        """
        等待 URL 匹配（支持字符串或正则表达式）。

        不支持 Callable：需要复杂条件时请使用 ``wait_for_function``。
        """
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        self.page.wait_for_url(url, timeout=timeout)

    def wait_for_load_state(self, state: Literal["load", "domcontentloaded", "networkidle"] = "networkidle",
                            timeout: int | None = None) -> None:
        self._require_page("wait_for_load_state")
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        self.page.wait_for_load_state(state, timeout=timeout)

    def wait_for_function(self, expression: str,
                          timeout: int | None = None,
                          polling: int | str = "raf") -> Any:
        self._require_page("wait_for_function")
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        return self.page.wait_for_function(expression, timeout=timeout, polling=polling)

    def wait_for_response(self,
                          url_matcher: str | Pattern | Callable[[str], bool],
                          timeout: int | None = None) -> Response:
        """
        等待匹配的响应返回（本身不触发动作）。

        需要在"执行某个操作的同时等待响应"请用 ``get_api_response()``，
        该方法内部用 ``expect_response``，不存在竞态。
        """
        self._require_page("wait_for_response")
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        predicate = _to_url_predicate(url_matcher)
        return self.page.wait_for_event(
            "response",
            predicate=lambda resp: predicate(resp.url),
            timeout=timeout,
        )

    def wait_for_timeout(self, timeout: int) -> None:
        """硬等待（毫秒）。仅作为兜底，优先使用显式状态等待。"""
        self.page.wait_for_timeout(timeout)


class FrameMixin:
    """Frame 处理 - 支持上下文自动切换"""

    @contextmanager
    def frame_context(self, frame_name: str | None = None,
                      frame_url: str | None = None) -> Generator[Any, None, None]:
        """
        切换到指定 Frame 的上下文管理器，**yield 出 Frame 对象**。

        在此上下文中，``self.page`` 会临时替换为 Frame 对象，元素操作将在该
        Frame 内执行；退出后自动恢复原 Page。也可以直接使用 ``as`` 拿到的
        frame 对象操作（与 README 示例一致）。

        注意：Frame 不支持 goto / reload / wait_for_load_state /
        request / expect_response / expect_download / expect_popup 等 Page 级
        API。在上下文中调用这些方法会抛出 ``FrameContextUnsupportedError``，
        而不是难懂的 AttributeError。
        """
        if frame_name:
            frame = self.page.frame(name=frame_name)
        elif frame_url:
            frame = next((f for f in self.page.frames if frame_url in (f.url or "")), None)
        else:
            raise ValueError("frame_context 需要 frame_name 或 frame_url 之一")
        if not frame:
            raise FrameNotFoundError(f"Frame 未找到: {frame_name or frame_url}")

        original_page = self.page
        self.page = frame  # 临时替换为 Frame
        self._frame_depth += 1
        try:
            yield frame
        finally:
            self._frame_depth -= 1
            self.page = original_page  # 恢复

    def _require_page(self, capability: str) -> None:
        """断言当前不在 Frame 上下文中（Frame 不具备 Page 级能力）"""
        if getattr(self, "_frame_depth", 0) > 0:
            raise FrameContextUnsupportedError(
                f"'{capability}' 仅支持 Page，当前处于 frame 上下文。"
                f"请在 frame_context 之外调用，或改用 locator 级操作。"
            )


class NetworkMixin:
    """网络请求与下载"""

    def get_api_response(
            self,
            url_matcher: str | Pattern | Callable[[str], bool],
            trigger_action: Callable[..., Any],
            *args: Any,
            timeout: float | None = None,
            description: str = "unknown action",
            **kwargs: Any,
    ) -> Response:
        """
        执行触发操作并等待匹配的网络响应。
        """
        self._require_page("get_api_response")
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        logger.debug(
            "[API Wait] Waiting for response matching %s while performing: %s (args=%s, kwargs=%s)",
            url_matcher, description, args, kwargs
        )
        try:
            with self.page.expect_response(url_matcher, timeout=timeout) as response_info:
                trigger_action(*args, **kwargs)
        except Exception as e:
            logger.error(
                "[API Wait] Trigger action '%s' failed before response could be captured: %s",
                description, e, exc_info=True
            )
            raise
        response = response_info.value
        logger.debug(
            "[API Wait] Successfully captured response for %s, status=%s",
            url_matcher, response.status
        )
        return response

    @contextmanager
    def capture_requests(self, urls: str | Sequence[str]) -> Generator[list[dict[str, Any]], None, None]:
        """
        捕获匹配 URL 的请求（轻量版，附带响应状态）。

        返回的 list 在 with 块内 **实时累积**，可以在块内直接断言。
        头部已做脱敏（authorization / cookie 等），请求体超过 1KB 会截断。

        需要响应体、JSON 自动解析、二进制跳过、同接口多次调用统计等完整能力，
        请改用 ``network_capture()``（底层复用 core.network_capture）。
        """
        self._require_page("capture_requests")
        patterns = [urls] if isinstance(urls, str) else list(urls)
        captured: list[dict[str, Any]] = []
        pending: dict[Any, dict[str, Any]] = {}

        def on_request(request) -> None:
            for pattern in patterns:
                if pattern in request.url:
                    entry: dict[str, Any] = {
                        "url": request.url,
                        "method": request.method,
                        "headers": mask_dict_values(dict(request.headers)),
                        "post_data": _truncate(request.post_data),
                        "status": None,
                        "timestamp": time.time(),
                    }
                    captured.append(entry)
                    pending[request] = entry
                    logger.debug("捕获请求: %s %s", request.method, request.url)
                    break

        def on_response(response) -> None:
            entry = pending.pop(response.request, None)
            if entry is not None:
                entry["status"] = response.status
                entry["response_headers"] = mask_dict_values(dict(response.headers))

        # 注册顺序即执行顺序，response 监听放在 request 之后即可（Playwright 事件独立派发）
        self.page.on("request", on_request)
        self.page.on("response", on_response)
        try:
            yield captured
        finally:
            # Playwright 的 Page/Frame 只有 remove_listener，没有 off()
            self.page.remove_listener("request", on_request)
            self.page.remove_listener("response", on_response)

    def network_capture(self,
                        url_filters: str | Pattern | Callable[[str], bool] | list[str] | None = None,
                        **kwargs: Any) -> Any:
        """
        构造 core.network_capture.NetworkCapture 实例（完整捕获能力）。

        用法::

            cap = page.network_capture("*/api/*")
            data = cap.capture(lambda: page.click("#save"))
            assert any(d["status"] == 200 for d in data)
        """
        self._require_page("network_capture")
        from core.network_capture import NetworkCapture

        return NetworkCapture(self.page, url_filters=url_filters, **kwargs)

    def download_file(self, selector: SelectorArg,
                      wait_for: str = "visible",
                      timeout: int | None = None,
                      **kwargs) -> str:
        """
        下载文件并返回临时路径。
        注意：该临时文件在测试结束后可能被 Playwright 自动删除，建议立即读取或使用 download_file_to()。
        """
        self._require_page("download_file")
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        with self.page.expect_download(timeout=timeout) as download_info:
            self.click(selector, wait_for=wait_for, timeout=timeout, **kwargs)
        download = download_info.value
        logger.info(f"File downloaded: {download.path()}")
        return download.path()

    def download_file_to(self, selector: SelectorArg,
                         target_path: str,
                         wait_for: str = "visible",
                         timeout: int | None = None,
                         **kwargs) -> str:
        """下载文件并保存到指定路径"""
        self._require_page("download_file_to")
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        with self.page.expect_download(timeout=timeout) as download_info:
            self.click(selector, wait_for=wait_for, timeout=timeout, **kwargs)
        download = download_info.value
        save_path = download.save_as(target_path)
        logger.info(f"File saved to: {save_path}")
        return save_path

    # ----- 发送请求（共享浏览器上下文）-----
    def send_request(self, method: str, url: str,
                     data: dict[str, Any] | None = None,
                     headers: dict[str, str] | None = None,
                     timeout: int | None = None) -> Response:
        """发送 HTTP 请求（使用浏览器上下文）"""
        self._require_page("send_request")
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        if not url.startswith(("http://", "https://")) and self.base_url:
            url = urljoin(self.base_url, url)
        logger.info(f"Sending {method} request to: {url}")
        logger.debug(f"Request data: {data}")
        response = self.page.request.request(
            method=method,
            url=url,
            data=data,
            headers=headers,
            timeout=timeout
        )
        logger.info(f"Request completed with status: {response.status}")
        return response

    def _add_params_to_url(self, url: str, params: dict[str, Any]) -> str:
        """安全地向 URL 添加查询参数（保留原有参数）"""
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        # 合并新参数（注意 values 是列表形式）
        for key, value in params.items():
            query[key] = [str(value)]
        new_query = urlencode(query, doseq=True)
        return urlunparse(parsed._replace(query=new_query))

    def post_json(self, url: str, data: dict[str, Any],
                  headers: dict[str, str] | None = None,
                  timeout: int | None = None) -> Any:
        """POST JSON 并返回解析后的响应体（可能是 dict 或 list，取决于接口）"""
        default_headers = {"Content-Type": "application/json"}
        if headers:
            default_headers.update(headers)
        response = self.send_request("POST", url, data=data, headers=default_headers, timeout=timeout)
        if response.status < 200 or response.status >= 300:
            logger.error(f"POST request failed with status {response.status}: {response.text()}")
            raise NetworkActionError(f"POST {url} failed with status {response.status}")
        try:
            return response.json()
        except Exception as e:
            logger.error(f"Failed to parse JSON response: {e}")
            raise

    def get_json(self, url: str,
                 params: dict[str, Any] | None = None,
                 headers: dict[str, str] | None = None,
                 timeout: int | None = None) -> Any:
        """GET 并返回解析后的响应体（可能是 dict 或 list，取决于接口）"""
        if not url.startswith(("http://", "https://")) and self.base_url:
            url = urljoin(self.base_url, url)
        if params:
            url = self._add_params_to_url(url, params)  # 安全合并参数
        response = self.send_request("GET", url, headers=headers, timeout=timeout)
        if response.status < 200 or response.status >= 300:
            logger.error(f"GET request failed with status {response.status}: {response.text()}")
            raise NetworkActionError(f"GET {url} failed with status {response.status}")
        try:
            return response.json()
        except Exception as e:
            logger.error(f"Failed to parse JSON response: {e}")
            raise


class DialogMixin:
    """
    弹窗（alert / confirm / prompt）处理。

    关键前提：Playwright 在**没有注册 dialog 监听器**时会自动 dismiss 弹窗。
    因此"先点按钮、再 wait_for_event('dialog')"的写法拿不到事件，只会等到
    超时。正确姿势只有两种：

    1. ``expect_dialog()`` 上下文包住触发动作（推荐，可拿到 message）；
    2. 先用 ``accept_dialog()`` / ``auto_accept_dialogs()`` 注册监听，再触发动作。

    为什么不能用 ``expect_event("dialog")``：弹窗会阻塞渲染进程，sync API 里
    「进入 expect_event → 触发 click」会让 click 自己卡住，直到 30s 超时。
    """

    @contextmanager
    def expect_dialog(self, accept: bool = True,
                      prompt_text: str | None = None) -> Generator[dict[str, Any], None, None]:
        """
        断言/记录下一次弹窗，并在其中执行触发动作。

        实现方式是"先注册一次性 handler、再触发动作"，yield 出的字典在 block
        结束后会被填充 ``message`` / ``type`` / ``default_value``，弹窗本身已按
        ``accept`` 参数处理完毕（sync API 下无法先拿到 Dialog 再手动 accept，
        因为 alert 会阻塞 click）。

        用法::

            with page.expect_dialog() as dialog:
                page.click("#delete")
            assert "确认删除" in dialog["message"]

        Args:
            accept: True 接受（确定），False 取消。
            prompt_text: prompt 弹窗的输入值（仅 accept 时生效）。

        Raises:
            AssertionError: block 内没有出现任何弹窗。
        """
        self._require_page("expect_dialog")
        state: dict[str, Any] = {}

        def handler(dialog) -> None:
            state["message"] = dialog.message
            state["type"] = dialog.type
            state["default_value"] = dialog.default_value
            logger.info("弹窗（%s）: %s", dialog.type, dialog.message)
            if accept:
                if prompt_text is not None:
                    dialog.accept(prompt_text)
                else:
                    dialog.accept()
            else:
                dialog.dismiss()

        self.page.once("dialog", handler)
        try:
            yield state
        finally:
            with suppress(PlaywrightError):
                self.page.remove_listener("dialog", handler)

        assert state, "expect_dialog: 在 block 内没有出现弹窗"

    def accept_dialog(self) -> None:
        """
        注册"下一次弹窗自动接受"（一次性）。

        必须在触发弹窗的动作 **之前** 调用；需要拿到 message 请用 expect_dialog。
        """
        self._require_page("accept_dialog")
        self.page.once("dialog", self._make_dialog_handler(True))
        logger.debug("已注册一次性 dialog 处理器（accept）")

    def dismiss_dialog(self) -> None:
        """注册"下一次弹窗自动取消"（一次性），必须在触发动作之前调用"""
        self._require_page("dismiss_dialog")
        self.page.once("dialog", self._make_dialog_handler(False))
        logger.debug("已注册一次性 dialog 处理器（dismiss）")

    def handle_dialog(self, accept: bool = True) -> None:
        """
        注册"下一次弹窗按指定方式处理"（一次性），必须在触发动作之前调用。

        与老实现不同，本方法不再阻塞等待事件、也不返回消息 —— 老实现等的是
        "已经发生过的"事件，必然超时。需要消息请用 ``expect_dialog()``。
        """
        if accept:
            self.accept_dialog()
        else:
            self.dismiss_dialog()

    @staticmethod
    def _make_dialog_handler(accept: bool) -> Callable[[Any], None]:
        def handler(dialog) -> None:  # pragma: no cover - 依赖真实浏览器事件
            action = "accept" if accept else "dismiss"
            logger.info("处理弹窗（%s）: %s", action, dialog.message)
            if accept:
                dialog.accept()
            else:
                dialog.dismiss()

        return handler

    def auto_accept_dialogs(self, accept: bool = True) -> None:
        """
        自动处理**后续所有**弹窗（常驻监听）。

        适合"页面一进来就 alert"的场景；测试结束前请调用
        ``stop_auto_dialogs()`` 释放监听器，避免污染同 Page 的后续用例。
        """
        self._require_page("auto_accept_dialogs")
        self.stop_auto_dialogs()
        self._dialog_handler = self._make_dialog_handler(accept)
        self.page.on("dialog", self._dialog_handler)
        logger.debug("已开启弹窗自动处理: accept=%s", accept)

    def stop_auto_dialogs(self) -> None:
        """移除自动弹窗处理器"""
        handler = getattr(self, "_dialog_handler", None)
        if handler is not None:
            self.page.remove_listener("dialog", handler)
            self._dialog_handler = None
            logger.debug("已关闭弹窗自动处理")


class ScrollMixin:
    """滚动操作"""

    def scroll_to(self, selector: SelectorArg,
                  wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
                  timeout: int | None = None,
                  retries: int | None = None) -> None:
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        locator.scroll_into_view_if_needed(timeout=timeout)

    def scroll_by(self, x: int = 0, y: int = 0) -> None:
        # 强制转 int，避免将外部字符串直接拼进 JS 造成注入
        self.page.evaluate("([dx, dy]) => window.scrollBy(dx, dy)", [int(x), int(y)])

    def scroll_to_top(self) -> None:
        self.page.evaluate("window.scrollTo(0, 0)")

    def scroll_to_bottom(self) -> None:
        self.page.evaluate("window.scrollTo(0, document.body.scrollHeight)")


class ScreenshotMixin:
    """截图与调试"""

    def screenshot(self, path: str | Path | None = None,
                   full_page: bool = False,
                   selector: SelectorArg | None = None,
                   **kwargs) -> bytes:
        if selector:
            return self.resolve(selector).screenshot(path=str(path) if path else None, **kwargs)
        self._require_page("screenshot")  # Frame 不支持整页截图
        return self.page.screenshot(path=str(path) if path else None, full_page=full_page, **kwargs)

    def screenshot_dir(self) -> Path:
        """截图输出目录（配置键 visual.screenshot_dir，相对路径按项目根解析）"""
        configured = settings.get("visual.screenshot_dir") or "output/screenshots"
        path = Path(configured)
        return path if path.is_absolute() else PROJECT_ROOT / path

    def screenshot_on_failure(self, name: str = "failure", full_page: bool = True) -> str | None:
        """
        失败截图：目录取 ``visual.screenshot_dir``，文件名加时间戳 + 随机后缀避免并发覆盖，
        并自动附加到 Allure 报告（未在 allure 上下文中时静默跳过）。

        Returns:
            截图绝对路径；截图自身失败时返回 None（不掩盖原始异常）。
        """
        try:
            directory = self.screenshot_dir()
            directory.mkdir(parents=True, exist_ok=True)
            filename = f"{_safe_filename(name)}_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}.png"
            path = directory / filename
            self.screenshot(path=str(path), full_page=full_page)
            logger.info("失败截图已保存: %s", path)
            try:
                from utils import attach_file

                attach_file(str(path))
            except Exception:  # pragma: no cover - allure 非必需依赖
                logger.debug("截图附加到 Allure 失败，忽略")
            return str(path)
        except Exception as e:
            logger.error("失败截图失败: %s", e, exc_info=True)
            return None

    def assert_screenshot(self, name: str,
                          full_page: bool = False,
                          threshold: float | None = None,
                          selector: SelectorArg | None = None) -> dict[str, Any]:
        """
        截图并与基线做视觉比对（复用 core.visual_validator），不一致时抛 AssertionError。

        Returns:
            VisualValidator 的结果字典（similarity / diff_image 等）。
        """
        directory = self.screenshot_dir()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{_safe_filename(name)}.png"
        self.screenshot(path=str(path), full_page=full_page, selector=selector)

        from core.visual_validator import validate_screenshot

        result = validate_screenshot(
            str(path),
            threshold=threshold if threshold is not None else settings.visual.threshold,
        )
        if not result.get("success"):
            raise AssertionError(
                f"视觉回归不一致: {result.get('message')} "
                f"(similarity={result.get('similarity')}, diff={result.get('diff_image')})"
            )
        return result

    @contextmanager
    def auto_screenshot_on_error(self, name: str = "operation"):
        try:
            yield
        except BaseException as e:
            # 排除系统级异常，避免被错误捕获
            if isinstance(e, (KeyboardInterrupt, SystemExit)):
                raise
            logger.error("%s 执行失败: %s", name, e)
            self.screenshot_on_failure(name=name)
            raise

    def debug_info(self, selector: SelectorArg) -> dict[str, Any]:
        """获取选择器的调试信息（永不抛异常，用于失败现场排查）"""
        try:
            loc = self.resolve(selector)
            return {
                "exists": loc.count() > 0,
                "count": loc.count(),
                "visible": loc.first.is_visible(),
                "enabled": loc.first.is_enabled(),
                "locator": str(loc),
            }
        except Exception as e:
            return {"error": str(e), "type": type(e).__name__}


class JavaScriptMixin:
    """JavaScript 执行"""

    def evaluate(self, expression: str, *args) -> Any:
        return self.page.evaluate(expression, *args)

    def evaluate_on_selector(self, selector: SelectorArg, expression: str, *args) -> Any:
        locator = self.resolve(selector)
        return locator.evaluate(expression, *args)


class ExpectMixin:
    """
    Playwright ``expect`` 断言封装（自动轮询重试）。

    超时说明：Playwright 的 ``expect`` 默认超时固定为 5s，既不受
    ``DEFAULT_TIMEOUT`` 影响，也不受 ``page.set_default_timeout()`` 影响。
    因此这里所有 ``expect_*`` 快捷方法都显式透传 ``timeout``（默认取
    ``DEFAULT_TIMEOUT``），保持与 ``assert_*``、元素操作一致的超时口径。

    另外：``message`` 参数属于 ``expect(locator, message=...)``，断言方法本身
    不接受它 —— 老实现写成 ``to_be_visible(message=...)`` 会直接 TypeError。
    """

    def expect(self, selector: SelectorArg, message: str | None = None) -> Any:
        """
        返回 Playwright 断言对象，支持链式调用。

        用法：``self.expect("#x", message="...").to_be_visible(timeout=3000)``
        """
        return playwright_expect(self.resolve(selector), message)

    def _assertion(self, selector: SelectorArg, message: str | None) -> Any:
        """单元素断言用 first，避免选择器命中多个时的 strict 冲突"""
        return playwright_expect(self.resolve(selector).first, message)

    def _resolve_timeout(self, timeout: int | None) -> int:
        return timeout if timeout is not None else self.DEFAULT_TIMEOUT

    # ----- 常用断言快捷方法 -----
    def expect_visible(self, selector: SelectorArg, message: str | None = None,
                       timeout: int | None = None) -> None:
        """断言元素可见"""
        self._assertion(selector, message).to_be_visible(timeout=self._resolve_timeout(timeout))

    def expect_hidden(self, selector: SelectorArg, message: str | None = None,
                      timeout: int | None = None) -> None:
        """断言元素不可见"""
        self._assertion(selector, message).to_be_hidden(timeout=self._resolve_timeout(timeout))

    def expect_enabled(self, selector: SelectorArg, message: str | None = None,
                       timeout: int | None = None) -> None:
        """断言元素启用"""
        self._assertion(selector, message).to_be_enabled(timeout=self._resolve_timeout(timeout))

    def expect_disabled(self, selector: SelectorArg, message: str | None = None,
                        timeout: int | None = None) -> None:
        """断言元素禁用"""
        self._assertion(selector, message).to_be_disabled(timeout=self._resolve_timeout(timeout))

    def expect_checked(self, selector: SelectorArg, message: str | None = None,
                       timeout: int | None = None) -> None:
        """断言复选框/单选框选中"""
        self._assertion(selector, message).to_be_checked(timeout=self._resolve_timeout(timeout))

    def expect_text(self, selector: SelectorArg, expected: str, exact: bool = False,
                    message: str | None = None, timeout: int | None = None) -> None:
        """断言元素文本包含或精确匹配"""
        assertion = self._assertion(selector, message)
        if exact:
            assertion.to_have_text(expected, timeout=self._resolve_timeout(timeout))
        else:
            assertion.to_contain_text(expected, timeout=self._resolve_timeout(timeout))

    def expect_value(self, selector: SelectorArg, expected: str, message: str | None = None,
                     timeout: int | None = None) -> None:
        """断言输入框的值"""
        self._assertion(selector, message).to_have_value(expected, timeout=self._resolve_timeout(timeout))

    def expect_count(self, selector: SelectorArg, expected: int, message: str | None = None,
                     timeout: int | None = None) -> None:
        """断言匹配元素的数量（用完整 locator，不能用 first）"""
        playwright_expect(self.resolve(selector), message).to_have_count(
            expected, timeout=self._resolve_timeout(timeout)
        )

    def expect_attribute(self, selector: SelectorArg, name: str, value: str,
                         message: str | None = None, timeout: int | None = None) -> None:
        """断言元素属性值"""
        self._assertion(selector, message).to_have_attribute(
            name, value, timeout=self._resolve_timeout(timeout)
        )

    def expect_url(self, url: str | re.Pattern, message: str | None = None,
                   timeout: int | None = None) -> None:
        """断言当前页面 URL"""
        self._require_page("expect_url")
        playwright_expect(self.page, message).to_have_url(url, timeout=self._resolve_timeout(timeout))

    def expect_title(self, title: str | re.Pattern, message: str | None = None,
                     timeout: int | None = None) -> None:
        """断言当前页面标题"""
        self._require_page("expect_title")
        playwright_expect(self.page, message).to_have_title(title, timeout=self._resolve_timeout(timeout))


class PopupMixin:
    """
    多窗口 / 新标签页 / 文件选择器。

    Playwright 对弹窗的正确姿势是 ``expect_popup()`` 包住触发动作 —— 先点再
    ``wait_for_event("popup")`` 会漏事件（与 dialog 同理）。
    """

    def expect_popup(self, trigger_action: Callable[..., Any],
                     *args: Any,
                     timeout: int | None = None,
                     **kwargs: Any) -> Page:
        """
        执行触发操作并返回新打开的 Page（新窗口/新标签页）。

        用法::

            popup = page.expect_popup(page.click, "#open-new-tab")
            popup.wait_for_load_state()
        """
        self._require_page("expect_popup")
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        with self.page.context.expect_page(timeout=timeout) as page_info:
            trigger_action(*args, **kwargs)
        popup = page_info.value
        logger.info("捕获到新窗口: %s", popup.url)
        return popup

    def open_url_in_new_page(self, url: str) -> Page:
        """在当前 context 中直接新开一个页面并导航（不做点击触发）"""
        self._require_page("open_url_in_new_page")
        page = self.page.context.new_page()
        page.goto(url, wait_until="domcontentloaded")
        return page

    def close_extra_pages(self) -> int:
        """关闭除当前页外的所有页面，返回关闭数量（用例结束清理用）"""
        self._require_page("close_extra_pages")
        closed = 0
        for page in self.page.context.pages:
            if page is not self.page:
                page.close()
                closed += 1
        if closed:
            logger.info("已关闭 %s 个多余窗口", closed)
        return closed

    def pages(self) -> list[Page]:
        """当前 context 的所有页面（第 0 个通常是初始页）"""
        self._require_page("pages")
        return list(self.page.context.pages)


class StorageMixin:
    """Cookie / localStorage 登录态管理（与 core.cache_utils 的 storage_state 缓存配合）"""

    def storage_state(self, path: str | Path | None = None) -> dict[str, Any]:
        """导出当前 context 的 storage_state（cookies + localStorage）"""
        self._require_page("storage_state")
        if path is not None:
            target = Path(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            return self.page.context.storage_state(path=str(target))
        return self.page.context.storage_state()

    def save_storage_state(self, path: str | Path) -> Path:
        """把登录态保存到文件，返回绝对路径"""
        target = Path(path)
        self.storage_state(target)
        logger.info("登录态已保存: %s", target)
        return target

    def add_cookies(self, cookies: list[dict[str, Any]]) -> None:
        """批量注入 cookie（常用于绕过 UI 登录）"""
        self._require_page("add_cookies")
        self.page.context.add_cookies(cookies)
        logger.debug("已注入 %s 条 cookie", len(cookies))

    def clear_cookies(self) -> None:
        """清空当前 context 的 cookie"""
        self._require_page("clear_cookies")
        self.page.context.clear_cookies()
        logger.debug("已清空 cookie")

    def local_storage(self, key: str, value: str | None = None) -> str | None:
        """
        读写 localStorage（value 为 None 时读取，否则写入并返回原值）。

        origin 不匹配时 localStorage 访问会报错，请先导航到目标站点。
        """
        if value is None:
            return self.evaluate("(k) => window.localStorage.getItem(k)", key)
        self.evaluate("([k, v]) => window.localStorage.setItem(k, v)", [key, value])
        return None


# ============================================================================
# BasePage 主类：继承所有 Mixin，组合功能
# ============================================================================

class BasePage(
    NavigationMixin,
    ElementActionsMixin,
    AssertionMixin,
    WaitMixin,
    FrameMixin,
    NetworkMixin,
    DialogMixin,
    PopupMixin,
    StorageMixin,
    ScrollMixin,
    ScreenshotMixin,
    JavaScriptMixin,
    ExpectMixin
):
    """页面对象基类 - 组合所有功能模块"""

    # 默认元素等待超时时间（毫秒），__init__ 会用 timeouts.element_wait 覆盖
    DEFAULT_TIMEOUT = 5000

    # 默认导航超时（毫秒），__init__ 会用 timeouts.navigation 覆盖
    DEFAULT_NAV_TIMEOUT = 30000

    # 默认重试次数（总尝试次数，不是"额外重试次数"）
    DEFAULT_RETRIES = 3

    # 控制台日志最多保留条数，避免长跑用例把内存吃满
    CONSOLE_LOG_LIMIT = 1000

    def __init__(self, page: Page, base_url: str | None = None):
        """
        初始化 BasePage

        Args:
            page: Playwright Page 对象
            base_url: 基础 URL（可选，默认取配置中的 base_url）
        """
        if page is None:
            raise ValueError("BasePage 需要一个 Playwright Page 对象")
        self.page = page
        # 配置键统一为小写 base_url（曾因取大写 "BASE_URL" 恒为 None，
        # 导致相对路径跳转与 send_request 的域名拼接全部失效）
        self.base_url = base_url or settings.get("base_url") or ""

        # 页面元数据
        self._page_name = self.__class__.__name__
        self._load_time: float | None = None

        # frame 上下文深度（0 表示当前操作的是真实 Page）
        self._frame_depth = 0

        # 超时配置化：与 environments/*.yaml 联动
        element_wait = settings.get("timeouts.element_wait")
        if isinstance(element_wait, int) and element_wait > 0:
            self.DEFAULT_TIMEOUT = element_wait
        navigation = settings.get("timeouts.navigation")
        if isinstance(navigation, int) and navigation > 0:
            self.DEFAULT_NAV_TIMEOUT = navigation

        # 控制台日志（可选监听）
        self._console_logs: deque[str] = deque(maxlen=self.CONSOLE_LOG_LIMIT)
        self._console_handler: Callable[[Any], None] | None = None

        # 弹窗自动处理器（auto_accept_dialogs 注册）
        self._dialog_handler: Callable[[Any], None] | None = None

    # ----- 控制台日志监听（可选）-----
    def start_console_listener(self) -> None:
        """开始监听控制台日志（重复调用不会重复注册）"""
        self._require_page("start_console_listener")
        if self._console_handler is not None:
            return

        def handle_console(msg) -> None:
            self._console_logs.append(msg.text())

        self._console_handler = handle_console
        self.page.on("console", self._console_handler)
        logger.debug("控制台日志监听已启动")

    def stop_console_listener(self) -> None:
        """停止监听控制台日志"""
        if self._console_handler is not None:
            with suppress(PlaywrightError):  # page 已关闭时移除监听会抛错
                self.page.remove_listener("console", self._console_handler)
            self._console_handler = None
            logger.debug("控制台日志监听已停止")

    def console_logs(self) -> list[str]:
        """获取控制台日志（需先启动监听）"""
        return list(self._console_logs)

    # ----- 实用工具 -----
    def get_page_load_time(self) -> float | None:
        return self._load_time

    def get_page_name(self) -> str:
        return self._page_name

    def table_helper(self, row_selector: str = "tr") -> Any:
        """构造 core.table_helper.TableHelper（表格行定位/点按/校验的完整能力）"""
        self._require_page("table_helper")
        from core.table_helper import TableHelper

        return TableHelper(self.page, row_selector)

    def __repr__(self) -> str:
        try:
            url = self.current_url()
        except Exception:
            url = "<closed>"
        return f"<{self.__class__.__name__} url={url}>"

