"""
敏感数据脱敏引擎
提供高性能的敏感信息掩码功能，支持缓存和流式处理
"""

import re
from functools import lru_cache

from config import settings


# 延迟到使用时读取，避免模块导入期就固定配置（配置 reload 后仍然生效）
def _log_config():
    return settings.log


class MaskingEngine:
    """高性能脱敏引擎"""

    _SHORT_THRESHOLD = 100
    _CACHE_THRESHOLD = 500

    # 脱敏模式库
    _PATTERNS = {
        "auth": [
            # ---- 连接串（DSN）里的口令 ----
            # 形如 ``mysql://root:hunter2@10.0.0.1/db``。旧规则按 key=value
            # 匹配，DSN 里既没有敏感 key 也没有 ``=``，口令原样落盘；
            # 而 DSN 正是网络附件/数据库错误日志里最常见的凭据形态。
            (
                re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://[^:/\s@]*:)([^@\s/'\"]+)(@)"),
                r"\1******\3",
            ),
            # ---- 整行 header ----
            # 形如 ``Authorization: Bearer xxx`` / ``Cookie: a=b; c=d`` /
            # ``X-Api-Key: k``。值整体替换，避免 header 里的凭据原样落盘。
            (
                re.compile(
                    r"(?im)^(\s*(?:authorization|proxy-authorization|cookie|set-cookie|"
                    r"x-api-key|x-auth-token|private-token|x-csrf-token)\s*:\s*).+$"
                ),
                r"\1***",
            ),
            # ---- 认证方案前缀 ----
            (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{4,}"), r"\1 ***"),
            # ---- 行中任意位置的授权/会话 header（不要求行首） ----
            (
                re.compile(r"(?i)\b(authorization|proxy-authorization|cookie|set-cookie)\b\s*:\s*.+"),
                r"\1: ***",
            ),
            # ---- 引号包裹的值（值里可能有空格）----
            # ``password="my secret pass"`` 走下面的无引号规则只会遮到第一个
            # 空格（``password=****** secret pass"``），尾部明文照旧泄露。
            # 必须整体替换引号内的内容。
            (
                re.compile(
                    r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|apikey|access_token|"
                    r"refresh_token|x-api-key|x-auth-token|private-token|client_secret)\b"
                    r"(\s*[:=]\s*)(['\"])([^'\"]*)\3"
                ),
                r"\1\2\3******\3",
            ),
            # ---- 通用 key:value / key=value（单双引号、冒号、裸数字） ----
            # 覆盖 ``password: 12345678``、``'token': 'abc'``、``X-Api-Key: k``
            (
                re.compile(
                    r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|apikey|access_token|"
                    r"refresh_token|x-api-key|x-auth-token|private-token|client_secret)\b"
                    r"\s*(['\"]?)\s*([:=])\s*(['\"]?)([^'\"\s&,;}]+)"
                ),
                r"\1\2\3\4******",
            ),
            # ---- 会话类 cookie 参数（sessionid 是认证 cookie，必须遮） ----
            (
                re.compile(
                    r"(?i)\b(sessionid|jsessionid|phpsessid|csrftoken|xsrf-token|_session_id)="
                    r'([^&\s;,"\'}]+)'
                ),
                r"\1=******",
            ),
            # ---- URL 路径里的 JWT（形如 /reset/eyJhbGciOi..../confirm） ----
            (re.compile(r"\beyJ[A-Za-z0-9_-]{6,}(?:\.[A-Za-z0-9_-]+){0,2}"), "******"),
            # ---- URL 路径里的普通高熵 token（/reset/abc123.../confirm） ----
            (
                re.compile(r"(?i)(/(?:reset|confirm|verify|activate|invite)/)([A-Za-z0-9_-]{8,})"),
                r"\1******",
            ),
            # ---- JSON 格式字段（引号值） ----
            (re.compile(r'(?i)("password"\s*:\s*")[^"]+(")'), r"\1******\2"),
            (re.compile(r'(?i)("token"\s*:\s*")[^"]+(")'), r"\1******\2"),
            (re.compile(r'(?i)("api_key"\s*:\s*")[^"]+(")'), r"\1******\2"),
            (re.compile(r'(?i)("apikey"\s*:\s*")[^"]+(")'), r"\1******\2"),
            (re.compile(r'(?i)("authorization"\s*:\s*")[^"]+(")'), r"\1******\2"),
            (re.compile(r'(?i)("secret"\s*:\s*")[^"]+(")'), r"\1******\2"),
            (re.compile(r'(?i)("cookie"\s*:\s*")[^"]+(")'), r"\1******\2"),
            # ---- JSON 裸值（数字 / 布尔 / null / 未加引号） ----
            # 旧规则只认带引号的值，``{"password": 12345678}`` 会原样落盘。
            (
                re.compile(
                    r'(?i)("(?:password|pwd|pass|secret|token|api_key|apikey|authorization|'
                    r'cookie|access_token|refresh_token)"\s*:\s*)'
                    r'(?:"[^"]*"|-?\d+(?:\.\d+)?|true|false|null)'
                ),
                r'\1"******"',
            ),
            # ---- 查询参数格式 ----
            (re.compile(r"(?i)(password=)[^&\s]+"), r"\1******"),
            (re.compile(r"(?i)(pwd=)[^&\s]+"), r"\1******"),
            (re.compile(r"(?i)(token=)[^&\s]+"), r"\1******"),
            (re.compile(r"(?i)(api_key=)[^&\s]+"), r"\1******"),
            (re.compile(r"(?i)(apikey=)[^&\s]+"), r"\1******"),
            (re.compile(r"(?i)(authorization=)[^&\s]+"), r"\1******"),
            (re.compile(r"(?i)(secret=)[^&\s]+"), r"\1******"),
        ],
        "pii": [
            # 电子邮箱
            (re.compile(r"(?i)\b([a-zA-Z0-9._%+-]+)@([a-zA-Z0-9.-]+\.[a-zA-Z]{2,})\b"), r"***@\2"),
            # 身份证号码（18位）—— 放在手机号之前，避免长号码被截断误判
            (
                re.compile(
                    r"(?<!\d)([1-9]\d{5})(18|19|20)\d{2}(0[1-9]|1[0-2])"
                    r"(0[1-9]|[12]\d|3[01])(\d{3})([0-9Xx])(?!\d)"
                ),
                r"\1**********\6",
            ),
            # 手机号码（中国大陆）
            # (?<!\d)/(?!\d) 保证前后不紧邻数字，避免咬住订单号/时间戳中的 11 位子串
            (re.compile(r"(?<!\d)(1[3-9]\d)(\d{4})(\d{4})(?!\d)"), r"\1****\3"),
            # 注意：这里刻意不做「16~19 位裸数字 = 银行卡」的推断。
            # 订单号、流水号、雪花 ID 同样是 16~19 位数字，一律脱敏会让日志失去
            # 可诊断性。银行卡改为只按字段名识别，见 _PATTERNS['credit_card']。
        ],
        "credit_card": [
            # JSON 字段名
            (re.compile(r'(?i)("(?:credit_card|card_no|card_number|pan)"\s*:\s*")[^"]+(")'), r"\1******\2"),
            # 查询参数
            (re.compile(r"(?i)((?:credit_card|card_no|card_number|pan)=)[^&\s]+"), r"\1******"),
        ],
    }

    @staticmethod
    def _apply(text: str) -> str:
        """按顺序应用全部脱敏规则（唯一实现，供直接/缓存两条路径复用）"""
        result = text
        for category in MaskingEngine._PATTERNS.values():
            for pattern, repl in category:
                if pattern.search(result):
                    result = pattern.sub(repl, result)
        return result

    @staticmethod
    @lru_cache(maxsize=256)
    def _cached_mask(text: str) -> str:
        """缓存的脱敏方法（适用于长文本，如完整响应体）"""
        return MaskingEngine._apply(text)

    @classmethod
    def clear_cache(cls) -> None:
        """清空内部缓存"""
        cls._cached_mask.cache_clear()

    @staticmethod
    def is_sensitive_key(key: str, sensitive_keys: set | None = None) -> bool:
        """
        判断字段名是否为敏感字段。

        规则：精确命中敏感集合，或以常见敏感后缀结尾。
        避免用子串匹配（否则 monkey 会因为包含 key 被误判）。

        分隔符先归一化：``X-Auth-Token`` / ``x_auth_token`` 这类 header 名
        在 HTTP 里很常见，旧实现只认下划线，导致自定义 token 头不脱敏。
        """
        k = str(key).lower()
        normalized = k.replace("-", "_").replace(" ", "_")
        keys = sensitive_keys if sensitive_keys is not None else _log_config().SENSITIVE_KEYS
        if k in keys or normalized in keys:
            return True
        return any(
            normalized.endswith(suffix) for suffix in ("_token", "_secret", "_password", "_pwd", "_key", "_apikey")
        )

    @staticmethod
    def mask(text: str) -> str:
        """
        对输入文本执行脱敏操作

        Args:
            text: 待脱敏的字符串

        Returns:
            脱敏后的字符串；若输入非字符串则原样返回
        """
        if not isinstance(text, str) or not text:
            return text

        if len(text) < MaskingEngine._SHORT_THRESHOLD:
            return MaskingEngine._apply(text)
        return MaskingEngine._cached_mask(text)


def mask_sensitive_data(message):
    """
    便捷脱敏函数

    Args:
        message: 任意类型，仅当为字符串时进行脱敏

    Returns:
        脱敏后的结果（非字符串原样返回）
    """
    if isinstance(message, str):
        return MaskingEngine.mask(message)
    return message


def mask_structure(data):
    """递归脱敏任意结构（dict/list/tuple/str），用于 Allure 附件等"""
    if isinstance(data, dict):
        return mask_dict_values(data)
    if isinstance(data, (list, tuple)):
        return [mask_structure(item) for item in data]
    if isinstance(data, str):
        return mask_sensitive_data(data)
    return data


def mask_dict_values(data: dict, sensitive_keys: set[str] | None = None) -> dict:
    """
    对字典中的敏感字段值进行脱敏

    Args:
        data: 原始字典
        sensitive_keys: 需要脱敏的键名集合，若为 None 则使用配置中的 SENSITIVE_KEYS

    Returns:
        新字典，敏感字段值替换为 '******'
    """
    if sensitive_keys is None:
        sensitive_keys = set(_log_config().SENSITIVE_KEYS)

    result: dict = {}
    for key, value in data.items():
        if MaskingEngine.is_sensitive_key(key, sensitive_keys):
            result[key] = "******"
        elif isinstance(value, dict):
            result[key] = mask_dict_values(value, sensitive_keys)
        elif isinstance(value, list):
            result[key] = [
                mask_dict_values(item, sensitive_keys)
                if isinstance(item, dict)
                else mask_sensitive_data(item)
                if isinstance(item, str)
                else item
                for item in value
            ]
        elif isinstance(value, str):
            # 非敏感 key 的值也可能是 ``Referer: ...?sessionid=...`` 这类
            # 含凭据的 URL，必须继续走文本脱敏
            result[key] = mask_sensitive_data(value)
        else:
            result[key] = value
    return result
