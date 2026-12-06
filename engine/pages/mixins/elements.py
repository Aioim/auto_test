"""元素操作、Frame 上下文与 JavaScript 执行 Mixin。"""

from __future__ import annotations

import time
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Locator
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from logger import logger
from pages.errors import ElementNotFoundError, FrameContextUnsupportedError, FrameNotFoundError
from pages.host import PageHost
from pages.support import _LOG_VALUE_LIMIT, SelectorArg, _is_sensitive_selector, _mask_value


class ElementActionsMixin(PageHost):
    """元素操作功能（点击、输入、获取属性等）"""

    # ----- 超时预算 -----
    @staticmethod
    def _deadline(timeout_ms: int) -> float:
        """元素查找 + 动作共享一个总预算的起点（monotonic 秒）"""
        return time.monotonic() + timeout_ms / 1000

    @classmethod
    def _remaining_ms(cls, deadline: float) -> int:
        """预算内剩余毫秒；至少 1ms，避免把 0/负数传给 Playwright"""
        return max(1, int((deadline - time.monotonic()) * 1000))

    # ----- 底层定位 -----
    def resolve(self, selector: SelectorArg) -> Locator:
        """解析选择器并返回 Locator（不等待）"""
        if isinstance(selector, str):
            return self.page.locator(selector)
        return selector

    # ----- 查找与等待 -----
    def find(
        self,
        selector: SelectorArg,
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
        timeout: int | None = None,
        retries: int | None = None,
        initial_delay: float = 0.2,
        backoff_factor: float = 2.0,
    ) -> Locator:
        """
        查找元素并等待到指定状态，超时后按指数退避重试。

        重试与超时的关系：``timeout`` 是 **整次查找的总预算**，而不是单次
        尝试的超时。老实现里 ``retries=3`` × ``timeout=10s`` 会让一次失败
        的元素消耗 30s+，再把后续动作自身的超时叠上去（约 40s）。

        每次尝试的等待时长按"剩余预算 ÷ 剩余尝试次数"均分：首尝试只会用掉
        预算的 1/retries，否则第一次就吃满全部预算，``retries``/退避全是
        死代码。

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
            remaining_attempts = attempts - attempt + 1
            attempt_timeout = max(1, remaining_ms // remaining_attempts)
            try:
                locator.first.wait_for(state=wait_for, timeout=attempt_timeout)
                return locator
            except PlaywrightTimeoutError as e:
                last_exc = e
                logger.debug(
                    "等待元素 %s 到 %s 状态失败（第 %s/%s 次尝试，本次 %sms）",
                    selector,
                    wait_for,
                    attempt,
                    attempts,
                    attempt_timeout,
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

    def exists(self, selector: SelectorArg, timeout: int | None = None, retries: int | None = None) -> bool:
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

    def wait_for(
        self,
        selector: SelectorArg,
        state: Literal["attached", "detached", "hidden", "visible"] | None = None,
        timeout: int | None = None,
    ) -> Locator:
        """等待元素达到指定状态（不重试，失败直接抛 Playwright 超时）"""
        locator = self.resolve(selector)
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator.first.wait_for(state=state, timeout=timeout)
        return locator

    # ----- 点击操作 -----
    def click(
        self,
        selector: SelectorArg,
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
        timeout: int | None = None,
        retries: int | None = None,
        force: bool = False,
        position: dict[str, float] | None = None,
        modifiers: Sequence[str] | None = None,
        trial: bool = False,
    ) -> None:
        """点击元素（``no_wait_after`` 已被 Playwright 标记为弃用，此处不再透传）

        ``timeout`` 是"找到元素 + 完成点击"的总预算：``find`` 用掉一部分后，
        点击只拿剩余时间，避免单次点击最坏消耗 2× 配置超时。
        """
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        deadline = self._deadline(timeout)
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        opts: dict[str, Any] = {"timeout": self._remaining_ms(deadline)}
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

    def double_click(
        self,
        selector: SelectorArg,
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
        timeout: int | None = None,
        retries: int | None = None,
        force: bool = False,
        position: dict[str, float] | None = None,
    ) -> None:
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        deadline = self._deadline(timeout)
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        opts: dict[str, Any] = {"timeout": self._remaining_ms(deadline)}
        if force:
            opts["force"] = True
        if position:
            opts["position"] = position
        logger.debug("双击元素: %s", selector)
        locator.dblclick(**opts)

    def right_click(
        self,
        selector: SelectorArg,
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
        timeout: int | None = None,
        retries: int | None = None,
        force: bool = False,
    ) -> None:
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        deadline = self._deadline(timeout)
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        logger.debug("右键点击元素: %s", selector)
        locator.click(button="right", timeout=self._remaining_ms(deadline), force=force)

    def hover(
        self,
        selector: SelectorArg,
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
        timeout: int | None = None,
        retries: int | None = None,
        force: bool = False,
    ) -> None:
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        deadline = self._deadline(timeout)
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        logger.debug("悬停元素: %s", selector)
        locator.hover(timeout=self._remaining_ms(deadline), force=force)

    def drag_to(
        self,
        source: SelectorArg,
        target: SelectorArg,
        timeout: int | None = None,
        retries: int | None = None,
        force: bool = False,
    ) -> None:
        """把 source 拖拽到 target（HTML5 拖放建议传 force=True 或改用鼠标序列）"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        deadline = self._deadline(timeout)
        src = self.find(source, wait_for="visible", timeout=timeout, retries=retries)
        dest = self.resolve(target)
        logger.debug("拖拽 %s -> %s", source, target)
        src.drag_to(dest, timeout=self._remaining_ms(deadline), force=force)

    def focus(self, selector: SelectorArg, timeout: int | None = None) -> None:
        """把焦点移到元素上（用于校验 :focus 样式或键盘操作前置）"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        deadline = self._deadline(timeout)
        self.find(selector, wait_for="attached", timeout=timeout).focus(timeout=self._remaining_ms(deadline))

    # ----- 输入操作 -----
    def _describe_value(self, selector: SelectorArg, value: str, sensitive: bool | None) -> str:
        """日志用的输入值描述：敏感字段打掩码，其余截断"""
        is_sensitive = _is_sensitive_selector(selector) if sensitive is None else sensitive
        if is_sensitive:
            return _mask_value(value)
        return str(value)[:_LOG_VALUE_LIMIT]

    def fill(
        self,
        selector: SelectorArg,
        value: str,
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
        timeout: int | None = None,
        retries: int | None = None,
        sensitive: bool | None = None,
    ) -> None:
        """
        填充输入框（先清空再输入）。

        Args:
            sensitive: 是否敏感字段。为 None 时按选择器自动判断
                       （password / token / secret 等关键词），
                       敏感字段在日志中只输出掩码值。
        """
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        deadline = self._deadline(timeout)
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        logger.debug("填充 %s，值: %s", selector, self._describe_value(selector, value, sensitive))
        locator.fill(value, timeout=self._remaining_ms(deadline))

    def type(
        self,
        selector: SelectorArg,
        text: str,
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
        timeout: int | None = None,
        delay: int = 0,
        sensitive: bool | None = None,
    ) -> None:
        """
        逐字符输入（向后兼容保留）。

        已弃用：Playwright 的 ``locator.type()`` 自身标记为弃用，这里改为
        ``press_sequentially()`` 实现，新代码请直接调用 ``press_sequentially()``。
        """
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        deadline = self._deadline(timeout)
        logger.debug("输入 %s，值: %s", selector, self._describe_value(selector, text, sensitive))
        locator = self.find(selector, wait_for=wait_for, timeout=timeout)
        locator.press_sequentially(text, delay=delay, timeout=self._remaining_ms(deadline))

    def clear(
        self,
        selector: SelectorArg,
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
        timeout: int | None = None,
        retries: int | None = None,
    ) -> None:
        """清空输入框"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        deadline = self._deadline(timeout)
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        logger.debug("清空元素: %s", selector)
        locator.clear(timeout=self._remaining_ms(deadline))

    def press(
        self,
        selector: SelectorArg,
        key: str,
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
        timeout: int | None = None,
        retries: int | None = None,
    ) -> None:
        """按下键盘按键"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        deadline = self._deadline(timeout)
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        logger.debug("按键 %s -> %s", key, selector)
        locator.press(key, timeout=self._remaining_ms(deadline))

    def press_sequentially(
        self,
        selector: SelectorArg,
        text: str,
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
        timeout: int | None = None,
        delay: int = 100,
        retries: int | None = None,
    ) -> None:
        """
        依次输入文本（仅用于普通字符）。

        需要输入 Enter / Tab 等功能键时请改用 ``press()``。
        """
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        deadline = self._deadline(timeout)
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        locator.press_sequentially(text, delay=delay, timeout=self._remaining_ms(deadline))

    # ----- 获取文本与属性 -----
    def text(
        self,
        selector: SelectorArg,
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
        timeout: int | None = None,
        retries: int | None = None,
    ) -> str:
        """获取元素可见文本（inner_text，已折叠空白且不含隐藏文本）。

        命中多个元素时取第一个：``find()`` 等的是 ``locator.first``，但返回
        原始 Locator；直接 ``inner_text()`` 会在多结果页触发 strict mode
        violation（``get_first_result_title`` 曾因此稳定失败）。需要全部文本
        请用 ``all_texts()``。
        """
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        return locator.first.inner_text()

    def text_content(
        self,
        selector: SelectorArg,
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "attached",
        timeout: int | None = None,
        retries: int | None = None,
    ) -> str | None:
        """获取元素原始文本（textContent，含隐藏文本与未折叠空白；多结果取第一个）"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        return locator.first.text_content()

    def all_texts(
        self,
        selector: SelectorArg,
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "attached",
        timeout: int | None = None,
        retries: int | None = None,
    ) -> list[str]:
        """获取所有匹配元素的可见文本列表"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        return locator.all_inner_texts()

    def count(self, selector: SelectorArg) -> int:
        """统计匹配元素数量（不等待，选择器语法错误会抛 PlaywrightError）"""
        return self.resolve(selector).count()

    def attribute(
        self,
        selector: SelectorArg,
        name: str,
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
        timeout: int | None = None,
        retries: int | None = None,
    ) -> str | None:
        """获取元素属性（多结果取第一个）"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        return locator.first.get_attribute(name)

    def all_attributes(
        self,
        selector: SelectorArg,
        name: str,
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "attached",
        timeout: int | None = None,
        retries: int | None = None,
    ) -> list[str | None]:
        """获取所有匹配元素的指定属性值列表"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        return [el.get_attribute(name) for el in locator.all()]

    def input_value(self, selector: SelectorArg, timeout: int | None = None) -> str:
        """获取输入框当前值（input/textarea/select；多结果取第一个）"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        return self.resolve(selector).first.input_value(timeout=timeout)

    # ----- 状态检查 -----
    def is_checked(self, selector: SelectorArg, timeout: int | None = None) -> bool:
        """检查复选框/单选框是否选中。

        元素不存在时抛 ``ElementNotFoundError``，而不是返回 False：
        ``assert not page.is_checked("#terms")`` 在"这个复选框压根不存在"时
        必须失败，返回 False 会把缺元素伪装成"未勾选"。
        """
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        if not self.exists(selector, timeout=timeout):
            raise ElementNotFoundError(f"is_checked: 元素不存在，无法判断勾选状态: {selector}")
        return self.resolve(selector).first.is_checked()

    def is_visible(self, selector: SelectorArg, timeout: int | None = None) -> bool:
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

    def is_enabled(self, selector: SelectorArg, timeout: int | None = None) -> bool:
        """检查元素是否启用（元素等不到时返回 False）"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        try:
            return self.resolve(selector).first.is_enabled(timeout=timeout)
        except PlaywrightError as e:
            logger.debug("检查启用状态失败，按禁用处理: %s (%s)", selector, e)
            return False

    def is_disabled(self, selector: SelectorArg, timeout: int | None = None) -> bool:
        """检查元素是否禁用。

        元素不存在时抛 ``ElementNotFoundError``（与 ``is_checked`` 一致）：
        "元素不存在"不能等于"元素被禁用"，否则 ``assert not is_disabled(...)``
        会把缺元素误判为"可用"。
        """
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        if not self.exists(selector, timeout=timeout):
            raise ElementNotFoundError(f"元素不存在，无法判断是否禁用: {selector}")
        return not self.is_enabled(selector, timeout)

    # ----- 表单操作 -----
    def select_option(
        self,
        selector: SelectorArg,
        value: str | list[str] | None = None,
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
        timeout: int | None = None,
        retries: int | None = None,
        *,
        label: str | list[str] | None = None,
        index: int | list[int] | None = None,
    ) -> list[str]:
        """
        选择下拉项，返回最终选中的 value 列表。

        三种定位方式互斥，优先级：``value`` > ``label`` > ``index``。
        """
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        deadline = self._deadline(timeout)
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        kwargs: dict[str, Any] = {"timeout": self._remaining_ms(deadline)}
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

    def check(
        self,
        selector: SelectorArg,
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
        timeout: int | None = None,
        retries: int | None = None,
        force: bool = False,
    ) -> None:
        """勾选复选框/单选框（已勾选时为空操作）"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        deadline = self._deadline(timeout)
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        logger.debug("勾选: %s", selector)
        locator.check(timeout=self._remaining_ms(deadline), force=force)

    def uncheck(
        self,
        selector: SelectorArg,
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
        timeout: int | None = None,
        retries: int | None = None,
        force: bool = False,
    ) -> None:
        """取消勾选（未勾选时为空操作）"""
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        deadline = self._deadline(timeout)
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        logger.debug("取消勾选: %s", selector)
        locator.uncheck(timeout=self._remaining_ms(deadline), force=force)

    def set_checked(
        self, selector: SelectorArg, checked: bool = True, timeout: int | None = None, retries: int | None = None
    ) -> None:
        """按目标状态勾选/取消勾选（幂等，适合数据驱动用例）"""
        if checked:
            self.check(selector, timeout=timeout, retries=retries)
        else:
            self.uncheck(selector, timeout=timeout, retries=retries)

    def upload_file(
        self,
        selector: SelectorArg,
        file_path: str | Path | Sequence[str | Path],
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "attached",
        timeout: int | None = None,
        retries: int | None = None,
    ) -> None:
        """
        向 file input 设置文件。

        注意：很多站点的 ``<input type=file>`` 是隐藏的，这里默认 ``attached``
        而不是 ``visible``，避免因控件被样式隐藏而失败。
        """
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        deadline = self._deadline(timeout)
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        files = [file_path] if isinstance(file_path, (str, Path)) else list(file_path)
        logger.debug("上传文件到 %s: %s", selector, [str(f) for f in files])
        locator.set_input_files([str(f) for f in files], timeout=self._remaining_ms(deadline))

    def clear_file(
        self,
        selector: SelectorArg,
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "attached",
        timeout: int | None = None,
        retries: int | None = None,
    ) -> None:
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        deadline = self._deadline(timeout)
        locator = self.find(selector, wait_for=wait_for, timeout=timeout, retries=retries)
        logger.debug("清空已上传文件: %s", selector)
        locator.set_input_files([], timeout=self._remaining_ms(deadline))

    def expect_file_chooser(
        self, trigger_action: Callable[..., Any], *args: Any, timeout: int | None = None, **kwargs: Any
    ) -> Any:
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


