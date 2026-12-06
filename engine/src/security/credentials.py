"""统一凭据解析。

**不要**在测试/脚本里直接 ``os.getenv("USERNAME")``：Windows 上该变量是当前
登录用户（如 ``AIO``），配置层已把 ``USERNAME`` / ``PASSWORD`` 列入
``AppConfig.UNSAFE_BARE_NAMES`` 专门防这个坑。这里统一从配置系统取账号口令，
并按需解密 ``ENC[...]`` 密文，保证「配置怎么写就怎么用」。
"""

from __future__ import annotations

from config import settings

ENC_PREFIX = "ENC["
ENC_SUFFIX = "]"


def is_encrypted(value: str | None) -> bool:
    """判断一个值是否为 ``ENC[...]`` 密文（不触发解密）"""
    if not value:
        return False
    text = value.strip()
    return text.startswith(ENC_PREFIX) and text.endswith(ENC_SUFFIX)


def resolve_secret(value: str | None) -> str | None:
    """把配置值解析为明文：``ENC[...]`` 解密，其余原样返回。

    空串 / 纯空白视为「未配置」，返回 ``None``——与配置系统
    「空值不覆盖」的语义保持一致。
    """
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    if not is_encrypted(text):
        return text

    # 延迟导入：env_encryptor 依赖 secrets_manager，避免包初始化期循环
    from security.env_encryptor import decrypt_value

    return decrypt_value(text)


def default_credentials() -> tuple[str | None, str | None]:
    """返回默认账号的 ``(username, password)``，未配置的一端为 ``None``"""
    return resolve_secret(settings.get("username")), resolve_secret(settings.get("password"))
