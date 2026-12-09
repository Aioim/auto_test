"""
ScreenshotHelper - 截图辅助类（优化版 + 安全增强）

提供丰富的截图功能，支持页面截图、元素截图、高亮标注、
截图管理、Allure 集成等。

安全特性：
- 所有文件名组件均经过清洗，防止路径穿越
- 标签键和值均进行安全过滤
- 支持上下文标签注入，自动生成结构化文件名
"""

from __future__ import annotations

import base64
import json
import os
import re
import time
import warnings
from collections import OrderedDict
from contextlib import contextmanager, suppress
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import allure
from playwright.sync_api import ElementHandle, Locator, Page

from config import PROJECT_ROOT, settings
from logger import logger

# ==================== 常量定义 ====================


class ScreenshotType(Enum):
    FULL_PAGE = "full_page"
    VIEWPORT = "viewport"
    ELEMENT = "element"
    HIGHLIGHTED = "highlighted"
    ANNOTATED = "annotated"


class ScreenshotFormat(Enum):
    """Playwright 只接受 png / jpeg；webp 会被 driver 直接拒绝，已移除。"""

    PNG = "png"
    JPEG = "jpeg"


class ScreenshotQuality(Enum):
    LOW = 50
    MEDIUM = 75
    HIGH = 90
    MAX = 100


_SUPPORTED_SCREENSHOT_FORMATS = {
    "png": ScreenshotFormat.PNG,
    "jpeg": ScreenshotFormat.JPEG,
    "jpg": ScreenshotFormat.JPEG,
}


def _resolve_screenshot_format(value: str | ScreenshotFormat | None) -> ScreenshotFormat:
    """把配置/入参统一成受支持的截图格式（无效值告警后回退 png）。

    读取 ``settings.screenshot_format`` 时**不缓存**：``--env`` 切换后配置
    会热重载，导入期快照会继续用旧值（``screenshot_dir`` 当年就是这个问题）。
    """
    if isinstance(value, ScreenshotFormat):
        return value
    text = str(
        value
        if value is not None
        else (settings.get("screenshot_format") or settings.get("visual.screenshot_format") or "png")
    ).lower()
    resolved = _SUPPORTED_SCREENSHOT_FORMATS.get(text)
    if resolved is None:
        warnings.warn(
            f"不支持的截图格式 {text!r}（Playwright 仅支持 png/jpeg），已回退 png",
            UserWarning,
            stacklevel=3,
        )
        return ScreenshotFormat.PNG
    return resolved


_HIGHLIGHT_BORDER_THICKNESS = 3
_HIGHLIGHT_BORDER_STYLE = "solid"
_HIGHLIGHT_BORDER_COLOR = "red"
_HIGHLIGHT_SHADOW_BLUR = 10
_HIGHLIGHT_CLASS = "__screenshot_helper_highlight__"

# Windows 设备名不能作为文件名（CON.png 之类会直接创建失败）
_WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

_HIGHLIGHT_JS = """
({element, borderStyle, shadowBlur, color, className}) => {
    if (!element || !element.isConnected) return false;
    const originalStyle = element.getAttribute('style') || '';
    element.setAttribute('data-original-style', originalStyle);
    element.style.border = borderStyle;
    element.style.boxShadow = `0 0 ${shadowBlur}px ${color}`;
    element.classList.add(className);
    return true;
}
"""

_REMOVE_HIGHLIGHT_JS = """
(className) => {
    const elements = document.querySelectorAll('.' + className);
    let count = 0;
    elements.forEach(element => {
        if (!element.isConnected) return;
        const originalStyle = element.getAttribute('data-original-style');
        if (originalStyle !== null) {
            element.setAttribute('style', originalStyle);
            element.removeAttribute('data-original-style');
        } else {
            element.style.border = '';
            element.style.boxShadow = '';
        }
        element.classList.remove(className);
        count++;
    });
    return count;
}
"""


# ==================== 元数据模型 ====================


class ScreenshotMetadata:
    def __init__(
        self,
        name: str,
        filepath: str,
        screenshot_type: ScreenshotType,
        timestamp: float,
        url: str,
        title: str,
        viewport: dict[str, int],
        size: int | None = None,
        annotations: list[dict[str, Any]] | None = None,
        error_context: dict[str, Any] | None = None,
    ):
        self.name = name
        self.filepath = str(Path(filepath).as_posix())
        self.screenshot_type = screenshot_type
        self.timestamp = timestamp
        self.url = url
        self.title = title
        self.viewport = viewport
        self.size = size
        self.annotations = annotations or []
        self.error_context = error_context or {}

    def to_dict(self) -> dict[str, Any]:
        result = {
            "name": self.name,
            "filepath": self.filepath,
            "type": self.screenshot_type.value,
            "timestamp": self.timestamp,
            "datetime": datetime.fromtimestamp(self.timestamp).isoformat(),
            "url": self.url,
            "title": self.title,
            "viewport": self.viewport,
            "size_kb": round(self.size / 1024, 2) if self.size else None,
            "annotations": self.annotations,
        }
        if self.error_context:
            result["error_context"] = self.error_context
        return result

    def __repr__(self) -> str:
        return f"<ScreenshotMetadata {self.name} ({self.screenshot_type.value})>"


# ==================== 核心辅助类 ====================


class ScreenshotWriteError(RuntimeError):
    """截图字节写盘失败（带路径，调用方不能再当成"截图成功"）"""