class FrameMixin(PageHost):
    """Frame 处理 - 支持上下文自动切换"""

    @contextmanager
    def frame_context(self, frame_name: str | None = None, frame_url: str | None = None) -> Generator[Any, None, None]:
        """
        切换到指定 Frame 的上下文管理器，**yield 出 Frame 对象**。

        在此上下文中，``self.page`` 会临时替换为 Frame 对象，元素操作将在该
        Frame 内执行；退出后自动恢复原 Page。也可以直接使用 ``as`` 拿到的
        frame 对象操作（与 README 示例一致）。

        注意：Frame 不支持 goto / reload / wait_for_load_state /
        request / expect_response / expect_download / expect_popup 等 Page 级
        API。在上下文中调用这些方法会抛出 ``FrameContextUnsupportedError``，
        而不是难懂的 AttributeError。

        **不支持嵌套**：进入 frame 上下文后 ``self.page`` 已是 Frame，再调用
        ``frame_context`` 会显式抛 ``FrameContextUnsupportedError``（Frame
        没有 ``.frame()`` / ``.frames``，旧实现会抛 AttributeError）。
        需要操作子 frame 时请在同一次调用里直接定位。
        """
        self._require_page("frame_context")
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


class JavaScriptMixin(PageHost):
    """JavaScript 执行"""

    def evaluate(self, expression: str, *args) -> Any:
        return self.page.evaluate(expression, *args)

    def evaluate_on_selector(self, selector: SelectorArg, expression: str, *args) -> Any:
        locator = self.resolve(selector)
        return locator.evaluate(expression, *args)
