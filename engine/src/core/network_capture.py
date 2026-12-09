"""
网络请求捕获工具
支持：URL过滤、请求/响应体截断、JSON自动解析、同一接口多次调用检测、
显式等待特定响应、Page Object模式装饰器
"""

from __future__ import annotations

import fnmatch
import json
import sys
import time
from collections import defaultdict
from collections.abc import Callable
from re import Pattern
from typing import Any

from playwright.sync_api import Page, Request, Response
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from logger import logger, mask_structure
from utils import attach_json


def _make_response_predicate(matcher: Callable[[str], bool]) -> Callable[[Response], bool]:
    """把 URL 匹配器包装成 Playwright ``expect_response`` 需要的 response predicate。"""
    return lambda response: matcher(response.url)


def _make_fnmatch_matcher(pattern: str) -> Callable[[str], bool]:
    """生成 fnmatch 通配符匹配器；闭包立即绑定 pattern，避免循环变量晚绑定。"""
    return lambda url: fnmatch.fnmatch(url, pattern)


def _make_regex_matcher(pattern: Pattern[str]) -> Callable[[str], bool]:
    """生成正则匹配器；闭包立即绑定 pattern，避免循环变量晚绑定。"""
    return lambda url: pattern.search(url) is not None


class NetworkCapture:
    """
    网络请求捕获工具，支持按 URL 过滤。

    过滤规则支持：
        - 字符串：使用 fnmatch 通配符（* 和 ?），例如 "https://api.example.com/*"
        - 正则表达式：使用 re.Pattern 对象或字符串（自动编译）
        - 可调用对象：接收 URL 字符串，返回布尔值
    多个规则之间为“或”关系，任一匹配即捕获。

    特性：
        - 可配置请求体/响应体截断大小，避免内存溢出。
        - 自动处理重定向链，记录中间请求/响应。
        - 支持上下文管理器 (`with` 语句) 和 `capture` 方法两种使用方式。
        - 按时间顺序返回捕获的数据。
        - 捕获窗口以 ``capture()`` 调用时刻为起点，窗口外数据自动修剪，避免内存累积。
        - 支持显式等待特定响应（使用 Playwright 原生 expect_response，零轮询延迟）。
        - 提供 attach/detach 方法管理生命周期，避免重复注册。
        - 支持 JSON 自动解析：若请求/响应的 Content-Type 为 JSON 且 body 未截断，则存储为 Python 对象。
        - 支持同一接口多次调用检测：可记录每个 (URL, method) 的出现次数，并在条目中添加序号和总次数。

    注意：本类不是线程安全的，应在同一线程中使用。
    """

    DEFAULT_BINARY_MIME_TYPES = {
        "image/",
        "video/",
        "audio/",
        "application/octet-stream",
        "application/pdf",
        "application/zip",
        "application/gzip",
        "application/x-tar",
        "application/x-bzip2",
        "font/",
    }

    def __init__(
        self,
        page: Page,
        url_filters: str | Pattern | Callable[[str], bool] | list[str | Pattern | Callable[[str], bool]] | None = None,
        max_response_body_size: int | None = 10240,
        max_request_body_size: int | None = 1024,
        binary_mime_types: set[str] | None = None,
        wait_timeout: int = 15000,
        final_delay: float = 0,
        auto_attach: bool = False,
        parse_json: bool = True,
        track_duplicates: bool = True,
        url_normalizer: Callable[[str], str] | None = None,
    ):
        """
        初始化捕获器。

        :param page: Playwright 页面对象
        :param url_filters: URL 过滤规则，可以是单个规则或多个规则的列表
        :param max_response_body_size: 响应体最大长度（字符数），超过则截断；None 表示不截断
        :param max_request_body_size: 请求体最大长度（字符数），超过则截断；None 表示不截断
        :param binary_mime_types: 二进制 MIME 类型集合，命中则跳过响应体读取
        :param wait_timeout: 等待显式响应的超时时间（毫秒）
        :param final_delay: 捕获结束后额外的短暂延迟（秒），确保最后触发的监听完成
        :param auto_attach: 是否在构造时注册事件监听器（默认 False）。
                            为 False 时由 ``capture()`` 临时注册并在结束后注销，
                            避免"创建即泄漏监听器"；需要预热时显式 ``attach()``。
        :param parse_json: 是否自动将 JSON 格式的请求/响应体解析为 Python 对象（默认为 True）
        :param track_duplicates: 是否启用同一接口多次调用检测（默认为 True）
        :param url_normalizer: 用于标准化 URL 的函数，例如移除查询参数。接收原始 URL 字符串，返回标准化后的字符串。
                                默认使用原始 URL（不标准化）。仅在 track_duplicates=True 时生效。
        """
        self.page = page
        self.max_response_body_size = max_response_body_size
        self.max_request_body_size = max_request_body_size
        self.wait_timeout = wait_timeout
        self.final_delay = final_delay
        self.parse_json = parse_json
        self.track_duplicates = track_duplicates
        self.url_normalizer = url_normalizer

        if binary_mime_types is None:
            self.binary_mime_types = set(self.DEFAULT_BINARY_MIME_TYPES)
        else:
            self.binary_mime_types = binary_mime_types

        self._filters: list[Callable[[str], bool]] = []
        if url_filters is not None:
            self.set_filters(url_filters)

        self._requests: dict[Request, dict] = {}
        self._responses: dict[Request, dict] = {}
        # 传输层失败（abort / DNS 失败 / 连接重置）没有 response 事件，
        # 只挂 request/response 时这类请求永远「既无失败也无 5xx」。
        self._failures: dict[Request, dict] = {}
        # 内部响应体缓存，避免重复读取
        self._response_body_cache: dict[Response, str | Any | None] = {}
        # 最近一次 _merge_results 的 request -> entry 映射，用于显式响应精确配对
        self._entry_by_request: dict[Request, dict] = {}

        self._listeners_attached = False

        if auto_attach:
            self.attach()

    def attach(self):
        """注册事件监听器。如果已注册，则不做任何操作。"""
        if self._listeners_attached:
            return
        self.page.on("request", self._on_request)
        self.page.on("response", self._on_response)
        self.page.on("requestfailed", self._on_request_failed)
        self._listeners_attached = True

    def detach(self):
        """注销事件监听器。忽略 KeyError 异常。"""
        if not self._listeners_attached:
            return
        try:
            self.page.remove_listener("request", self._on_request)
        except KeyError:
            logger.debug("Listener 'request' not found or already removed")
        try:
            self.page.remove_listener("response", self._on_response)
        except KeyError:
            logger.debug("Listener 'response' not found or already removed")
        try:
            self.page.remove_listener("requestfailed", self._on_request_failed)
        except KeyError:
            logger.debug("Listener 'requestfailed' not found or already removed")
        self._listeners_attached = False

    def set_filters(self, filters: str | Pattern | Callable[[str], bool] | list[str | Pattern | Callable[[str], bool]]):
        """设置 URL 过滤规则。"""
        if not isinstance(filters, list):
            filters = [filters]
        self._filters = []
        for f in filters:
            self._filters.append(self._compile_filter(f))

    @staticmethod
    def _compile_filter(pattern: str | Pattern | Callable[[str], bool]) -> Callable[[str], bool]:
        if callable(pattern) and not isinstance(pattern, (str, Pattern)):
            return pattern
        elif isinstance(pattern, Pattern):
            return lambda url: pattern.search(url) is not None
        elif isinstance(pattern, str):
            return lambda url: fnmatch.fnmatch(url, pattern)
        else:
            raise TypeError(f"Unsupported filter type: {type(pattern)}")

    def _should_capture(self, url: str) -> bool:
        if not self._filters:
            return True
        return any(f(url) for f in self._filters)

    def _is_binary_content(self, content_type: str) -> bool:
        if not content_type:
            return False
        content_type_lower = content_type.lower()
        # 必须读实例属性：构造参数 binary_mime_types 此前完全无效
        return any(content_type_lower.startswith(mime) for mime in self.binary_mime_types)

    @staticmethod
    def _is_json_content(content_type: str) -> bool:
        """检查 Content-Type 是否为 JSON 类型。"""
        if not content_type:
            return False
        ct = content_type.lower()
        return ct.startswith("application/json") or "+json" in ct

    def _try_parse_json(self, body: str, content_type: str) -> str | Any | None:
        """
        尝试将 body 解析为 JSON。如果解析成功且内容未被截断，返回解析后的对象；
        否则返回原始字符串（可能已截断）。注意：截断后的字符串通常不是合法 JSON，直接返回截断字符串。
        """
        if not self.parse_json or not self._is_json_content(content_type):
            return body

        if body.endswith("...(truncated)"):
            return body

        try:
            parsed = json.loads(body)
            return parsed
        except json.JSONDecodeError:
            return body

    def _safe_get_post_data(self, request: Request) -> str | Any | None:
        try:
            body = request.post_data
            if body is None:
                return None

            truncated = False
            if self.max_request_body_size is not None and len(body) > self.max_request_body_size:
                body = body[: self.max_request_body_size] + "...(truncated)"
                truncated = True

            if not truncated and self.parse_json:
                content_type = request.headers.get("content-type", "")
                return self._try_parse_json(body, content_type)
            return body
        except Exception as e:
            # 仅捕获预期内异常，避免隐藏 MemoryError 等
            if isinstance(e, (MemoryError, KeyboardInterrupt, SystemExit)):
                raise
            logger.warning(f"Failed to read request body for {request.url}: {e}")
            return None

    def _safe_get_response_body(self, response: Response) -> str | Any | None:
        if response in self._response_body_cache:
            return self._response_body_cache[response]

        try:
            content_type = response.headers.get("content-type", "")
            if self._is_binary_content(content_type):
                self._response_body_cache[response] = None
                return None

            body = response.text()
            if body is None:
                self._response_body_cache[response] = None
                return None

            truncated = False
            if self.max_response_body_size is not None and len(body) > self.max_response_body_size:
                body = body[: self.max_response_body_size] + "...(truncated)"
                truncated = True

            if not truncated and self.parse_json:
                parsed = self._try_parse_json(body, content_type)
                self._response_body_cache[response] = parsed
                return parsed
            else:
                self._response_body_cache[response] = body
                return body
        except Exception as e:
            if isinstance(e, (MemoryError, KeyboardInterrupt, SystemExit)):
                raise
            logger.warning(f"Failed to read response body for {response.url}: {e}")
            self._response_body_cache[response] = None
            return None

    def _on_request(self, request: Request):
        if not self._should_capture(request.url):
            return
        info = {
            "url": request.url,
            "method": request.method,
            "headers": dict(request.headers),
            "post_data": self._safe_get_post_data(request),
            "timestamp": time.time(),
            "redirected_from": None,
            "body_truncated": False,
        }
        if request.redirected_from:
            info["redirected_from"] = request.redirected_from.url
        # 标记请求体是否被截断（由 _safe_get_post_data 返回的字符串判断）
        post_data = info["post_data"]
        if isinstance(post_data, str) and post_data.endswith("...(truncated)"):
            info["body_truncated"] = True
        self._requests[request] = info

    def _on_response(self, response: Response):
        request = response.request
        if request not in self._requests:
            return
        body = self._safe_get_response_body(response)
        resp_info = {
            "status": response.status,
            "status_text": response.status_text,
            "response_headers": dict(response.headers),
            "response_body": body,
            "body_truncated": isinstance(body, str) and body.endswith("...(truncated)"),
            # 窗口过滤用：请求可能在 capture() 之前发出，但响应落在窗口内
            "response_timestamp": time.time(),
        }
        if request.redirected_from:
            resp_info["redirected_from_url"] = request.redirected_from.url
        self._responses[request] = resp_info

    def _on_request_failed(self, request: Request):
        """记录传输层失败（abort / DNS / 连接重置 / TLS 失败）。

        Playwright 对失败请求**不会**触发 ``response`` 事件，只挂
        ``request``/``response`` 时这些请求在结果里永远没有结局，
        "没有 5xx / 没有错误" 之类断言会在漏掉它们的情况下通过。
        """
        if not self._should_capture(request.url):
            return
        try:
            failure = request.failure
        except Exception as exc:  # page 已关闭等
            logger.debug(f"Failed to read request.failure: {exc}")
            failure = None
        self._failures[request] = {
            "failed": True,
            "ok": False,
            "status": None,
            "failure_text": failure,
            "failure_timestamp": time.time(),
        }

    def _clear_data(self):
        self._requests.clear()
        self._responses.clear()
        self._response_body_cache.clear()
        self._entry_by_request.clear()
        self._failures.clear()

    @staticmethod
    def _in_window(req_info: dict, resp_info: dict, since: float) -> bool:
        """慢接口的请求可能早于窗口起点，只要响应落在窗口内也应返回。"""
        return req_info.get("timestamp", 0) >= since or resp_info.get("response_timestamp", 0) >= since

    def _merge_results(self, since: float | None = None) -> list[dict]:
        results = []
        self._entry_by_request = {}
        for req, req_info in self._requests.items():
            resp_info = self._responses.get(req, {})
            fail_info = self._failures.get(req, {})
            if since is not None and not self._in_window(req_info, {**resp_info, **fail_info}, since):
                continue
            # 失败条目会带上 failed / failure_text，并把 status 显式置 None，
            # 让"筛选 status >= 500"的调用方不会把它当成成功请求
            merged = {**req_info, **resp_info, **fail_info}
            # 若响应信息中有 body_truncated 字段，则合并后的条目包含该字段；若没有则设置为 False
            if "body_truncated" not in merged:
                merged["body_truncated"] = False
            results.append(merged)
            self._entry_by_request[req] = merged
        results.sort(key=lambda x: x["timestamp"])
        return results

    def _drain_pending_responses(self, settle_timeout: int) -> None:
        """动作结束后等待仍在途的响应落地。

        Playwright 的 request/response 事件是异步派发的：点击后立即返回时，
        慢接口的 response 可能还没触发 ``_on_response``，导致"没有 5xx"之类
        断言在空列表上假通过。这里以 50ms 为步长等待，直到没有未响应的请求
        或达到 ``settle_timeout``（毫秒）。
        """
        if settle_timeout <= 0 or not self._requests:
            return
        wait = getattr(self.page, "wait_for_timeout", None)
        if wait is None:
            return

        def _pending() -> list[Request]:
            # 已标记录失败（requestfailed）的请求不会有 response，不能算"在途"，
            # 否则每个失败请求都要空等满 settle_timeout
            return [req for req in self._requests if req not in self._responses and req not in self._failures]

        deadline = time.monotonic() + settle_timeout / 1000
        while _pending():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                logger.debug(
                    "Response drain timed out after %sms; %d request(s) still pending",
                    settle_timeout,
                    len(_pending()),
                )
                break
            try:
                wait(min(50, int(remaining * 1000) or 1))
            except Exception as exc:
                # page 已关闭/浏览器已断开：不必再等，按当前数据返回
                logger.debug(f"Response drain interrupted: {exc}")
                break

    def _prune_before(self, since: float) -> None:
        """只保留当前窗口内的数据，避免长跑用例里 ``_requests`` 无界增长。"""
        keep = {
            req
            for req, req_info in self._requests.items()
            if self._in_window(req_info, {**self._responses.get(req, {}), **self._failures.get(req, {})}, since)
        }
        self._requests = {req: info for req, info in self._requests.items() if req in keep}
        self._responses = {req: info for req, info in self._responses.items() if req in keep}
        self._failures = {req: info for req, info in self._failures.items() if req in keep}
        self._response_body_cache.clear()

    def _build_entry_from_response(self, response: Response) -> dict:
        """从 Response 对象构建完整的请求-响应条目（用于显式等待但未匹配过滤器的响应）。"""
        request = response.request
        req_info = {
            "url": request.url,
            "method": request.method,
            "headers": dict(request.headers),
            "post_data": self._safe_get_post_data(request),
            "timestamp": time.time(),
            "redirected_from": request.redirected_from.url if request.redirected_from else None,
            "body_truncated": False,
        }
        post_data = req_info["post_data"]
        if isinstance(post_data, str) and post_data.endswith("...(truncated)"):
            req_info["body_truncated"] = True

        body = self._safe_get_response_body(response)
        resp_info = {
            "status": response.status,
            "status_text": response.status_text,
            "response_headers": dict(response.headers),
            "response_body": body,
            "body_truncated": isinstance(body, str) and body.endswith("...(truncated)"),
            "redirected_from_url": request.redirected_from.url if request.redirected_from else None,
            "response_timestamp": time.time(),
        }
        merged = {**req_info, **resp_info}
        if "body_truncated" not in merged:
            merged["body_truncated"] = False
        return merged

    def _update_explicit_response_bodies(
        self, merged: list[dict], matched_responses: list[Response | None], debug: bool
    ):
        """
        对于显式等待到的响应，更新或补充其响应体。
        使用响应对象的 id 作为唯一标识，避免同 URL+Method 冲突。
        """
        if not matched_responses:
            return

        # 构建 id -> response 映射
        explicit_map = {id(resp): resp for resp in matched_responses if resp is not None}
        used_responses = set()

        def _set_body(entry: dict, resp: Response) -> None:
            body = self._safe_get_response_body(resp)
            entry["response_body"] = body
            entry["body_truncated"] = isinstance(body, str) and body.endswith("...(truncated)")

        # 优先按 response.request 的对象身份配对：同一 URL+Method 被调用多次时，
        # 仅靠 (url, method) 会把后一个响应体写到前一个条目上。
        for resp_id, resp in explicit_map.items():
            entry = self._entry_by_request.get(resp.request)
            if entry is None:
                continue
            _set_body(entry, resp)
            used_responses.add(resp_id)
            if debug:
                logger.debug(f"Updated response body by request identity: {resp.url}")

        # 兜底：没有身份映射的响应（例如未经过 _on_request 的显式响应）按 URL+Method 配对；
        # 已有响应状态的条目不再覆盖，避免把别的调用 body 写进来。
        for entry in merged:
            if "status" in entry:
                continue
            key = (entry.get("url"), entry.get("method"))
            candidate = None
            for resp_id, resp in explicit_map.items():
                if resp_id in used_responses:
                    continue
                if resp.url == key[0] and resp.request.method == key[1]:
                    candidate = resp
                    used_responses.add(resp_id)
                    break
            if candidate:
                _set_body(entry, candidate)
                if debug:
                    logger.debug(f"Updated response body: {key[0]} length {len(entry.get('response_body') or '')}")

        # 补充未在 merged 中的响应
        for resp_id, resp in explicit_map.items():
            if resp_id in used_responses:
                continue
            key = (resp.url, resp.request.method)
            exists = any(e.get("url") == key[0] and e.get("method") == key[1] for e in merged)
            if not exists:
                entry = self._build_entry_from_response(resp)
                merged.append(entry)
                if debug:
                    logger.debug(f"Added missing explicit response entry: {key[0]}")

        merged.sort(key=lambda x: x.get("timestamp", 0))

    def _enrich_with_duplicate_info(self, entries: list[dict]) -> list[dict]:
        """
        为每个条目添加重复调用信息：occurrence（当前是第几次）、total_occurrences（总次数）。
        使用标准化后的 URL（如果提供了 url_normalizer）和 HTTP 方法作为键。
        """
        if not self.track_duplicates:
            return entries

        # 统计每个 (normalized_url, method) 的出现次数
        counter: defaultdict[tuple[Any, Any], int] = defaultdict(int)
        for entry in entries:
            url = entry["url"]
            method = entry["method"]
            norm_url = self.url_normalizer(url) if self.url_normalizer else url
            key = (norm_url, method)
            counter[key] += 1

        # 再次遍历，为每个条目添加 occurrence（当前是第几次）
        occurrence_counter: defaultdict[tuple[Any, Any], int] = defaultdict(int)
        enriched = []
        for entry in entries:
            url = entry["url"]
            method = entry["method"]
            norm_url = self.url_normalizer(url) if self.url_normalizer else url
            key = (norm_url, method)
            occurrence_counter[key] += 1
            new_entry = entry.copy()
            new_entry["duplicate_info"] = {
                "occurrence": occurrence_counter[key],
                "total_occurrences": counter[key],
                "normalized_url": norm_url,
            }
            enriched.append(new_entry)
        return enriched

    def capture(
        self,
        action: Callable[[], Any],
        timeout: int | None = None,
        wait_for_responses: str | Pattern | list[str | Pattern] | None = None,
        additional_wait: Callable[[], None] | None = None,
        ensure_response_body: bool = True,
        settle_timeout: int = 1000,
        debug: bool = False,
    ) -> list[dict]:
        """
        在执行 action 期间捕获所有网络请求。

        :param action: 无参数的同步操作（如点击、填表单等）
        :param timeout: 等待的超时时间（毫秒），覆盖实例默认值；None 使用实例设置
        :param wait_for_responses: 需要额外显式等待并强制读取完整响应体的 URL 模式列表
                                   （字符串通配符或正则表达式）。使用 Playwright 原生 expect_response，零延迟。
                                   默认 None（不显式等待）：传 ``"*"`` 时每个匹配器都在等
                                   "任意响应"，动作若不发请求就要空等满 ``timeout``。
        :param additional_wait: 额外的自定义等待条件（如 page.wait_for_selector）
        :param ensure_response_body: 如果为 True，对于通过 wait_for_responses 捕获的响应，会使用
                                      response.text() 强制读取并替换原有响应体（可能因二进制而失败）。
        :param settle_timeout: 动作结束后等待在途响应落地的上限（毫秒，默认 1000）；
                               传 0 关闭。慢接口的 response 事件可能晚于动作返回。
        :param debug: 如果为 True，打印详细的匹配日志，用于排查问题
        :return: 捕获到的请求/响应列表，按时间排序。如果启用了 track_duplicates，每个条目会额外包含
                 'duplicate_info' 字段，包含 'occurrence'（当前调用序号）、'total_occurrences'（总调用次数）
                 和 'normalized_url'（标准化后的 URL）。
        """
        # 捕获窗口：不能在这里 _clear_data()。否则窗口开始前已 attach 的请求
        # 会被抹掉，随后到达的响应因 request not in _requests 被整条丢弃，
        # 慢接口就变成"既无请求也无响应"（"没有 5xx"断言假通过）。
        window_start = time.time()

        matchers: list[Callable[[str], bool]] = []
        if wait_for_responses:
            if not isinstance(wait_for_responses, list):
                wait_for_responses = [wait_for_responses]
            for pattern in wait_for_responses:
                if isinstance(pattern, str):
                    matchers.append(_make_fnmatch_matcher(pattern))
                elif isinstance(pattern, Pattern):
                    matchers.append(_make_regex_matcher(pattern))
                else:
                    raise TypeError(f"Unsupported wait_for_responses type: {type(pattern)}")

        # 由本次 capture 临时 attach 的，结束后负责 detach，避免监听器泄漏
        attached_here = not self._listeners_attached
        if attached_here:
            self.attach()

        effective_timeout = timeout if timeout is not None else self.wait_timeout
        matched_responses: list[Response | None] = []
        contexts = []
        futures = []
        exc_info: tuple | None = None

        try:
            if matchers and effective_timeout > 0:
                for matcher in matchers:
                    cm = self.page.expect_response(_make_response_predicate(matcher), timeout=effective_timeout)
                    future = cm.__enter__()
                    contexts.append(cm)
                    futures.append(future)

                action()

                matched_responses = []
                for idx, future in enumerate(futures):
                    try:
                        resp = future.value
                        matched_responses.append(resp)
                        if debug:
                            logger.debug(f"Explicitly matched response [{idx}]: {resp.url}")
                    except PlaywrightTimeoutError:
                        matched_responses.append(None)
                        if debug:
                            logger.debug(f"Timeout waiting for response [{idx}]")
                    except Exception as e:
                        if isinstance(e, (MemoryError, KeyboardInterrupt, SystemExit)):
                            raise
                        logger.warning(f"Unexpected error while getting response: {e}")
                        matched_responses.append(None)
            else:
                action()

            if additional_wait:
                additional_wait()

            # 显式等待只覆盖 wait_for_responses 指定的接口；其他慢接口在这里补一次
            # 短暂 drain，避免捕获结果缺少 response 状态。
            self._drain_pending_responses(settle_timeout)

            if self.final_delay > 0:
                time.sleep(self.final_delay)

        except BaseException:
            # 先保存现场再重抛，finally 里要用它取消 future
            exc_info = sys.exc_info()
            raise
        finally:
            try:
                for cm in contexts:
                    try:
                        # 异常路径必须传入真实 exc_info：Playwright 的同步 context
                        # manager 在 exc_val 为空时会阻塞等事件，失败用例会先卡满
                        # 超时再抛原异常；传异常则直接 cancel 等待中的 future。
                        cm.__exit__(*(exc_info or (None, None, None)))
                    except Exception as e:
                        if isinstance(e, (MemoryError, KeyboardInterrupt, SystemExit)):
                            raise
                        logger.debug(f"Error exiting expect_response context: {e}")

                merged = self._merge_results(since=window_start)
                if ensure_response_body and matched_responses:
                    self._update_explicit_response_bodies(merged, matched_responses, debug)
                self._prune_before(window_start)
            finally:
                if attached_here:
                    self.detach()

        # 添加重复调用信息
        if self.track_duplicates:
            merged = self._enrich_with_duplicate_info(merged)

        return merged

    def reset(self):
        self._clear_data()

    def cleanup(self):
        self.detach()
        self._clear_data()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.cleanup()

    @property
    def requests(self) -> dict[Request, dict]:
        return self._requests.copy()

    @property
    def responses(self) -> dict[Request, dict]:
        return self._responses.copy()

    def get_captured_data(self) -> list[dict]:
        data = self._merge_results()
        if self.track_duplicates:
            data = self._enrich_with_duplicate_info(data)
        return data

    @staticmethod
    def failed_requests(entries: list[dict]) -> list[dict]:
        """筛出传输层失败的条目（abort / DNS / 连接重置）

        这些请求没有 HTTP 状态码，``status >= 500`` 之类的断言看不到它们，
        需要单独检查：``assert not NetworkCapture.failed_requests(entries)``。
        """
        return [entry for entry in entries if entry.get("failed") is True]