class ScreenshotHelper:
    MAX_LOCATOR_CACHE_SIZE = 128

    def __init__(
        self,
        page: Page,
        screenshot_dir: str | Path | None = None,
        auto_cleanup: bool = False,
        max_screenshots: int = 100,
        enable_allure: bool = True,
        context_tags: dict[str, str] | None = None,
    ):
        self.page = page
        self.screenshot_dir = Path(screenshot_dir) if screenshot_dir is not None else self.default_screenshot_dir()
        self.auto_cleanup = auto_cleanup
        self.max_screenshots = max_screenshots
        self.enable_allure = enable_allure
        self.context_tags = context_tags or {}

        self.screenshot_dir.mkdir(parents=True, exist_ok=True)
        self._history: list[ScreenshotMetadata] = []
        self._locator_cache: OrderedDict[str, Locator] = OrderedDict()

        self._check_compatibility()
        logger.debug(f"ScreenshotHelper initialized: {self.screenshot_dir}, tags={self.context_tags}")

    # ----- 运行期配置（不缓存导入期快照）-----
    @staticmethod
    def default_screenshot_dir() -> Path:
        """截图目录：``visual.screenshot_dir``（相对项目根解析）"""
        configured = settings.get("visual.screenshot_dir") or "output/screenshots"
        path = Path(configured)
        return path if path.is_absolute() else PROJECT_ROOT / path

    @property
    def DEFAULT_TIMEOUT(self) -> int:
        return int(settings.get("screenshot_timeout") or settings.get("visual.screenshot_timeout") or 5000)

    @property
    def DEFAULT_QUALITY(self) -> int:
        return int(
            settings.get("screenshot_quality")
            or settings.get("visual.screenshot_quality")
            or ScreenshotQuality.HIGH.value
        )

    @property
    def HIGHLIGHT_WAIT_MS(self) -> int:
        return int(settings.get("highlight_wait_ms") or settings.get("visual.highlight_wait_ms") or 100)

    def _page_meta(self) -> tuple[str, str, dict[str, int]]:
        """尽力读取 url/title/viewport；页面已关闭或 no_viewport 时返回空值。

        元数据必须在**写文件之前**取，且任何一项失败都不能让已保存的失败现场
        被删掉（旧实现取元数据在 ``write_bytes`` 之后，抛错就回滚文件）。
        """
        url = ""
        title = ""
        viewport: dict[str, int] = {}
        with suppress(Exception):
            url = self.page.url or ""
        with suppress(Exception):
            title = self.page.title() or ""
        with suppress(Exception):
            raw_viewport: Any = self.page.viewport_size or {}
            viewport = {"width": int(raw_viewport["width"]), "height": int(raw_viewport["height"])}
        return url, title, viewport

    # ==================== 上下文标签管理 ====================

    def set_context_tags(self, tags: dict[str, str]) -> None:
        """设置或更新全局上下文标签（合并，覆盖同名键）"""
        self.context_tags.update(tags)
        logger.debug(f"Context tags updated: {self.context_tags}")

    def clear_context_tags(self) -> None:
        """清空所有上下文标签"""
        self.context_tags.clear()
        logger.debug("Context tags cleared")

    def _build_filename_with_tags(self, base_name: str, suffix: str = "", add_timestamp: bool = True) -> str:
        """
        根据基础名称和上下文标签构建安全的文件名

        Args:
            base_name: 基础名称（如 "error", "screenshot"）
            suffix: 可选后缀（如 "dialog", "timeout"）
            add_timestamp: 是否添加时间戳（默认 True）

        Returns:
            安全的文件名（不含扩展名）
        """
        parts = [self._sanitize_filename(base_name)]

        # 添加上下文标签（键和值都清洗）
        if self.context_tags:
            for key, value in sorted(self.context_tags.items()):
                safe_key = self._sanitize_filename(key)
                safe_value = self._sanitize_filename(value)
                if safe_key and safe_value:
                    parts.append(f"{safe_key}_{safe_value}")

        if suffix:
            parts.append(self._sanitize_filename(suffix))

        if add_timestamp:
            parts.append(self._timestamp_suffix())

        # 用下划线连接，整体再清洗一次（防止中间产生非法字符）
        raw_name = "_".join(parts)
        return self._sanitize_filename(raw_name)

    # ==================== 安全工具方法 ====================

    @staticmethod
    def _timestamp_suffix() -> str:
        """毫秒时间戳 + 随机后缀。

        只用毫秒时间戳时，同一毫秒内的两次截图（xdist 并发 / 循环截图）会
        命中同一个文件名并互相覆盖；加 6 位随机十六进制后碰撞概率可忽略。
        """
        return f"{datetime.now():%Y%m%d_%H%M%S_%f}_{uuid4().hex[:6]}"

    @staticmethod
    def _sanitize_filename(name: str) -> str:
        """清洗文件名，防止路径穿越攻击。保留字母、数字、下划线、连字符、点。"""
        if not name:
            return "empty"
        cleaned = re.sub(r"[^\w\-_\.]", "_", name).strip("_ .")
        if not cleaned:
            return "empty"
        # Windows 保留设备名（CON/PRN/AUX/NUL/COM1...）不能直接落地为文件
        if cleaned.split(".")[0].upper() in _WINDOWS_RESERVED_NAMES:
            cleaned = f"{cleaned}_file"
        return cleaned

    def _get_safe_filepath(self, name: str, ext: str) -> Path:
        safe_name = self._sanitize_filename(name)
        filename = f"{safe_name}.{ext.lstrip('.')}"
        filepath = (self.screenshot_dir / filename).resolve()
        try:
            filepath.relative_to(self.screenshot_dir.resolve())
        except ValueError:
            # relative_to 仅用于路径越界探测，其异常本身无诊断价值，故从链路中隐去
            raise ValueError(f"Invalid filename '{name}' - path traversal attempt detected") from None
        return filepath

    @staticmethod
    def _atomic_write_bytes(filepath: Path, data: bytes) -> None:
        """原子写截图：临时文件 + fsync + ``os.replace``。

        ``Path.write_bytes`` 在写一半时失败会留下截断的 PNG —— 报告里出现
        无法打开的"成功截图"，比没有截图更难排查。
        """
        temp_path = filepath.with_name(f".{filepath.name}.{os.getpid()}.{time.time_ns()}.tmp")
        try:
            with open(temp_path, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(temp_path, filepath)
        finally:
            with suppress(OSError):
                temp_path.unlink()

    # ==================== 核心截图逻辑 ====================

    def _capture_screenshot_bytes(
        self,
        screenshot_type: ScreenshotType,
        selector: Locator | str | ElementHandle | None = None,
        format: ScreenshotFormat | None = None,
        quality: int | None = None,
        timeout: int | None = None,
        annotations: list[dict[str, Any]] | None = None,
        **kwargs,
    ) -> bytes:
        format = _resolve_screenshot_format(format)
        try:
            screenshot_options = self._prepare_screenshot_options(
                format=format, quality=quality, timeout=timeout, **kwargs
            )

            if screenshot_type == ScreenshotType.FULL_PAGE:
                return self._capture_full_page_screenshot(screenshot_options)
            elif screenshot_type == ScreenshotType.VIEWPORT:
                return self._capture_viewport_screenshot(screenshot_options)
            elif screenshot_type == ScreenshotType.ELEMENT:
                return self._capture_element_screenshot(selector, timeout, screenshot_options)
            elif screenshot_type == ScreenshotType.HIGHLIGHTED:
                return self._capture_highlighted_element_screenshot(selector, timeout, screenshot_options)
            elif screenshot_type == ScreenshotType.ANNOTATED:
                return self._capture_annotated_screenshot(screenshot_options, annotations or [])
            else:
                raise ValueError(f"Unsupported screenshot type: {screenshot_type}")
        except Exception as e:
            logger.error(f"Screenshot capture failed (type={screenshot_type.value}): {e}", exc_info=True)
            raise

    def _prepare_screenshot_options(
        self, format: ScreenshotFormat, quality: int | None, timeout: int | None, **kwargs
    ) -> dict[str, Any]:
        format = _resolve_screenshot_format(format)
        timeout = timeout or self.DEFAULT_TIMEOUT
        screenshot_options: dict[str, Any] = {"type": format.value, "timeout": timeout, **kwargs}

        # quality 只对 jpeg 有意义；png 传 quality 会被 Playwright 忽略，
        # 旧实现把 WEBP 也算进来，等于给一个必被 driver 拒绝的格式配质量。
        if format is ScreenshotFormat.JPEG:
            if quality is not None and not (0 <= quality <= 100):
                raise ValueError(f"Quality must be between 0 and 100, got {quality}")
            screenshot_options["quality"] = quality if quality is not None else self.DEFAULT_QUALITY
        elif quality is not None:
            logger.debug("quality=%s 对 png 无效，已忽略", quality)
        return screenshot_options

    def _capture_full_page_screenshot(self, options: dict[str, Any]) -> bytes:
        options["full_page"] = True
        return self.page.screenshot(**options)

    def _capture_viewport_screenshot(self, options: dict[str, Any]) -> bytes:
        options["full_page"] = False
        return self.page.screenshot(**options)

    def _capture_element_screenshot(
        self, selector: Locator | str | ElementHandle | None, timeout: int | None, options: dict[str, Any]
    ) -> bytes:
        if selector is None:
            raise ValueError("selector required")
        owns_handle = not isinstance(selector, ElementHandle)
        element: ElementHandle | None = selector if isinstance(selector, ElementHandle) else None
        try:
            if element is None:
                locator = self._resolve_locator(cast("Locator | str", selector))
                locator.wait_for(state="visible", timeout=timeout or self.DEFAULT_TIMEOUT)
                element = locator.element_handle(timeout=timeout or self.DEFAULT_TIMEOUT)
            handle = cast("ElementHandle | None", element)
            if handle is None:  # 元素在截图前被移除：element_handle 可能返回 None
                raise ValueError(f"元素已失效，无法截图: {selector!r}")
            return handle.screenshot(**options)
        finally:
            # 自己创建的 handle 必须释放，否则长跑用例会持续泄漏 JS 侧对象
            if owns_handle and element is not None:
                with suppress(Exception):
                    element.dispose()

    def _capture_highlighted_element_screenshot(
        self, selector: Locator | str | ElementHandle | None, timeout: int | None, options: dict[str, Any]
    ) -> bytes:
        if selector is None:
            raise ValueError("selector required")
        owns_handle = not isinstance(selector, ElementHandle)
        element: ElementHandle | None = selector if isinstance(selector, ElementHandle) else None
        try:
            if element is None:
                locator = self._resolve_locator(cast("Locator | str", selector))
                locator.wait_for(state="visible", timeout=timeout or self.DEFAULT_TIMEOUT)
                element = locator.element_handle(timeout=timeout or self.DEFAULT_TIMEOUT)
            handle = cast("ElementHandle | None", element)
            if handle is None:
                raise ValueError(f"元素已失效，无法截图: {selector!r}")

            @contextmanager
            def highlight_ctx():
                try:
                    self._highlight_element_handle(handle, timeout=timeout)
                    self.page.wait_for_timeout(self.HIGHLIGHT_WAIT_MS)
                    yield
                finally:
                    self.remove_highlight(timeout=timeout)

            with highlight_ctx():
                return handle.screenshot(**options)
        finally:
            if owns_handle and element is not None:
                with suppress(Exception):
                    element.dispose()

    def _capture_annotated_screenshot(self, options: dict[str, Any], annotations: list[dict[str, Any]]) -> bytes:
        annotation_elements = []
        try:
            for ann in annotations:
                el = self._add_annotation_element(ann)
                if el:
                    annotation_elements.append(el)
            self.page.wait_for_timeout(100)
            options["full_page"] = True
            return self.page.screenshot(**options)
        finally:
            for el in annotation_elements:
                # 清理标注元素属于 best-effort：元素可能已随页面卸载而失效
                with suppress(Exception):
                    el.evaluate("el => el.remove()")
                with suppress(Exception):
                    el.dispose()

    # 标注辅助方法（实现略，保持与之前相同）
    def _add_annotation_element(self, annotation: dict[str, Any]) -> ElementHandle | None:
        ann_type = annotation.get("type", "text")
        if ann_type == "text":
            return self._add_text_annotation(annotation)
        elif ann_type == "arrow":
            return self._add_arrow_annotation(annotation)
        elif ann_type == "rectangle":
            return self._add_rectangle_annotation(annotation)
        else:
            logger.warning(f"Unsupported annotation type: {ann_type}")
            return None

    def _add_text_annotation(self, annotation: dict[str, Any]) -> ElementHandle | None:
        text = annotation.get("text", "")
        x = annotation.get("x", 10)
        y = annotation.get("y", 10)
        color = annotation.get("color", "red")
        font_size = annotation.get("font_size", 14)
        try:
            handle = self.page.evaluate_handle(
                """
                ({text, x, y, color, font_size}) => {
                    const div = document.createElement('div');
                    div.style.position = 'fixed';
                    div.style.left = `${x}px`;
                    div.style.top = `${y}px`;
                    div.style.color = color;
                    div.style.fontSize = `${font_size}px`;
                    div.style.fontWeight = 'bold';
                    div.style.backgroundColor = 'rgba(255, 255, 255, 0.8)';
                    div.style.padding = '4px 8px';
                    div.style.borderRadius = '4px';
                    div.style.zIndex = '999999';
                    div.style.pointerEvents = 'none';
                    div.textContent = text;
                    document.body.appendChild(div);
                    return div;
                }
            """,
                {"text": text, "x": x, "y": y, "color": color, "font_size": font_size},
            )
            return cast(ElementHandle | None, handle)
        except Exception as e:
            logger.warning(f"Failed to add text annotation: {e}")
            return None

    def _add_arrow_annotation(self, annotation: dict[str, Any]) -> ElementHandle | None:
        x1 = annotation.get("x1", 10)
        y1 = annotation.get("y1", 10)
        x2 = annotation.get("x2", 100)
        y2 = annotation.get("y2", 100)
        color = annotation.get("color", "red")
        thickness = annotation.get("thickness", 2)
        try:
            handle = self.page.evaluate_handle(
                """
                ({x1, y1, x2, y2, color, thickness}) => {
                    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
                    svg.style.position = 'fixed';
                    svg.style.left = '0';
                    svg.style.top = '0';
                    svg.style.width = '100vw';
                    svg.style.height = '100vh';
                    svg.style.pointerEvents = 'none';
                    svg.style.zIndex = '999999';
                    const line = document.createElementNS('http://www.w3.org/2000/svg', 'line');
                    line.setAttribute('x1', x1);
                    line.setAttribute('y1', y1);
                    line.setAttribute('x2', x2);
                    line.setAttribute('y2', y2);
                    line.setAttribute('stroke', color);
                    line.setAttribute('stroke-width', thickness);
                    svg.appendChild(line);
                    document.body.appendChild(svg);
                    return svg;
                }
            """,
                {"x1": x1, "y1": y1, "x2": x2, "y2": y2, "color": color, "thickness": thickness},
            )
            return cast(ElementHandle | None, handle)
        except Exception as e:
            logger.warning(f"Failed to add arrow annotation: {e}")
            return None

    def _add_rectangle_annotation(self, annotation: dict[str, Any]) -> ElementHandle | None:
        x = annotation.get("x", 10)
        y = annotation.get("y", 10)
        width = annotation.get("width", 100)
        height = annotation.get("height", 100)
        color = annotation.get("color", "red")
        thickness = annotation.get("thickness", 2)
        opacity = annotation.get("opacity", 0.3)
        try:
            handle = self.page.evaluate_handle(
                """
                ({x, y, width, height, color, thickness, opacity}) => {
                    const div = document.createElement('div');
                    div.style.position = 'fixed';
                    div.style.left = `${x}px`;
                    div.style.top = `${y}px`;
                    div.style.width = `${width}px`;
                    div.style.height = `${height}px`;
                    div.style.border = `${thickness}px solid ${color}`;
                    div.style.backgroundColor = `${color}${Math.round(opacity * 255).toString(16).padStart(2, '0')}`;
                    div.style.pointerEvents = 'none';
                    div.style.zIndex = '999999';
                    document.body.appendChild(div);
                    return div;
                }
            """,
                {
                    "x": x,
                    "y": y,
                    "width": width,
                    "height": height,
                    "color": color,
                    "thickness": thickness,
                    "opacity": opacity,
                },
            )
            return cast(ElementHandle | None, handle)
        except Exception as e:
            logger.warning(f"Failed to add rectangle annotation: {e}")
            return None

    # ==================== 公共截图 API ====================

    def take_screenshot(
        self,
        name: str | None = None,
        screenshot_type: ScreenshotType = ScreenshotType.VIEWPORT,
        full_page: bool | None = None,
        selector: Locator | str | ElementHandle | None = None,
        format: ScreenshotFormat | None = None,
        quality: int | None = None,
        timeout: int | None = None,
        annotations: list[dict[str, Any]] | None = None,
        error_context: dict[str, Any] | None = None,
        add_timestamp: bool = True,
        **kwargs,
    ) -> ScreenshotMetadata:
        if full_page is not None:
            warnings.warn("'full_page' is deprecated, use screenshot_type", DeprecationWarning, stacklevel=2)
            screenshot_type = ScreenshotType.FULL_PAGE if full_page else ScreenshotType.VIEWPORT

        # 生成最终文件名
        if name is None:
            # 自动生成：基础名 + 上下文标签 + 后缀 + 时间戳
            base_name = screenshot_type.value
            if error_context and error_context.get("error_type"):
                # P0 修复：对 error_type 进行清洗
                raw_error_type = error_context["error_type"]
                safe_error_type = self._sanitize_filename(raw_error_type)
                base_name = f"error_{safe_error_type}"
            name = self._build_filename_with_tags(base_name, suffix="", add_timestamp=add_timestamp)
        else:
            # 用户指定名称，根据 add_timestamp 决定是否追加时间戳
            safe_name = self._sanitize_filename(name)
            name = f"{safe_name}_{self._timestamp_suffix()}" if add_timestamp else safe_name

        format = _resolve_screenshot_format(format)
        ext = format.value
        filepath = self._get_safe_filepath(name, ext)

        written = False
        try:
            data = self._capture_screenshot_bytes(
                screenshot_type=screenshot_type,
                selector=selector,
                format=format,
                quality=quality,
                timeout=timeout,
                annotations=annotations,
                **kwargs,
            )
            # 元数据先于写文件：页面已关闭 / no_viewport 时 _page_meta 返回空值，
            # 不会再因为取 title/viewport 抛错而把刚保存的失败现场删掉
            url, title, viewport = self._page_meta()
            metadata = ScreenshotMetadata(
                name=name,
                filepath=str(filepath),
                screenshot_type=screenshot_type,
                timestamp=time.time(),
                url=url,
                title=title,
                viewport=viewport,
                size=len(data),
                annotations=annotations if screenshot_type == ScreenshotType.ANNOTATED else [],
                error_context=error_context,
            )
            try:
                self._atomic_write_bytes(filepath, data)
                written = True
            except OSError as exc:
                raise ScreenshotWriteError(f"截图写入失败: {filepath}: {exc}") from exc

            self._process_screenshot_post_capture(metadata, data)
            logger.info(f"Screenshot saved: {filepath} ({len(data)} bytes)")
            return metadata

        except Exception:
            # 只回滚"本次写出去的文件"：原子写之前失败时同名旧截图不能被删
            if written and filepath.exists():
                with suppress(Exception):
                    filepath.unlink()
            raise

    def take_error_screenshot(
        self,
        error_type: str,
        func_name: str,
        error_message: str | None = None,
        screenshot_type: ScreenshotType = ScreenshotType.FULL_PAGE,
        selector: Locator | str | ElementHandle | None = None,
        additional_tags: dict[str, str] | None = None,
        add_timestamp: bool = True,
        **kwargs,
    ) -> ScreenshotMetadata:
        """
        专门用于错误场景的截图（不可变标签设计，不修改实例的 context_tags）
        """
        # 构建临时标签（不修改 self.context_tags）
        tags = {"error_type": self._sanitize_filename(error_type), "func": self._sanitize_filename(func_name)}
        if additional_tags:
            for k, v in additional_tags.items():
                tags[self._sanitize_filename(k)] = self._sanitize_filename(v)

        # 临时保存原有标签
        original_tags = self.context_tags.copy()
        try:
            # 临时合并标签（仅用于本次文件名生成）
            self.context_tags.update(tags)
            error_context = {
                "error_type": error_type,
                "function": func_name,
                "message": error_message,
                "timestamp": time.time(),
            }
            return self.take_screenshot(
                name=None,
                screenshot_type=screenshot_type,
                selector=selector,
                error_context=error_context,
                add_timestamp=add_timestamp,
                **kwargs,
            )
        finally:
            # 恢复原有标签
            self.context_tags.clear()
            self.context_tags.update(original_tags)

    # 其他公共方法（保持兼容）
    def take_element_screenshot(
        self, selector: Locator | str | ElementHandle, name: str | None = None, highlight: bool = False, **kwargs
    ) -> ScreenshotMetadata:
        screenshot_type = ScreenshotType.HIGHLIGHTED if highlight else ScreenshotType.ELEMENT
        return self.take_screenshot(name=name, screenshot_type=screenshot_type, selector=selector, **kwargs)

    def take_full_page_screenshot(self, name: str | None = None, **kwargs) -> ScreenshotMetadata:
        return self.take_screenshot(name=name, screenshot_type=ScreenshotType.FULL_PAGE, **kwargs)

    def take_viewport_screenshot(self, name: str | None = None, **kwargs) -> ScreenshotMetadata:
        return self.take_screenshot(name=name, screenshot_type=ScreenshotType.VIEWPORT, **kwargs)

    def annotate_screenshot(
        self, name: str | None = None, annotations: list[dict[str, Any]] | None = None, **kwargs
    ) -> ScreenshotMetadata:
        return self.take_screenshot(
            name=name, screenshot_type=ScreenshotType.ANNOTATED, annotations=annotations or [], **kwargs
        )

    # ==================== 高亮功能 ====================

    def _highlight_element_handle(
        self,
        element: ElementHandle,
        color: str = _HIGHLIGHT_BORDER_COLOR,
        thickness: int = _HIGHLIGHT_BORDER_THICKNESS,
        style: str = _HIGHLIGHT_BORDER_STYLE,
        timeout: int | None = None,
    ) -> bool:
        try:
            if not self._is_element_valid(element):
                return False
            border_style = f"{thickness}px {style} {color}"
            result = self.page.evaluate(
                _HIGHLIGHT_JS,
                {
                    "element": element,
                    "borderStyle": border_style,
                    "shadowBlur": _HIGHLIGHT_SHADOW_BLUR,
                    "color": color,
                    "className": _HIGHLIGHT_CLASS,
                },
            )
            if result:
                logger.debug(f"Element highlighted with {border_style}")
            return result
        except Exception as e:
            logger.warning(f"Failed to highlight element: {e}")
            return False

    def _is_element_valid(self, element: ElementHandle) -> bool:
        try:
            is_connected = element.evaluate("el => el ? el.isConnected : false")
            if not is_connected:
                logger.warning("Element not connected to DOM")
                return False
        except Exception as e:
            logger.warning(f"Element handle invalid: {e}")
            return False
        try:
            if not element.is_visible():
                logger.debug("Element not visible, but applying highlight anyway")
        except Exception:
            pass
        return True

    def highlight_element(
        self,
        selector: Locator | str | ElementHandle,
        color: str = _HIGHLIGHT_BORDER_COLOR,
        thickness: int = _HIGHLIGHT_BORDER_THICKNESS,
        style: str = _HIGHLIGHT_BORDER_STYLE,
        timeout: int | None = None,
    ) -> bool:
        timeout = timeout or self.DEFAULT_TIMEOUT
        try:
            if isinstance(selector, ElementHandle):
                return self._highlight_element_handle(selector, color, thickness, style, timeout)
            locator = self._resolve_locator(selector)
            locator.wait_for(state="visible", timeout=timeout)
            element = locator.element_handle(timeout=timeout)
            return self._highlight_element_handle(element, color, thickness, style, timeout)
        except Exception as e:
            logger.warning(f"Failed to highlight element: {e}")
            return False

    def highlight_elements(
        self,
        selector: Locator | str,
        color: str = _HIGHLIGHT_BORDER_COLOR,
        thickness: int = _HIGHLIGHT_BORDER_THICKNESS,
        style: str = _HIGHLIGHT_BORDER_STYLE,
        timeout: int | None = None,
    ) -> int:
        timeout = timeout or self.DEFAULT_TIMEOUT
        count = 0
        try:
            locator = self._resolve_locator(selector)
            locator.first.wait_for(state="visible", timeout=timeout)
            total = locator.count()
            for i in range(total):
                try:
                    element = locator.nth(i).element_handle(timeout=1000)
                    if element and self._highlight_element_handle(element, color, thickness, style, timeout=1000):
                        count += 1
                except Exception:
                    continue
            logger.debug(f"Highlighted {count}/{total} elements")
            return count
        except Exception as e:
            logger.warning(f"Failed to highlight elements: {e}")
            return 0

    def remove_highlight(self, timeout: int | None = None) -> int:
        try:
            count = self.page.evaluate(_REMOVE_HIGHLIGHT_JS, _HIGHLIGHT_CLASS)
            logger.debug(f"Removed highlights from {count} elements")
            return count
        except Exception as e:
            logger.warning(f"Failed to remove highlight: {e}")
            return 0

    @contextmanager
    def highlighted_context(
        self,
        selector: Locator | str | ElementHandle,
        color: str = _HIGHLIGHT_BORDER_COLOR,
        thickness: int = _HIGHLIGHT_BORDER_THICKNESS,
        style: str = _HIGHLIGHT_BORDER_STYLE,
        duration: float | None = None,
    ):
        if duration is not None:
            warnings.warn("duration is deprecated, use time.sleep() inside context", DeprecationWarning, stacklevel=2)
        try:
            self.highlight_element(selector, color, thickness, style)
            yield
        finally:
            self.remove_highlight()

    def highlight_and_capture(
        self,
        selector: Locator | str | ElementHandle,
        name: str | None = None,
        color: str = _HIGHLIGHT_BORDER_COLOR,
        thickness: int = _HIGHLIGHT_BORDER_THICKNESS,
        style: str = _HIGHLIGHT_BORDER_STYLE,
        duration: float = 0.3,
        **kwargs,
    ) -> ScreenshotMetadata:
        with self.highlighted_context(selector, color, thickness, style):
            if duration:
                self.page.wait_for_timeout(int(duration * 1000))
            return self.take_element_screenshot(selector=selector, name=name, highlight=False, **kwargs)

    # ==================== 截图管理 ====================

    def get_history(self) -> list[ScreenshotMetadata]:
        return self._history.copy()

    def get_latest_screenshot(self) -> ScreenshotMetadata | None:
        return self._history[-1] if self._history else None

    def clear_history(self) -> None:
        self._history.clear()
        logger.debug("Screenshot history cleared")

    def cleanup_screenshots(
        self, keep_latest: int | None = None, older_than: float | None = None, pattern: str | None = None
    ) -> int:
        deleted = 0
        try:
            files: list[Path] = []
            for ext in ("png", "jpg", "jpeg", "webp"):
                files.extend(self.screenshot_dir.glob(f"*.{ext}"))
            files.sort(key=lambda f: f.stat().st_mtime)
            if keep_latest is not None:
                # keep_latest=0 必须删光；files[:-0] 是空列表（旧实现的 bug）
                keep = max(0, min(int(keep_latest), len(files)))
                to_delete = files[: len(files) - keep] if keep else files
            elif older_than is not None:
                to_delete = [f for f in files if f.stat().st_mtime < older_than]
            elif pattern:
                to_delete = [f for f in files if f.match(pattern)]
            else:
                to_delete = files
            for file in to_delete:
                try:
                    file.unlink()
                    deleted += 1
                except Exception as e:
                    logger.warning(f"Failed to delete {file.name}: {e}")
            self._cleanup_history()
            logger.info(f"Cleaned up {deleted} screenshots")
            return deleted
        except Exception as e:
            logger.error(f"Failed to cleanup screenshots: {e}")
            return 0

    def _cleanup_old_screenshots(self) -> None:
        if len(self._history) <= self.max_screenshots:
            return
        to_delete = self._history[: -self.max_screenshots]
        for metadata in to_delete:
            filepath = Path(metadata.filepath)
            if filepath.exists():
                with suppress(Exception):
                    filepath.unlink()
        self._history = self._history[-self.max_screenshots :]

    def _cleanup_history(self) -> None:
        original = len(self._history)
        self._history = [m for m in self._history if Path(m.filepath).exists()]
        if original - len(self._history):
            logger.debug(f"Cleaned {original - len(self._history)} missing files from history")

    def export_history(self, filepath: str | Path) -> None:
        filepath = Path(filepath)
        filepath.parent.mkdir(parents=True, exist_ok=True)
        data = [m.to_dict() for m in self._history]
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        logger.info(f"Exported {len(data)} records to {filepath}")

    # ==================== 工具方法 ====================

    def _resolve_locator(self, selector: Locator | str) -> Locator:
        if isinstance(selector, Locator):
            return selector
        if isinstance(selector, str):
            if selector in self._locator_cache:
                return self._locator_cache[selector]
            locator = self.page.locator(selector)
            if len(self._locator_cache) >= self.MAX_LOCATOR_CACHE_SIZE:
                self._locator_cache.popitem(last=False)
            self._locator_cache[selector] = locator
            return locator
        raise ValueError(f"Unsupported selector type: {type(selector)}")

    def clear_locator_cache(self) -> None:
        """清除定位器缓存（页面导航后建议调用）"""
        self._locator_cache.clear()
        logger.debug("Locator cache cleared")

    def _attach_to_allure(
        self, filepath: Path, name: str, metadata: ScreenshotMetadata, data: bytes | None = None
    ) -> None:
        if not self.enable_allure:
            return
        try:
            if data is None:
                if not filepath.exists():
                    return
                with open(filepath, "rb") as f:
                    data = f.read()
            ext = filepath.suffix.lower()
            try:
                if ext in (".jpg", ".jpeg"):
                    attachment_type = getattr(
                        allure.attachment_type, "JPG", getattr(allure.attachment_type, "JPEG", "image/jpeg")
                    )
                elif ext == ".png":
                    attachment_type = allure.attachment_type.PNG
                elif ext == ".gif":
                    attachment_type = allure.attachment_type.GIF
                elif ext == ".bmp":
                    attachment_type = allure.attachment_type.BMP
                elif ext == ".svg":
                    attachment_type = allure.attachment_type.SVG
                else:
                    attachment_type = allure.attachment_type.PNG
            except Exception:
                attachment_type = "image/png"
            allure.attach(data, name=name, attachment_type=attachment_type)
            allure.attach(
                json.dumps(metadata.to_dict(), ensure_ascii=False, indent=2),
                name=f"{name}_metadata",
                attachment_type=allure.attachment_type.JSON,
            )
        except Exception as e:
            logger.warning(f"Failed to attach to Allure: {e}")

    def save_screenshot_data(
        self,
        data: bytes,
        name: str | None = None,
        format: ScreenshotFormat | None = None,
        add_timestamp: bool = True,
    ) -> ScreenshotMetadata:
        if not name:
            name = self._build_filename_with_tags("screenshot", add_timestamp=add_timestamp)
        format = _resolve_screenshot_format(format)
        ext = format.value
        filepath = self._get_safe_filepath(name, ext)
        url, title, viewport = self._page_meta()
        metadata = ScreenshotMetadata(
            name=name,
            filepath=str(filepath),
            screenshot_type=ScreenshotType.VIEWPORT,
            timestamp=time.time(),
            url=url,
            title=title,
            viewport=viewport,
            size=len(data),
        )
        written = False
        try:
            self._atomic_write_bytes(filepath, data)
            written = True
            self._history.append(metadata)
            if self.enable_allure:
                self._attach_to_allure(filepath, name, metadata, data)
            logger.info(f"Screenshot data saved: {filepath}")
            return metadata
        except Exception:
            # 只回滚本次写出的文件（原子写之前失败时同名旧文件不能被删）
            if written and filepath.exists():
                with suppress(Exception):
                    filepath.unlink()
            raise

    def get_screenshot_as_base64(
        self,
        screenshot_type: ScreenshotType = ScreenshotType.VIEWPORT,
        selector: Locator | str | ElementHandle | None = None,
        format: ScreenshotFormat | None = None,
        quality: int | None = None,
        timeout: int | None = None,
        **kwargs,
    ) -> str:
        data = self._capture_screenshot_bytes(
            screenshot_type=screenshot_type,
            selector=selector,
            format=_resolve_screenshot_format(format),
            quality=quality,
            timeout=timeout,
            **kwargs,
        )
        return base64.b64encode(data).decode("utf-8")

    # 静态方法
    @staticmethod
    def ensure_dir(directory: str | Path) -> Path:
        path = Path(directory).resolve()
        path.mkdir(parents=True, exist_ok=True)
        return path

    @staticmethod
    def get_screenshot_dir(test_name: str | None = None) -> Path:
        base = settings.get("visual.screenshot_dir") or "output/screenshots"
        base_dir = Path(base).resolve()
        if test_name:
            safe_name = re.sub(r"[^\w\-_\.]", "_", test_name).strip("_")
            return base_dir / safe_name
        return base_dir

    @staticmethod
    def cleanup_directory(directory: str | Path, pattern: str = "*", keep_latest: int | None = None) -> int:
        dir_path = Path(directory)
        if not dir_path.exists():
            return 0
        files = sorted((f for f in dir_path.glob(pattern) if f.is_file()), key=lambda f: f.stat().st_mtime)
        # keep_latest 为 None/0/负数时表示"全部清理"。这里不能直接写 files[:-keep_latest]：
        #   keep_latest=0   → files[:-0] 是空列表，会静默地一个都不删；
        #   keep_latest>len → 原写法会落到 else 分支删光所有文件，与"只留最新 N 个"相反。
        keep = max(0, min(keep_latest or 0, len(files)))
        to_delete = files if keep == 0 else files[:-keep]
        count = 0
        for f in to_delete:
            try:
                f.unlink()
                count += 1
            except Exception:
                pass
        return count

    def _process_screenshot_post_capture(self, metadata: ScreenshotMetadata, data: bytes | None = None) -> None:
        """截图后的历史/清理/附件；任何失败都不得让已保存的截图变成异常。"""
        self._history.append(metadata)
        if self.auto_cleanup and len(self._history) > self.max_screenshots:
            try:
                self._cleanup_old_screenshots()
            except Exception as e:
                logger.warning(f"Screenshot auto cleanup failed: {e}")
        if self.enable_allure:
            self._attach_to_allure(Path(metadata.filepath), metadata.name, metadata, data)

    def _check_compatibility(self) -> None:
        try:
            import playwright

            logger.debug(f"Playwright version: {getattr(playwright, '__version__', 'unknown')}")
            if not hasattr(self.page, "screenshot"):
                logger.warning("Page.screenshot() not available")
            if not hasattr(self.page, "evaluate"):
                logger.warning("Page.evaluate() not available")
        except Exception as e:
            logger.warning(f"Compatibility check failed: {e}")


# ==================== 便捷函数 ====================


def save_failure_screenshot(
    page: Page,
    name: str = "failure",
    full_page: bool = True,
    screenshot_dir: str | Path | None = None,
    attach_to_allure: bool = False,
) -> Path | None:
    """
    保存一张「失败现场」截图 —— 页面层唯一的失败截图入口。

    目录取 ``visual.screenshot_dir``（相对项目根解析），文件名带时间戳 +
    随机后缀（并发用例不互相覆盖）。与 ``ScreenshotHelper`` 的分工：本函数
    不需要实例、不维护历史、**绝不抛异常**——截图失败不应该盖住真正的报错；
    需要元数据/历史/高亮时用 ``ScreenshotHelper``。

    Args:
        page: 出错的页面
        name: 文件名前缀，如 ``login_fail_beta_admin``（非法字符会被替换）
        full_page: 是否整页截图（失败现场通常需要看全页）
        screenshot_dir: 覆盖默认目录
        attach_to_allure: 是否附加到 Allure（无 listener 时静默 no-op）

    Returns:
        保存成功返回路径，失败（含 page 已关闭）返回 None
    """
    try:
        raw_dir = screenshot_dir or settings.get("visual.screenshot_dir") or "output/screenshots"
        target_dir = Path(raw_dir)
        if not target_dir.is_absolute():
            target_dir = PROJECT_ROOT / target_dir

        target_dir.mkdir(parents=True, exist_ok=True)
        safe_name = re.sub(r"[^\w.-]+", "_", str(name)).strip("_") or "failure"
        path = target_dir / f"{safe_name}_{datetime.now():%Y%m%d_%H%M%S}_{uuid4().hex[:6]}.png"

        page.screenshot(path=str(path), full_page=full_page)
        logger.info("失败截图已保存: %s", path)
        if attach_to_allure:
            try:
                from utils import attach_file

                attach_file(str(path))
            except Exception:  # pragma: no cover - allure 非必需依赖
                logger.debug("失败截图附加到 Allure 失败，忽略")
        return path
    except Exception as e:
        logger.warning("失败截图保存失败: %s", e)
        return None


def take_screenshot(
    page: Page, name: str | None = None, full_page: bool = False, screenshot_dir: str | None = None, **kwargs
) -> str:
    helper = ScreenshotHelper(page, screenshot_dir=screenshot_dir)
    metadata = helper.take_screenshot(name=name, full_page=full_page, **kwargs)
    return metadata.filepath


def highlight_and_screenshot(
    page: Page, selector: Locator | str, name: str | None = None, screenshot_dir: str | None = None, **kwargs
) -> str:
    helper = ScreenshotHelper(page, screenshot_dir=screenshot_dir)
    metadata = helper.highlight_and_capture(selector, name=name, **kwargs)
    return metadata.filepath


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright

    # 走统一的启动器：playwright 包与本地浏览器二进制版本不一致时
    # 会自动回退到本机 Edge / Chrome，而不是直接报 "Executable doesn't exist"
    from core.browser_launcher import launch_browser

    with sync_playwright() as p:
        browser = launch_browser(p, headless=False)
        page = browser.new_page()
        page.goto("https://www.baidu.com")

        helper = ScreenshotHelper(page, context_tags={"test_suite": "smoke"})
        helper.take_viewport_screenshot(name="homepage")
        helper.take_full_page_screenshot(name="full_page")
        helper.take_error_screenshot(error_type="AssertionError", func_name="test_login", error_message="Login failed")
        browser.close()
