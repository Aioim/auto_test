"""
API 测试客户端
"""
import json
import re
import time
from typing import Any, Dict, List, Optional, Union

import allure
import requests
from jsonschema import ValidationError, validate

from config import settings
from logger import logger
from requests.exceptions import RequestException

# 统一复用配置中的敏感字段集合，避免各处重复定义且口径不一
SENSITIVE_KEYS = frozenset(settings.log.SENSITIVE_KEYS)

# 仅这些方法可以安全重试（幂等），POST/PATCH 重试会产生重复数据
IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "PUT", "DELETE"})

# 用于区分「字段不存在」与「字段值为 None」
_MISSING = object()


class APIClient:
    """API 客户端，支持重试、日志、Allure报告、断言链、上下文管理器"""

    def __init__(
        self,
        base_url: str,
        headers: Dict = None,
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
        self.session.headers.update(headers or {
            "Content-Type": "application/json",
            "Accept": "application/json"
        })
        logger.info(f"API Client initialized: {self.base_url} (timeout={timeout}s)")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    @allure.step("API 请求: {method} {endpoint}")
    def request(
            self,
            method: str,
            endpoint: str,
            headers: Dict = None,
            params: Dict = None,
            json_data: Dict = None,
            data: Any = None,
            files: Dict = None,
            timeout: Optional[int] = None,
            **kwargs
    ) -> requests.Response:
        """
        发送 HTTP 请求。

        重试策略：只有幂等方法（GET/HEAD/OPTIONS/PUT/DELETE）才会自动重试，
        避免 POST/PATCH 因超时重试导致重复下单、重复创建等问题。
        """
        method = method.upper()
        call_kwargs: Dict[str, Any] = {
            "headers": headers,
            "params": params,
            "json_data": json_data,
            "data": data,
            "files": files,
            "timeout": timeout if timeout is not None else self.default_timeout,
        }
        call_kwargs.update(kwargs)

        if method in IDEMPOTENT_METHODS:
            return self._request_with_retry(method, endpoint, **call_kwargs)
        return self._request_impl(method, endpoint, **call_kwargs)

    def _request_with_retry(self, method: str, endpoint: str, **kwargs) -> requests.Response:
        """带指数退避重试的请求（仅限幂等方法）"""
        last_exc: Optional[Exception] = None
        for attempt in range(1, self.max_tries + 1):
            try:
                return self._request_impl(method, endpoint, **kwargs)
            except RequestException as exc:
                last_exc = exc
                if attempt >= self.max_tries:
                    logger.error(
                        "请求最终失败，已尝试 %s 次: %s %s", attempt, method, endpoint
                    )
                    raise
                wait = min(self.backoff_base * (2 ** (attempt - 1)), self.backoff_max)
                logger.warning(
                    "请求失败，%.1f 秒后重试 (%s/%s): %s", wait, attempt, self.max_tries, exc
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
            headers: Dict = None,
            params: Dict = None,
            json_data: Dict = None,
            data: Any = None,
            files: Dict = None,
            timeout: int = 30,
            **kwargs
    ) -> requests.Response:
        """请求实现"""
        url = f"{self.base_url}{endpoint}"
        display_url = self._mask_sensitive_strings(url)

        # 过滤敏感信息（params / body / headers 都要处理，否则 token 会进日志与报告）
        safe_params = self._filter_sensitive_info(params or {})
        safe_json = self._filter_sensitive_info(json_data or {})
        safe_headers = self._filter_sensitive_info(dict(headers or {}))

        logger.info(f"{method} {display_url}")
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
                **kwargs
            )
            response_time = time.time() - start_time
            logger.info(f"Response status: {response.status_code} (耗时: {response_time:.2f}s)")

            # 智能过滤响应内容
            safe_response = self._filter_response_content(response)
            logger.debug(f"Response body (filtered): {safe_response}")

            # Allure 附加信息（headers 必须脱敏，Authorization/Cookie 不能进报告）
            allure.attach(
                f"{method} {display_url}\nParams: {safe_params}\nHeaders: {safe_headers}",
                name="Request",
                attachment_type=allure.attachment_type.TEXT
            )
            allure.attach(
                safe_response,
                name="Response",
                attachment_type=allure.attachment_type.TEXT
            )
            allure.attach(
                f"Response time: {response_time:.2f}s",
                name="Performance",
                attachment_type=allure.attachment_type.TEXT
            )

            return response

        except RequestException as e:
            response_time = time.time() - start_time
            logger.error(f"Request failed: {e} (耗时: {response_time:.2f}s)")
            allure.attach(
                f"Request failed: {e}",
                name="Error",
                attachment_type=allure.attachment_type.TEXT
            )
            raise

    def _filter_response_content(self, response: requests.Response) -> str:
        """根据响应 Content-Type 智能过滤敏感信息"""
        content_type = response.headers.get("Content-Type", "").lower()
        try:
            if "application/json" in content_type:
                json_data = response.json()
                filtered = self._filter_sensitive_info(json_data)
                return json.dumps(filtered, ensure_ascii=False, indent=2)
            else:
                raw_text = response.text[:1000]
                return self._mask_sensitive_strings(raw_text)
        except Exception:
            raw_text = response.text[:500]
            return self._mask_sensitive_strings(raw_text)

    @staticmethod
    def _is_sensitive_key(key: str) -> bool:
        """判断字段名是否为敏感字段（精确匹配 + 常见后缀）"""
        k = str(key).lower()
        if k in SENSITIVE_KEYS:
            return True
        return any(
            k.endswith(suffix)
            for suffix in ("_token", "_secret", "_password", "_pwd", "_key", "_apikey")
        )

    @classmethod
    def _mask_sensitive_strings(cls, text: str) -> str:
        """
        对纯文本（URL、原始响应）做敏感值掩码。

        只匹配「键名 = 值」结构，避免把 key 当作普通单词误伤。
        """
        if not text:
            return text
        keys = "|".join(sorted((re.escape(k) for k in SENSITIVE_KEYS), key=len, reverse=True))
        pattern = rf'(?i)("?)({keys})("?\s*[:=]\s*"?)([^"\s&,;}}]+)'
        return re.sub(pattern, r"\1\2\3***", text)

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
    def assert_status(self, response: requests.Response, expected: Union[int, List[int]]):
        if isinstance(expected, list):
            assert response.status_code in expected, \
                f"Expected status in {expected}, got {response.status_code}"
        else:
            assert response.status_code == expected, \
                f"Expected status {expected}, got {response.status_code}"
        return self

    @allure.step("验证响应 JSON Schema")
    def assert_schema(self, response: requests.Response, schema: Dict):
        try:
            validate(instance=response.json(), schema=schema)
            logger.info("Schema validation passed")
        except ValidationError as e:
            logger.error(f"Schema validation failed: {e.message}")
            allure.attach(
                f"Schema validation failed: {e.message}",
                name="Schema Error",
                attachment_type=allure.attachment_type.TEXT
            )
            raise
        return self

    @allure.step("验证响应字段")
    def assert_field(self, response: requests.Response, field: str, expected: Any):
        data = response.json()
        actual = self._get_nested_field(data, field, default=_MISSING)
        assert actual is not _MISSING, f"Field {field} not found in response"
        assert actual == expected, f"Field {field}: expected {expected}, got {actual}"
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
        assert actual is not _MISSING, f"Field {field} not found in response"
        return self

    @allure.step("验证响应字段包含")
    def assert_field_contains(self, response: requests.Response, field: str, expected: Any):
        data = response.json()
        actual = self._get_nested_field(data, field, default=_MISSING)
        assert actual is not _MISSING, f"Field {field} not found in response"
        assert expected in str(actual), f"Field {field} does not contain {expected}"
        return self

    @allure.step("验证响应时间")
    def assert_response_time(self, response: requests.Response, max_time: float):
        response_time = response.elapsed.total_seconds()
        assert response_time <= max_time, \
            f"Response time {response_time:.2f}s exceeds maximum {max_time}s"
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
        """递归过滤敏感信息"""
        if isinstance(data, dict):
            return {
                k: "***" if self._is_sensitive_key(k) else self._filter_sensitive_info(v)
                for k, v in data.items()
            }
        if isinstance(data, list):
            return [self._filter_sensitive_info(item) for item in data]
        return data

    @staticmethod
    def _get_nested_field(data: Dict, field: str, default: Any = None) -> Any:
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