# ========== 装饰器 ==========
def network_capture(page_or_getter=None, return_original=False, **capture_config):
    """
    装饰器工厂，用于捕获被装饰函数执行期间的所有网络请求。

    用法示例：
        # 普通函数：直接传入 Page 对象
        @network_capture(page)
        def my_action():
            page.click("#btn")
        captured = my_action()   # captured 是 List[Dict]

        # 同时获取原函数返回值
        @network_capture(page, return_original=True)
        def my_action():
            return page.title()
        captured, title = my_action()

        # Page Object 实例方法：自动从 self.page 获取 Page 对象
        class LoginPage(BasePage):
            @network_capture()
            def do_login(self, username, password):
                self.page.fill("#username", username)
                self.page.fill("#password", password)
                self.page.click("#login")
        captured = login_page.do_login("alice", "123456")

        # 自定义 Page 属性名
        @network_capture(page_attr='browser')
        def search(self, keyword):
            self.browser.fill("#search", keyword)

        # 传递其他配置（url_filters, parse_json, track_duplicates 等）
        @network_capture(page, url_filters="**/api/**", parse_json=True)
        def api_call():
            ...

    :param page_or_getter: Page 对象，或 None（表示从实例的指定属性获取）
    :param return_original: 是否同时返回原函数返回值。若为 True，则返回 (captured_data, original_result) 元组；
                            否则仅返回 captured_data（默认）。
    :param capture_config:
        - 构造参数：url_filters, max_response_body_size, max_request_body_size,
                     binary_mime_types, wait_timeout, final_delay, auto_attach,
                     parse_json, track_duplicates, url_normalizer
        - capture 方法参数：timeout, wait_for_responses, additional_wait,
                             ensure_response_body, debug
        - 特殊参数：page_attr（默认 'page'），用于指定实例中 Page 对象的属性名
    :return: 装饰后的函数
    """
    # 处理无参数直接装饰的情况：@network_capture
    if callable(page_or_getter) and not isinstance(page_or_getter, Page):
        func = page_or_getter
        return network_capture(return_original=return_original, **capture_config)(func)

    # 分离 capture 方法的参数
    method_params = {}
    method_keys = {"timeout", "wait_for_responses", "additional_wait", "ensure_response_body", "debug"}
    for key in method_keys:
        if key in capture_config:
            method_params[key] = capture_config.pop(key)

    page_attr = capture_config.pop("page_attr", "page")  # 实例属性名，默认为 'page'

    def decorator(func: Callable) -> Callable:
        def wrapper(*args, **kwargs):
            # 确定 page 对象（两个分支都会收窄为 Page，声明为可空仅是中间态）
            page: Page | None
            if isinstance(page_or_getter, Page):
                page = page_or_getter
            else:
                # 假设第一个参数是实例（self）
                if not args:
                    raise TypeError("实例方法必须至少有一个参数（self）或显式传入 Page 对象")
                instance = args[0]
                page = getattr(instance, page_attr, None)
                if not isinstance(page, Page):
                    raise TypeError(f"无法从实例获取 Playwright Page 对象：属性 '{page_attr}' 不存在或不是 Page 类型")

            # 使用上下文管理器自动清理监听器
            with NetworkCapture(page, **capture_config) as capture:
                # 执行原函数并可能捕获返回值
                result = None

                def action():
                    nonlocal result
                    result = func(*args, **kwargs)

                captured = capture.capture(action, **method_params)
                # 附件会被归档/分享：headers、post_data、response_body 里的
                # Authorization/Cookie/token 必须先脱敏
                attach_json(mask_structure(captured), name=f"Network_Capture_{func.__name__}")

                if return_original:
                    return captured, result
                else:
                    return captured

        return wrapper

    return decorator
