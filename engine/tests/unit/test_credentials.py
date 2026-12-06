"""凭据解析单元测试。

锁住 P0 修复：测试 fixture 必须从配置系统取账号，而不是
``os.getenv("USERNAME")``（Windows 上是登录用户名）。
"""

from __future__ import annotations

import pytest

from security import is_encrypted, resolve_secret


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("ENC[abc123]", True),
        ("  ENC[abc123]  ", True),
        ("plain-text", False),
        ("ENC[unclosed", False),
        ("", False),
        (None, False),
    ],
)
def test_is_encrypted(value, expected):
    assert is_encrypted(value) is expected


def test_resolve_secret_returns_plaintext():
    assert resolve_secret("admin") == "admin"
    assert resolve_secret("  admin  ") == "admin"


@pytest.mark.parametrize("value", [None, "", "   "])
def test_resolve_secret_treats_blank_as_missing(value):
    assert resolve_secret(value) is None


def test_resolve_secret_decrypts_enc_value(monkeypatch):
    """ENC[...] 必须解密后再交给调用方，不能把密文当密码用。"""
    import security.env_encryptor as env_encryptor

    called: list[str] = []

    def fake_decrypt(value: str) -> str:
        called.append(value)
        return "decrypted-password"

    monkeypatch.setattr(env_encryptor, "decrypt_value", fake_decrypt)

    assert resolve_secret("ENC[token]") == "decrypted-password"
    assert called == ["ENC[token]"]
