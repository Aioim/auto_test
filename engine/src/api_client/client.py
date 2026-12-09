"""
API 测试客户端
"""

import json
import os
import re
import time
from collections.abc import Sequence
from typing import Any
from urllib.parse import urljoin

import allure
import requests
from jsonschema import Draft202012Validator, ValidationError, validate
from requests.exceptions import ConnectionError as RequestsConnectionError
from requests.exceptions import RequestException, SSLError
from requests.exceptions import Timeout as RequestsTimeout

from config import settings
from logger import logger
from logger.masking import MaskingEngine, mask_sensitive_data

# 单条响应进入日志/Allure 的最大字符数，避免大 body 撑爆报告与内存
MAX_RESPONSE_LOG_CHARS = 64 * 1024


# 敏感字段集合：每次使用时从当前配置读取（配置热重载后自动跟随，
# 不再固化导入时的旧集合 —— 否则 --env 切换后脱敏口径会静默失准）
def sensitive_keys() -> frozenset[str]:
    return frozenset(settings.log.SENSITIVE_KEYS)


# 仅这些方法可以安全重试（幂等），POST/PATCH 重试会产生重复数据
IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "PUT", "DELETE"})

# 允许原样透传给 requests.Session.request 的关键字参数白名单。
# 其余未知参数直接报错：旧实现静默透传，`json=` 会与显式 json= 冲突，
# 抛出的 TypeError 又不是 RequestException，重试与错误处理全部绕过。
_PASSTHROUGH_ARGS = frozenset(
    {
        "verify",
        "cert",
        "cookies",
        "allow_redirects",
        "stream",
        "proxies",
        "auth",
        "hooks",
    }
)

# 用于区分「字段不存在」与「字段值为 None」
_MISSING = object()


