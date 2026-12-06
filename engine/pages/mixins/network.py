"""网络请求、下载与请求捕获 Mixin。"""

from __future__ import annotations

import time
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from pathlib import Path
from re import Pattern
from typing import Any, Literal
from urllib.parse import parse_qs, urlencode, urljoin, urlparse, urlunparse

from playwright.sync_api import Response

from logger import logger, mask_dict_values, mask_sensitive_data
from pages.errors import DownloadError, NetworkActionError
from pages.host import PageHost
from pages.support import SelectorArg, _mask_payload, _to_url_predicate, _truncate


class NetworkMixin(PageHost):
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

        URL 匹配统一走 :func:`pages.support._to_url_predicate`：字符串默认子串，
        含 ``*``/``?`` 按 glob，正则按 ``search``。旧实现把字符串直接交给
        ``expect_response``（glob 全匹配），与 ``wait_for_response`` 的子串语义
        相反，同一个 ``"/api/login"`` 在两个方法里结果不同。
        """
        self._require_page("get_api_response")
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        predicate = _to_url_predicate(url_matcher)
        logger.debug(
            "[API Wait] Waiting for response matching %s while performing: %s (args=%s, kwargs=%s)",
            url_matcher,
            description,
            _mask_payload(list(args)),
            _mask_payload(kwargs),
        )
        try:
            with self.page.expect_response(lambda resp: predicate(resp.url), timeout=timeout) as response_info:
                trigger_action(*args, **kwargs)
        except Exception as e:
            logger.error(
                "[API Wait] Trigger action '%s' failed before response could be captured: %s",
                description,
                e,
                exc_info=True,
            )
            raise
        response = response_info.value
        logger.debug("[API Wait] Successfully captured response for %s, status=%s", url_matcher, response.status)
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
        raw_patterns = [urls] if isinstance(urls, str) else list(urls)
        predicates = [_to_url_predicate(pattern) for pattern in raw_patterns]
        captured: list[dict[str, Any]] = []
        pending: dict[Any, dict[str, Any]] = {}

        def on_request(request) -> None:
            if any(predicate(request.url) for predicate in predicates):
                entry: dict[str, Any] = {
                    "url": request.url,
                    "method": request.method,
                    "headers": mask_dict_values(dict(request.headers)),
                    "post_data": mask_sensitive_data(_truncate(request.post_data)),
                    "status": None,
                    "timestamp": time.time(),
                }
                captured.append(entry)
                pending[request] = entry
                logger.debug("捕获请求: %s %s", request.method, mask_sensitive_data(request.url))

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

    def network_capture(
        self, url_filters: str | Pattern | Callable[[str], bool] | list[str] | None = None, **kwargs: Any
    ) -> Any:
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

    def download_file(
        self,
        selector: SelectorArg,
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
        timeout: int | None = None,
        **kwargs,
    ) -> str:
        """
        下载文件并返回临时路径。

        注意：该临时文件在测试结束后可能被 Playwright 自动删除，建议立即读取或使用 download_file_to()。

        Raises:
            DownloadError: 下载未产生可读文件（``download.path()`` 为 None，例如
                远程浏览器或下载被取消）。旧实现直接返回 None，却标着 ``-> str``，
                调用方会在后面用 ``open(None)`` 才炸，错误点离现场很远。
        """
        self._require_page("download_file")
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        with self.page.expect_download(timeout=timeout) as download_info:
            self.click(selector, wait_for=wait_for, timeout=timeout, **kwargs)
        download = download_info.value
        path = download.path()
        if not path:
            raise DownloadError(
                f"下载未产生可读文件（suggested_filename={download.suggested_filename!r}）。"
                "若使用远程浏览器，请改用 download_file_to() 保存到本地。"
            )
        logger.info("File downloaded: %s", path)
        return str(path)

    def download_file_to(
        self,
        selector: SelectorArg,
        target_path: str,
        wait_for: Literal["visible", "hidden", "attached", "detached"] = "visible",
        timeout: int | None = None,
        **kwargs,
    ) -> str:
        """下载文件并保存到指定路径，返回实际保存路径。

        ``save_as()`` 的返回值是 ``None``，旧实现直接 ``return save_path``
        并打印 ``File saved to: None``。这里保存后校验文件确实存在。
        """
        self._require_page("download_file_to")
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        with self.page.expect_download(timeout=timeout) as download_info:
            self.click(selector, wait_for=wait_for, timeout=timeout, **kwargs)
        download = download_info.value
        download.save_as(target_path)

        saved_path = Path(target_path)
        if not saved_path.is_file():
            raise DownloadError(
                f"下载保存失败，目标文件不存在: {saved_path} (suggested_filename={download.suggested_filename!r})"
            )
        logger.info("File saved to: %s", saved_path)
        return str(saved_path)

    # ----- 发送请求（共享浏览器上下文）-----
    def send_request(
        self,
        method: str,
        url: str,
        data: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: int | None = None,
    ) -> Response:
        """发送 HTTP 请求（使用浏览器上下文）"""
        self._require_page("send_request")
        timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        if not url.startswith(("http://", "https://")) and self.base_url:
            url = urljoin(self.base_url, url)
        logger.info("Sending %s request to: %s", method, mask_sensitive_data(url))
        # 请求体/头部常含口令、token：统一 json.dumps 后交给脱敏引擎，
        # 直接打印 dict 是单引号形式，脱敏正则匹配不到
        logger.debug("Request headers: %s", _mask_payload(headers))
        logger.debug("Request data: %s", _mask_payload(data))
        response = self.page.request.request(method=method, url=url, data=data, headers=headers, timeout=timeout)
        logger.info("Request completed with status: %s", response.status)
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

    def post_json(
        self, url: str, data: dict[str, Any], headers: dict[str, str] | None = None, timeout: int | None = None
    ) -> Any:
        """POST JSON 并返回解析后的响应体（可能是 dict 或 list，取决于接口）"""
        default_headers = {"Content-Type": "application/json"}
        if headers:
            default_headers.update(headers)
        response = self.send_request("POST", url, data=data, headers=default_headers, timeout=timeout)
        if response.status < 200 or response.status >= 300:
            logger.error(
                "POST request failed with status %s: %s",
                response.status,
                mask_sensitive_data(response.text()),
            )
            raise NetworkActionError(f"POST {mask_sensitive_data(url)} failed with status {response.status}")
        try:
            return response.json()
        except Exception as e:
            logger.error("Failed to parse JSON response: %s", e)
            raise

    def get_json(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: int | None = None,
    ) -> Any:
        """GET 并返回解析后的响应体（可能是 dict 或 list，取决于接口）"""
        if not url.startswith(("http://", "https://")) and self.base_url:
            url = urljoin(self.base_url, url)
        if params:
            url = self._add_params_to_url(url, params)  # 安全合并参数
        response = self.send_request("GET", url, headers=headers, timeout=timeout)
        if response.status < 200 or response.status >= 300:
            logger.error(
                "GET request failed with status %s: %s",
                response.status,
                mask_sensitive_data(response.text()),
            )
            raise NetworkActionError(f"GET {mask_sensitive_data(url)} failed with status {response.status}")
        try:
            return response.json()
        except Exception as e:
            logger.error("Failed to parse JSON response: %s", e)
            raise
