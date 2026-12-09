"""
脱敏规则回归测试

对应代码审视批次 A 的 A5：旧规则只覆盖「JSON 引号值 + key=value」两种形态，
``Authorization: Bearer`` / ``X-Api-Key`` / 会话 cookie / 裸数字 JSON / URL 路径
里的 JWT 全部原样落盘；异常堆栈更是完全绕过 filter。
"""

import io
import logging
import signal

import pytest

from logger.filters import SensitiveDataFilter
from logger.formatters import SecurityFormatter
from logger.masking import MaskingEngine, mask_dict_values, mask_sensitive_data


@pytest.mark.parametrize(
    ("raw", "secret"),
    [
        ("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.abc.def", "eyJhbGciOiJIUzI1NiJ9"),
        ("GET /api?sessionid=abc123&jsessionid=zzz", "abc123"),
        ("Cookie: sessionid=abc123; csrftoken=x", "abc123"),
        ("X-Api-Key: k-12345", "k-12345"),
        ('{"password": 12345678}', "12345678"),
        ('{"access_token": null}', "null"),
        ("POST /reset/eyJhbGciOiJIUzI1NiJ9.abc/confirm", "eyJhbGciOiJIUzI1NiJ9"),
    ],
)
def test_masks_common_credential_shapes(raw, secret):
    masked = mask_sensitive_data(raw)
    assert secret not in masked
    assert "***" in masked


def test_plain_text_is_not_over_masked():
    text = "normal log about keyboard, shipping and passed checks"
    assert mask_sensitive_data(text) == text


@pytest.mark.parametrize(
    ("raw", "secret"),
    [
        # 引号里的值可能带空格：旧的无引号规则只遮到第一个空格
        ('password="my secret pass"', "secret pass"),
        ("token='a b c'", "a b c"),
        ("secret: 'x y z'", "y z"),
        # 连接串（DSN）：既没有敏感 key 也没有 '='，旧规则完全不匹配
        ("mysql://root:hunter2@10.0.0.1:3306/db", "hunter2"),
        ("postgres://app:p%40ss@db.local/app", "p%40ss"),
        ("redis://:s3cret@cache:6379/0", "s3cret"),
        ("mongodb+srv://u:pw123@cluster.example/db", "pw123"),
    ],
)
def test_masks_quoted_values_and_dsns(raw, secret):
    masked = mask_sensitive_data(raw)
    assert secret not in masked
    assert "***" in masked


@pytest.mark.parametrize(
    "text",
    [
        "passwordless: true",
        "bypass=1",
        "monkey=banana",
        "see https://example.com/docs and https://example.com:8443/x",
        "cost=12.5 keyword=abc",
    ],
)
def test_new_rules_do_not_over_mask(text):
    assert mask_sensitive_data(text) == text


def test_masking_is_idempotent():
    raw = "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.abc"
    once = mask_sensitive_data(raw)
    assert mask_sensitive_data(once) == once


def test_header_style_keys_are_sensitive():
    assert MaskingEngine.is_sensitive_key("X-Auth-Token")
    assert MaskingEngine.is_sensitive_key("X-Api-Key")
    assert MaskingEngine.is_sensitive_key("Set-Cookie")
    # 不能因为包含 "key" 子串就误伤
    assert not MaskingEngine.is_sensitive_key("monkey")


def test_mask_dict_values_covers_custom_auth_headers():
    masked = mask_dict_values({"X-Auth-Token": "t-1", "X-Api-Key": "k-1", "monkey": "m"})
    assert masked == {"X-Auth-Token": "******", "X-Api-Key": "******", "monkey": "m"}


def test_exception_traceback_is_masked():
    stream = io.StringIO()
    test_logger = logging.getLogger("masking-exception-test")
    test_logger.handlers = []
    test_logger.propagate = False
    handler = logging.StreamHandler(stream)
    handler.setFormatter(SecurityFormatter("%(message)s"))
    test_logger.addHandler(handler)
    test_logger.addFilter(SensitiveDataFilter())

    try:
        raise ValueError("login failed for password=hunter2")
    except ValueError:
        test_logger.exception("boom")

    output = stream.getvalue()
    assert "Traceback" in output  # 堆栈本身仍保留，便于排查
    assert "hunter2" not in output


def test_logger_does_not_hijack_sigint():
    """导入 logger 不能接管 SIGINT：否则 Ctrl+C 不再抛 KeyboardInterrupt"""
    import logger.handlers  # noqa: F401  （确保 handlers 已导入）

    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler


def test_percent_style_sensitive_args_do_not_break_logging():
    """``logger.info("password=%s", pwd)`` 不能被过滤器改坏格式串（C6 回归）"""
    stream = io.StringIO()
    test_logger = logging.getLogger("test_filter_percent_style")
    test_logger.handlers.clear()
    test_logger.propagate = False
    handler = logging.StreamHandler(stream)
    handler.setFormatter(SecurityFormatter("%(message)s"))
    test_logger.addHandler(handler)
    test_logger.addFilter(SensitiveDataFilter())
    test_logger.setLevel(logging.INFO)

    test_logger.info("login password=%s", "hunter2")

    output = stream.getvalue()
    assert "hunter2" not in output
    assert "******" in output
    assert "Logging error" not in output


@pytest.mark.parametrize(
    ("raw", "secret"),
    [
        ("password: 12345678", "12345678"),
        ("curl -H 'X-Api-Key: k-12345' https://x", "k-12345"),
        ("POST /reset/abc123def456/confirm", "abc123def456"),
        ("'token': 'opaque-token'", "opaque-token"),
    ],
)
def test_masking_covers_colon_and_midline_shapes(raw, secret):
    masked = mask_sensitive_data(raw)
    assert secret not in masked
    assert "******" in masked or "***" in masked