class APIClient:
    """API 客户端，支持重试、日志、Allure报告、断言链、上下文管理器"""

    def __init__(
        self,
        base_url: str,
        headers: dict | None = None,
        timeout: int = 30,
        max_tries: int = 3,
        backoff_base: float = 1.0,
        backoff_max: float = 10.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.default_timeout = timeout
        self.max_tries = max(1, max_tries)
        self.backoff_base = backoff_base
        self.backoff_max = backoff_max
        self.session = requests.Session()
        self.session.headers.update(headers or {"Content-Type": "application/json", "Accept": "application/json"})
        logger.info(f"API Client initialized: {self.base_url} (timeout={timeout}s)")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def request(
        self,
        method: str,
        endpoint: str,
        headers: dict | None = None,
        params: dict | None = None,
        json_data: dict | None = None,
        data: Any = None,
        files: dict | None = None,
        timeout: int | None = None,
        **kwargs,
    ) -> requests.Response:
        """
        发送 HTTP 请求。

        重试策略：只有幂等方法（GET/HEAD/OPTIONS/PUT/DELETE）才会自动重试，
        避免 POST/PATCH 因超时重试导致重复下单、重复创建等问题。

        注意：这里**不能**用 ``@allure.step("...")`` 装饰。allure 的
        ``StepContext`` 会调用 ``func_parameters()`` 把函数的全部实参
        （``json_data`` / ``headers`` 里的口令与 Authorization）写进报告的
        step parameters，彻底绕过 :meth:`_request_impl` 里的
        ``safe_params`` / ``safe_headers`` 脱敏。改成在函数体内显式开 step，
        标题只放脱敏后的方法 + 端点。
        """
        method = method.upper()
        # requests 的习惯写法是 json=...；本类形参叫 json_data，这里做一次
        # 别名映射，并拒绝未知参数（避免 duplicate keyword 的隐晦 TypeError）。
        if "json" in kwargs:
            json_alias = kwargs.pop("json")
            if json_alias is not None:
                if json_data is not None:
                    raise TypeError("json 与 json_data 只能传一个")
                json_data = json_alias
        unknown = set(kwargs) - _PASSTHROUGH_ARGS
        if unknown:
            raise TypeError(f"request() 收到不支持的参数 {sorted(unknown)}；JSON 请求体请用 json= 或 json_data=")
        call_kwargs: dict[str, Any] = {
            "headers": headers,
            "params": params,
            "json_data": json_data,
            "data": data,
            "files": files,
            "timeout": timeout if timeout is not None else self.default_timeout,
        }
        call_kwargs.update(kwargs)

        step_title = f"API 请求: {method} {self._mask_sensitive_strings(endpoint)}"
        with allure.step(step_title):
            if method in IDEMPOTENT_METHODS:
                return self._request_with_retry(method, endpoint, **call_kwargs)
            return self._request_impl(method, endpoint, **call_kwargs)

    def _request_with_retry(self, method: str, endpoint: str, **kwargs) -> requests.Response:
        """带指数退避重试的请求（仅限幂等方法，且只重试瞬时错误）"""
        last_exc: Exception | None = None
        for attempt in range(1, self.max_tries + 1):
            try:
                return self._request_impl(method, endpoint, **kwargs)
            except (RequestsTimeout, RequestsConnectionError) as exc:
                # 证书错误不要重试：重试也不会变好，还会刷错误日志
                if isinstance(exc, SSLError):
                    logger.error("TLS 证书校验失败，不重试: %s", self._mask_sensitive_strings(str(exc)))
                    raise
                last_exc = exc
                if attempt >= self.max_tries:
                    logger.error(
                        "请求最终失败，已尝试 %s 次: %s %s",
                        attempt,
                        method,
                        self._mask_sensitive_strings(str(endpoint)),
                    )
                    raise
                wait = min(self.backoff_base * (2 ** (attempt - 1)), self.backoff_max)
                logger.warning(
                    "请求失败，%.1f 秒后重试 (%s/%s): %s",
                    wait,
                    attempt,
                    self.max_tries,
                    self._mask_sensitive_strings(str(exc)),
                )
                time.sleep(wait)
        # 理论不可达，保留以防未来改动破坏循环
        if last_exc:
            raise last_exc
        raise RuntimeError(f"request retry loop exited unexpectedly: {method} {endpoint}")

    def _request_impl(
        self,
        method: str,
        endpoint: str,
        headers: dict | None = None,
        params: dict | None = None,
        json_data: dict | None = None,
        data: Any = None,
        files: dict | None = None,
        timeout: int = 30,
        **kwargs,
    ) -> requests.Response:
        """请求实现"""
        if endpoint.startswith(("http://", "https://")):
            url = endpoint
        elif endpoint.startswith("/"):
            url = f"{self.base_url}{endpoint}"
        else:
            url = urljoin(self.base_url + "/", endpoint)
        display_url = self._mask_sensitive_strings(url)
        stream = bool(kwargs.get("stream"))

        # 过滤敏感信息（params / body / headers 都要处理，否则 token 会进日志与报告）
        safe_params = self._filter_sensitive_info(params or {})
        safe_json = self._filter_sensitive_info(json_data or {})
        safe_headers = self._filter_sensitive_info(dict(headers or {}))

        logger.info(f"{method} {display_url}")

        # 企业自签 CA：EnvLoader 检测到证书后写 CUSTOM_CA_BUNDLE，但旧实现
        # 只写环境变量、没有任何消费者，TLS 校验仍然走系统信任库。
        # 这里把它真正交给 requests（显式传 verify= 的调用方优先）。
        if "verify" not in kwargs:
            ca_bundle = os.environ.get("CUSTOM_CA_BUNDLE", "").strip()
            if ca_bundle and os.path.exists(ca_bundle):
                kwargs["verify"] = ca_bundle
        if safe_json:
            logger.debug(f"Request body: {safe_json}")
        if safe_params:
            logger.debug(f"Request params: {safe_params}")

        start_time = time.time()
        try:
            response = self.session.request(
                method=method.upper(),
                url=url,
                headers=headers,
                params=params,
                json=json_data,
                data=data,
                files=files,
                timeout=timeout,
                **kwargs,
            )
            response_time = time.time() - start_time
            logger.info(f"Response status: {response.status_code} (耗时: {response_time:.2f}s)")

            # 智能过滤响应内容（stream=True 时不能消费流，跳过 body 读取）
            safe_response = "" if stream else self._filter_response_content(response)
            if safe_response:
                logger.debug(f"Response body (filtered): {safe_response}")

            # Allure 附加信息（headers 必须脱敏，Authorization/Cookie 不能进报告）
            allure.attach(
                f"{method} {display_url}\nParams: {safe_params}\nHeaders: {safe_headers}",
                name="Request",
                attachment_type=allure.attachment_type.TEXT,
            )
            if not stream:
                allure.attach(safe_response, name="Response", attachment_type=allure.attachment_type.TEXT)
            allure.attach(
                f"Response time: {response_time:.2f}s", name="Performance", attachment_type=allure.attachment_type.TEXT
            )

            return response

        except RequestException as e:
            response_time = time.time() - start_time
            # 异常原文常带完整 URL（含 query 里的 token/密码）与 body：
            # 不脱敏会把凭据写进日志和 Allure 错误附件
            safe_error = self._mask_sensitive_strings(str(e))
            logger.error(f"Request failed: {safe_error} (耗时: {response_time:.2f}s)")
            allure.attach(
                f"Request failed: {safe_error}",
                name="Error",
                attachment_type=allure.attachment_type.TEXT,
            )
            raise

    def _filter_response_content(self, response: requests.Response) -> str:
        """根据响应 Content-Type 智能过滤敏感信息（并限制日志/附件体积）"""
        content_type = response.headers.get("Content-Type", "").lower()
        try:
            if "json" in content_type:
                json_data = response.json()
                filtered = self._filter_sensitive_info(json_data)
                text = json.dumps(filtered, ensure_ascii=False, indent=2)
            else:
                text = self._mask_sensitive_strings(response.text)
            if len(text) > MAX_RESPONSE_LOG_CHARS:
                text = text[:MAX_RESPONSE_LOG_CHARS] + f"...(truncated, total={len(text)})"
            return text
        except Exception:
            raw_text = self._mask_sensitive_strings(response.text[:2000])
            return raw_text

    @staticmethod
    def _is_sensitive_key(key: str) -> bool:
        """判断字段名是否为敏感字段（与日志脱敏共用一套规则）

        旧实现自带一份后缀表，漏掉了 ``X-Auth-Token`` / ``X-Api-Key`` 这类
        header 名（以连字符分隔），导致自定义认证头原样进 Allure 报告。
        """
        return MaskingEngine.is_sensitive_key(key)

    @classmethod
    def _mask_sensitive_strings(cls, text: str) -> str:
        """
        对纯文本（URL、原始响应）做敏感值掩码。

        先按「键名 = 值」结构匹配，再交给日志脱敏引擎兜底 —— 否则
        ``Authorization: Bearer eyJ...`` 只遮住 "Bearer" 这个词本身，
        后面的 token 仍然原样返回。
        """
        if not text:
            return text
        # 先交给统一脱敏引擎（覆盖 Bearer/sessionid/JSON/冒号形式），
        # 再按敏感键兜底；反过来会把 "Bearer" 先替换掉，导致后面的
        # opaque token 失去匹配上下文。
        masked = mask_sensitive_data(text)
        keys = "|".join(sorted((re.escape(k) for k in sensitive_keys()), key=len, reverse=True))
        pattern = rf'(?i)("?)({keys})("?\s*[:=]\s*"?)([^"\s&,;}}]+)'
        return re.sub(pattern, r"\1\2\3***", masked)

    def get(self, endpoint: str, **kwargs) -> requests.Response:
        return self.request("GET", endpoint, **kwargs)

    def post(self, endpoint: str, **kwargs) -> requests.Response:
        return self.request("POST", endpoint, **kwargs)

    def put(self, endpoint: str, **kwargs) -> requests.Response:
        return self.request("PUT", endpoint, **kwargs)

    def patch(self, endpoint: str, **kwargs) -> requests.Response:
        return self.request("PATCH", endpoint, **kwargs)

    def delete(self, endpoint: str, **kwargs) -> requests.Response:
        return self.request("DELETE", endpoint, **kwargs)

    @allure.step("验证响应状态码")
    def assert_status(self, response: requests.Response, expected: int | Sequence[int]):
        if isinstance(expected, (list, tuple, set, frozenset)):
            if response.status_code not in expected:
                raise AssertionError(f"Expected status in {expected}, got {response.status_code}")
        elif response.status_code != expected:
            raise AssertionError(f"Expected status {expected}, got {response.status_code}")
        return self

    @allure.step("验证响应 JSON Schema")
    def assert_schema(self, response: requests.Response, schema: dict):
        try:
            validate(
                instance=response.json(),
                schema=schema,
                format_checker=Draft202012Validator.FORMAT_CHECKER,
            )
            logger.info("Schema validation passed")
        except ValidationError as e:
            logger.error(f"Schema validation failed: {e.message}")
            allure.attach(
                f"Schema validation failed: {e.message}",
                name="Schema Error",
                attachment_type=allure.attachment_type.TEXT,
            )
            raise
        return self

    @allure.step("验证响应字段")
    def assert_field(self, response: requests.Response, field: str, expected: Any):
        data = response.json()
        actual = self._get_nested_field(data, field, default=_MISSING)
        if actual is _MISSING:
            raise AssertionError(f"Field {field} not found in response")
        if actual != expected:
            raise AssertionError(f"Field {field}: expected {expected}, got {actual}")
        return self

    @allure.step("验证响应字段存在")
    def assert_field_exists(self, response: requests.Response, field: str):
        """
        验证字段存在。

        注意：字段值为 null 时视为「存在」——不能用 is not None 判断，
        否则 {"a": null} 会被误报为字段缺失。
        """
        data = response.json()
        actual = self._get_nested_field(data, field, default=_MISSING)
        if actual is _MISSING:
            raise AssertionError(f"Field {field} not found in response")
        return self

    @allure.step("验证响应字段包含")
    def assert_field_contains(self, response: requests.Response, field: str, expected: Any):
        data = response.json()
        actual = self._get_nested_field(data, field, default=_MISSING)
        if actual is _MISSING:
            raise AssertionError(f"Field {field} not found in response")
        if isinstance(actual, str):
            ok = str(expected) in actual
        elif isinstance(actual, (list, tuple, set, dict)):
            ok = expected in actual
        else:
            ok = actual == expected
        if not ok:
            raise AssertionError(f"Field {field}={actual!r} does not contain {expected!r}")
        return self

    @allure.step("验证响应时间")
    def assert_response_time(self, response: requests.Response, max_time: float):
        response_time = response.elapsed.total_seconds()
        if response_time > max_time:
            raise AssertionError(f"Response time {response_time:.2f}s exceeds maximum {max_time}s")
        logger.info(f"Response time {response_time:.2f}s within limit {max_time}s")
        return self

    def set_auth_token(self, token: str):
        """设置 Bearer Token 认证头"""
        self.session.headers.update({"Authorization": f"Bearer {token}"})
        return self

    def set_auth_header(self, header_value: str):
        """设置自定义 Authorization 头"""
        self.session.headers.update({"Authorization": header_value})
        return self

    def set_header(self, key: str, value: str):
        self.session.headers.update({key: value})
        return self

    def remove_header(self, key: str):
        if key in self.session.headers:
            del self.session.headers[key]
        return self

    def close(self):
        self.session.close()
        logger.info("API Client session closed")

    def _filter_sensitive_info(self, data: Any) -> Any:
        """递归过滤敏感信息（dict/list/tuple/set 与内嵌字符串都处理）"""
        if isinstance(data, dict):
            return {k: "***" if self._is_sensitive_key(k) else self._filter_sensitive_info(v) for k, v in data.items()}
        if isinstance(data, tuple) and len(data) == 2 and isinstance(data[0], str):
            # requests 的 params/cookies 支持 [(key, value), ...]，必须按键名判断
            key = data[0]
            return [key, "***" if self._is_sensitive_key(key) else self._filter_sensitive_info(data[1])]
        if isinstance(data, (list, tuple, set, frozenset)):
            return [self._filter_sensitive_info(item) for item in data]
        if isinstance(data, str):
            return mask_sensitive_data(data)
        return data

    @staticmethod
    def _get_nested_field(data: dict, field: str, default: Any = None) -> Any:
        """
        获取嵌套字段值（支持 a.b.c 形式）。

        Args:
            default: 字段不存在时返回的值。配合 _MISSING 哨兵可区分
                     「字段缺失」与「字段值为 None」。
        """
        result: Any = data
        for key in field.split("."):
            if isinstance(result, dict) and key in result:
                result = result[key]
            else:
                return default
        return result
