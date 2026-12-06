"""
百度搜索 e2e 冒烟用例

这组用例是页面对象层（POM）唯一的真实浏览器验证，覆盖：
- ``pages/base_page.py`` 的导航 / 等待 / 断言 / 文本读取路径
- ``pages/baidu_page.py`` 的选择器与搜索流程
- e2e fixture 装配（browser → context → page → error_monitor）
- 可选产物：失败截图 / trace / 视频（按配置生效）

跳过条件（不让环境/外部站点问题变红）：
- 浏览器二进制缺失 → e2e conftest 的 browser fixture 直接 skip
- 公网不可达 → 下面的 require_network fixture skip
- 百度对自动化浏览器弹"安全验证" → 搜索结果断言 skip（这是站点风控，不是框架问题）
"""

from __future__ import annotations

import socket

import pytest

from pages.baidu_page import (
    BaiduPage,
    baidu_logo,
    first_result_title,
    search_input,
    search_results,
)
from pages.base_page import ElementNotFoundError

pytestmark = [pytest.mark.e2e, pytest.mark.network, pytest.mark.smoke]

# 百度风控页的判定特征
_CAPTCHA_HINTS = ("百度安全验证", "seccaptcha", "wappass.baidu.com")


def _reachable(host: str = "www.baidu.com", port: int = 443, timeout: float = 3.0) -> bool:
    """轻量连通性探测：只建 TCP，不发 HTTP，避免拖慢用例"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _is_captcha_page(page) -> bool:
    """百度对自动化流量会重定向到人机验证页"""
    url = page.url.lower()
    title = (page.title() or "")[:64]
    return any(hint in url or hint in title for hint in _CAPTCHA_HINTS)


@pytest.fixture(scope="module")
def require_network() -> None:
    if not _reachable():
        pytest.skip("无法连接 www.baidu.com（离线环境），跳过 e2e 用例")


@pytest.fixture
def baidu(page, require_network) -> BaiduPage:
    return BaiduPage(page)


class TestBaiduPage:
    """页面对象层 + fixture 装配验证"""

    def test_open_homepage(self, baidu: BaiduPage, error_monitor):
        """打开首页：URL、Logo、搜索框都必须就位"""
        baidu.open()

        assert "baidu.com" in baidu.current_url()
        assert baidu.is_visible(baidu_logo)
        assert baidu.is_visible(search_input)
        assert baidu.is_search_input_visible() is True
        # POM 断言封装（失败会抛 AssertionError，而不是静默返回 False）
        baidu.assert_visible(search_input, message="首页搜索框应可见")

        # error_monitor 装配正确：我们定义的结果页错误容器不应出现。
        # 注意：第三方站点本身会有广告/统计脚本的 console error 与失败请求，
        # 那些不属于"被测页面坏了"，因此只对显式的错误容器断言。
        errors = error_monitor.check_errors(error_selectors=[".error-page", "#error-page"])
        assert errors["page_errors"] == [], f"首页出现错误页面元素: {errors['page_errors']}"

    def test_search_input_is_interactable(self, baidu: BaiduPage):
        """表单交互基础能力：填充、取值、可用状态"""
        baidu.open()
        baidu.fill(search_input, "自动化测试")

        assert baidu.input_value(search_input) == "自动化测试"
        assert baidu.is_enabled(search_input) is True
        # 元素存在且可用时，is_disabled 必须是 False（不能把"缺失"当"禁用"）
        assert baidu.is_disabled(search_input) is False
        with pytest.raises(ElementNotFoundError):
            baidu.is_disabled("#this-element-does-not-exist")

    def test_search_shows_results(self, baidu: BaiduPage):
        """搜索流程：输入 → 回车 → 结果列表出现且首条标题非空"""
        keyword = "Playwright"
        baidu.open()
        baidu.fill(search_input, keyword)
        baidu.press(search_input, "Enter")
        baidu.wait_for_timeout(2000)

        if _is_captcha_page(baidu.page):
            pytest.skip("百度对自动化浏览器弹出人机验证（站点风控），跳过结果断言")

        assert baidu.has_search_results(), f"未找到搜索结果；当前 URL={baidu.current_url()}"
        assert baidu.exists(first_result_title)
        assert baidu.get_first_result_title().strip(), "第一个搜索结果的标题不应为空"
        assert baidu.all_texts(search_results), "结果集合应可枚举"
