"""截图、视觉断言与调试辅助 Mixin。"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any

from logger import logger
from pages.host import PageHost
from pages.support import SelectorArg, _safe_filename


class ScreenshotMixin(PageHost):
    """截图与调试"""

    def screenshot(
        self, path: str | Path | None = None, full_page: bool = False, selector: SelectorArg | None = None, **kwargs
    ) -> bytes:
        if selector:
            return self.resolve(selector).screenshot(path=str(path) if path else None, **kwargs)
        self._require_page("screenshot")  # Frame 不支持整页截图
        return self.page.screenshot(path=str(path) if path else None, full_page=full_page, **kwargs)

    def screenshot_dir(self) -> Path:
        """截图输出目录（配置键 visual.screenshot_dir，相对路径按项目根解析）"""
        from config import PROJECT_ROOT, settings

        configured = settings.get("visual.screenshot_dir") or "output/screenshots"
        path = Path(configured)
        return path if path.is_absolute() else PROJECT_ROOT / path

    def screenshot_on_failure(self, name: str = "failure", full_page: bool = True) -> str | None:
        """
        失败截图：委托 :func:`core.screenshot.save_failure_screenshot`（唯一实现），
        目录取 ``visual.screenshot_dir``，文件名带时间戳 + 随机后缀，并附加到 Allure。

        历史上页面层、``core.screenshot`` 与 ``ScreenshotHelper`` 各有一套失败截图：
        目录规则、文件名规则、是否挂 Allure 互不相同。现在页面层只保留这一个入口。

        Returns:
            截图绝对路径；截图自身失败时返回 None（不掩盖原始异常）。
        """
        from core.screenshot import save_failure_screenshot

        # frame_context 内 self.page 是 Frame（无 screenshot），回退到根 Page
        target_page = getattr(self, "_root_page", self.page)
        saved = save_failure_screenshot(target_page, name=name, full_page=full_page, attach_to_allure=True)
        return str(saved) if saved is not None else None

    def assert_screenshot(
        self, name: str, full_page: bool = False, threshold: float | None = None, selector: SelectorArg | None = None
    ) -> dict[str, Any]:
        """
        截图并与基线做视觉比对（复用 core.visual_validator），不一致时抛 AssertionError。

        Returns:
            VisualValidator 的结果字典（similarity / diff_image 等）。
        """
        from config import settings

        directory = self.screenshot_dir()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{_safe_filename(name)}.png"
        self.screenshot(path=str(path), full_page=full_page, selector=selector)

        from core.visual_validator import validate_screenshot

        result = validate_screenshot(
            str(path),
            threshold=threshold if threshold is not None else settings.visual.threshold,
        )
        if result.get("status") == "skipped":
            message = f"基准图像不存在，跳过视觉比对: {result.get('baseline_image')}"
            try:
                import pytest
            except ImportError:  # 脱离 pytest 使用时按失败处理，不能静默通过
                raise AssertionError(message) from None
            pytest.skip(message)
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
