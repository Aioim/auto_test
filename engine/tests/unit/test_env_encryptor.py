"""
env_encryptor 真实加解密测试（不 mock ``decrypt_value``，不联网）。

覆盖：正确密钥往返（ASCII/中文/emoji/长文本）、错误密钥必须失败且不得把密文
当明文返回、密钥文件缺失/不可读/内容非法、``ENC[...]`` 格式解析、轮换后新旧
密文行为。密钥文件全部落在 tmp_path，通过 monkeypatch ``SecurityConfig.KEY_FILE``
注入，不读写仓库里的 ``environments/.secret_key``。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from cryptography.fernet import Fernet, InvalidToken

from security.env_encryptor import (
    decrypt_env_key,
    decrypt_value,
    encrypt_env_file,
    encrypt_value,
    fetch_and_decrypt_env_var,
    interactive_encrypt,
    main,
    process_env_file,
)
from security.key_rotator import KeyRotator
from security.secrets_manager import SecurityConfig


@pytest.fixture(autouse=True)
def _isolate_dotenv(monkeypatch):
    """Test isolation: fetch_* would otherwise load the repo .env into os.environ"""
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: None)


@pytest.fixture
def key_file(tmp_path, monkeypatch) -> Path:
    """每个用例独立密钥；并确保不会被误判为生产环境"""
    path = tmp_path / ".secret_key"
    path.write_bytes(Fernet.generate_key())
    monkeypatch.setattr(SecurityConfig, "KEY_FILE", path)
    monkeypatch.setattr(SecurityConfig, "IS_PRODUCTION", False)
    monkeypatch.setattr(SecurityConfig, "IS_CI", False)
    return path


def _env_cipher(env_path: Path, name: str = "DB_PASSWORD") -> str:
    for line in env_path.read_text(encoding="utf-8").splitlines():
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1].strip()
    raise AssertionError(f"{name} 不在 {env_path.read_text(encoding='utf-8')}")


# ==================== 正确密钥往返 ====================
@pytest.mark.parametrize(
    "plaintext",
    [
        "simple-password",
        "中文口令-安全测试",
        "emoji-🔐-🚀-🧪",
        "很长的一段口令-" * 200,
    ],
    ids=["ascii", "chinese", "emoji", "long"],
)
def test_roundtrip_with_correct_key(key_file, plaintext):
    cipher = encrypt_value(plaintext)

    assert cipher.startswith("ENC[")
    assert cipher.endswith("]")
    assert plaintext not in cipher
    assert decrypt_value(cipher) == plaintext


def test_encrypt_uses_fresh_ciphertext_each_time(key_file):
    first = encrypt_value("same-secret")
    second = encrypt_value("same-secret")

    assert first != second
    assert decrypt_value(first) == decrypt_value(second) == "same-secret"


# ==================== 错误密钥 / 密钥不可用 ====================
def test_wrong_key_fails_instead_of_returning_ciphertext(key_file):
    cipher = encrypt_value("s3cret-value")
    key_file.write_bytes(Fernet.generate_key())

    # 旧实现/错误实现可能吞掉 InvalidToken 后把 ENC[...] 原样返回；
    # 这里必须抛错，绝不能作为"明文"交给调用方。
    with pytest.raises(InvalidToken):
        decrypt_value(cipher)


def test_fetch_with_wrong_key_raises_without_leaking_ciphertext(key_file, monkeypatch):
    cipher = encrypt_value("s3cret-value")
    key_file.write_bytes(Fernet.generate_key())
    monkeypatch.setenv("AUTOTEST_TEST_DB_PASSWORD", cipher)

    with pytest.raises(RuntimeError) as excinfo:
        fetch_and_decrypt_env_var("AUTOTEST_TEST_DB_PASSWORD")

    message = str(excinfo.value)
    assert "AUTOTEST_TEST_DB_PASSWORD" in message
    assert cipher not in message
    assert "s3cret-value" not in message


def test_missing_key_file_disables_encryption(tmp_path, monkeypatch):
    missing = tmp_path / "does-not-exist" / ".secret_key"
    monkeypatch.setattr(SecurityConfig, "KEY_FILE", missing)
    monkeypatch.setattr(SecurityConfig, "IS_PRODUCTION", False)

    with pytest.raises(RuntimeError, match="Fernet not initialized"):
        encrypt_value("anything")
    with pytest.raises(RuntimeError, match="Fernet not initialized"):
        decrypt_value("ENC[anything]")


def test_unreadable_key_path_disables_encryption(tmp_path, monkeypatch):
    unreadable = tmp_path / "key-as-directory"
    unreadable.mkdir()
    monkeypatch.setattr(SecurityConfig, "KEY_FILE", unreadable)
    monkeypatch.setattr(SecurityConfig, "IS_PRODUCTION", False)

    # 路径存在但无法当文件读取：初始化失败后应拒绝加解密，而不是退回明文
    with pytest.raises(RuntimeError, match="Fernet not initialized"):
        encrypt_value("anything")


def test_corrupt_key_content_disables_encryption(tmp_path, monkeypatch):
    corrupt = tmp_path / ".secret_key"
    corrupt.write_bytes(b"this-is-not-a-valid-fernet-key")
    monkeypatch.setattr(SecurityConfig, "KEY_FILE", corrupt)
    monkeypatch.setattr(SecurityConfig, "IS_PRODUCTION", False)

    with pytest.raises(RuntimeError, match="Fernet not initialized"):
        encrypt_value("anything")


# ==================== ENC[...] 格式解析 ====================
@pytest.mark.parametrize(
    "value",
    [
        "plain-password",
        "ENC[unclosed",
        "ENCunopened]",
        " enc[with-leading-space]",
        "",
    ],
    ids=["plain", "missing-close", "missing-open", "leading-space", "empty"],
)
def test_invalid_enc_format_is_rejected(key_file, value):
    with pytest.raises(ValueError, match="Invalid ENC format"):
        decrypt_value(value)


@pytest.mark.parametrize(
    "value",
    ["ENC[]", "ENC[not-base64!]", "ENC[A" + "A" * 2000 + "]"],
    ids=["empty-payload", "invalid-base64", "oversized-token"],
)
def test_malformed_enc_payload_raises_instead_of_returning_input(key_file, value):
    with pytest.raises((InvalidToken, ValueError)):
        decrypt_value(value)


# ==================== .env 读取/解密入口 ====================
def test_fetch_and_decrypt_env_var_returns_plaintext(key_file, monkeypatch):
    cipher = encrypt_value("env-secret")
    monkeypatch.setenv("AUTOTEST_TEST_ENV_SECRET", cipher)

    assert fetch_and_decrypt_env_var("AUTOTEST_TEST_ENV_SECRET") == "env-secret"


def test_fetch_missing_env_var_raises(key_file, monkeypatch):
    monkeypatch.delenv("AUTOTEST_TEST_ABSENT_SECRET", raising=False)

    with pytest.raises(ValueError, match="not found"):
        fetch_and_decrypt_env_var("AUTOTEST_TEST_ABSENT_SECRET")


def test_fetch_blank_env_var_raises(key_file, monkeypatch):
    monkeypatch.setenv("AUTOTEST_TEST_BLANK_SECRET", "   ")

    with pytest.raises(ValueError, match="is empty"):
        fetch_and_decrypt_env_var("AUTOTEST_TEST_BLANK_SECRET")


# ==================== 密钥轮换后的旧密文行为 ====================
def test_rotation_reencrypts_env_and_rejects_old_ciphertext(key_file, tmp_path):
    old_cipher = encrypt_value("rotate-me")
    env_path = tmp_path / ".env"
    env_path.write_text(f"DB_PASSWORD={old_cipher}\nAPP_NAME=demo\n", encoding="utf-8")
    old_key = key_file.read_bytes()

    rotator = KeyRotator()
    rotator.current_key_path = key_file
    report = rotator.rotate(backup_dir=str(tmp_path / "backups"), env_files=[str(env_path)])

    new_cipher = _env_cipher(env_path)
    assert new_cipher != old_cipher
    assert decrypt_value(new_cipher) == "rotate-me"
    # 旧密文在新钥下必须失败（这是轮换的预期契约，不是"仍能解"）
    with pytest.raises(InvalidToken):
        decrypt_value(old_cipher)
    assert "APP_NAME=demo" in env_path.read_text(encoding="utf-8")
    assert report["env_details"][0]["reencrypted_fields"] == 1

    backups = list((tmp_path / "backups").glob(".secret_key.backup.*"))
    assert len(backups) == 1
    assert backups[0].read_bytes().strip() == old_key.strip()


def test_failed_rotation_keeps_key_and_old_ciphertext_readable(key_file, tmp_path):
    old_cipher = encrypt_value("keep-me")
    old_key = key_file.read_bytes()
    foreign_cipher = f"ENC[{Fernet(Fernet.generate_key()).encrypt(b'x').decode('utf-8')}]"
    env_path = tmp_path / ".env"
    env_path.write_text(f"DB_PASSWORD={foreign_cipher}\n", encoding="utf-8")

    rotator = KeyRotator()
    rotator.current_key_path = key_file

    with pytest.raises(InvalidToken):
        rotator.rotate(backup_dir=str(tmp_path / "backups"), env_files=[str(env_path)])

    # 失败必须整体不落盘：旧钥仍在，旧密文仍可解
    assert key_file.read_bytes() == old_key
    assert decrypt_value(old_cipher) == "keep-me"


def test_rotation_without_env_files_refuses_to_orphan_ciphertext(key_file, tmp_path):
    """只换钥会让存量密文永久不可解，默认必须拒绝（需显式 opt-in）"""
    old_cipher = encrypt_value("orphan")
    old_key = key_file.read_bytes()

    rotator = KeyRotator()
    rotator.current_key_path = key_file
    with pytest.raises(ValueError, match="env_files"):
        rotator.rotate(backup_dir=str(tmp_path / "backups"), env_files=None)

    assert key_file.read_bytes() == old_key
    assert decrypt_value(old_cipher) == "orphan"


def test_rotation_with_explicit_orphan_optin_still_rotates(key_file, tmp_path):
    old_cipher = encrypt_value("orphan")
    old_key = key_file.read_bytes()

    rotator = KeyRotator()
    rotator.current_key_path = key_file
    report = rotator.rotate(
        backup_dir=str(tmp_path / "backups"),
        env_files=None,
        allow_orphan_ciphers=True,
    )

    assert key_file.read_bytes() != old_key
    assert report["env_files_processed"] == 0
    with pytest.raises(InvalidToken):
        decrypt_value(old_cipher)


# ==================== 文件级加密工具 ====================
def test_process_env_file_encrypts_only_sensitive_fields(key_file, tmp_path):
    source = tmp_path / "input.env"
    source.write_text("# comment\nDB_PASSWORD=plain-pw\nAPP_NAME=demo\n", encoding="utf-8")
    output = tmp_path / "output.env"

    process_env_file(str(source), str(output))

    text = output.read_text(encoding="utf-8")
    assert "# comment" in text
    assert "APP_NAME=demo" in text
    assert "DB_PASSWORD=plain-pw" not in text
    assert decrypt_value(_env_cipher(output)) == "plain-pw"


def test_process_env_file_refuses_plaintext_output_when_encryption_fails(tmp_path, monkeypatch):
    """密钥不可用时不能把未加密的 .env 当成功产物写出去"""
    source = tmp_path / "input.env"
    source.write_text("DB_PASSWORD=plain-pw\n", encoding="utf-8")
    output = tmp_path / "output.env"

    def boom(value):
        raise RuntimeError("key unavailable")

    monkeypatch.setattr("security.env_encryptor.encrypt_value", boom)

    with pytest.raises(SystemExit) as excinfo:
        process_env_file(str(source), str(output))

    assert excinfo.value.code == 1
    assert not output.exists()


def test_process_env_file_default_output_does_not_double_env_suffix(key_file, tmp_path):
    source = tmp_path / ".env"
    source.write_text("APP_NAME=demo\n", encoding="utf-8")

    process_env_file(str(source))

    assert (tmp_path / ".env.encrypted").exists()
    assert not (tmp_path / ".env.env.encrypted").exists()


# ==================== CLI 与兼容别名 ====================
def test_encrypt_env_file_alias_warns_and_delegates(key_file, tmp_path):
    source = tmp_path / "in.env"
    source.write_text("DB_PASSWORD=plain\n", encoding="utf-8")
    output = tmp_path / "out.env"

    with pytest.warns(DeprecationWarning, match="process_env_file"):
        encrypt_env_file(str(source), str(output))

    assert output.exists()
    assert "ENC[" in output.read_text(encoding="utf-8")


def test_decrypt_env_key_alias_warns(key_file, monkeypatch):
    monkeypatch.setenv("AUTOTEST_TEST_ALIAS_PASSWORD", encrypt_value("alias-pw"))

    with pytest.warns(DeprecationWarning, match="fetch_and_decrypt_env_var"):
        assert decrypt_env_key("AUTOTEST_TEST_ALIAS_PASSWORD") == "alias-pw"


def test_main_decrypt_prints_plaintext(key_file, monkeypatch, capsys):
    cipher = encrypt_value("cli-pw")
    monkeypatch.setattr(sys, "argv", ["env_encrypt", "--decrypt", cipher])

    main()

    assert "Decrypted value: cli-pw" in capsys.readouterr().out


def test_main_encrypt_file_writes_encrypted_output(key_file, tmp_path, monkeypatch):
    source = tmp_path / "cli.env"
    source.write_text("DB_PASSWORD=plain-pw\n", encoding="utf-8")
    output = tmp_path / "cli.out.env"
    monkeypatch.setattr(
        sys,
        "argv",
        ["env_encrypt", "--encrypt-file", str(source), "--output", str(output)],
    )

    main()

    assert "ENC[" in output.read_text(encoding="utf-8")


def test_interactive_encrypt_reads_key_and_value(key_file, monkeypatch, capsys):
    answers = iter(["DB_PASSWORD", "typed-secret"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    interactive_encrypt()

    out = capsys.readouterr().out
    assert "DB_PASSWORD=ENC[" in out


def test_rotation_handles_quoted_enc_value(key_file, tmp_path):
    """带引号的 ENC[...] 不能因为匹配不上而被静默跳过（C3 回归）"""
    old_cipher = encrypt_value("quoted-secret")
    env_path = tmp_path / ".env"
    env_path.write_text(f'DB_PASSWORD="{old_cipher}"\n', encoding="utf-8")

    rotator = KeyRotator()
    rotator.current_key_path = key_file
    report = rotator.rotate(backup_dir=str(tmp_path / "backups"), env_files=[str(env_path)])

    new_cipher = _env_cipher(env_path)
    assert new_cipher != old_cipher
    assert decrypt_value(new_cipher) == "quoted-secret"
    assert report["env_details"][0]["reencrypted_fields"] == 1


def test_rotation_aborts_on_unparsable_enc_line(key_file, tmp_path):
    """含 ENC[ 却无法解析的行必须整体中止，不能静默保留旧密文"""
    old_key = key_file.read_bytes()
    env_path = tmp_path / ".env"
    env_path.write_text("DB_PASSWORD=ENC[broken-value] # 行内注释\n", encoding="utf-8")

    rotator = KeyRotator()
    rotator.current_key_path = key_file

    with pytest.raises(RuntimeError, match="无法解析的 ENC"):
        rotator.rotate(backup_dir=str(tmp_path / "backups"), env_files=[str(env_path)])

    assert key_file.read_bytes() == old_key


def test_process_env_file_keeps_quoted_cipher_and_trailing_comment(key_file, tmp_path):
    """已加密字段不能二次加密，行内注释要保留（C4 回归）"""
    cipher = encrypt_value("already-secret")
    source = tmp_path / "input.env"
    source.write_text(f'DB_PASSWORD="{cipher}"\nAPI_KEY=plain-value # note\n', encoding="utf-8")
    output = tmp_path / "output.env"

    process_env_file(str(source), str(output))

    text = output.read_text(encoding="utf-8")
    # 原密文（带引号）保持不二次加密；API_KEY 正常加密，所以共 2 个 ENC[
    assert text.count("ENC[") == 2
    assert "ENC[ENC[" not in text
    assert "# note" in text
    assert decrypt_value(_env_cipher(output).strip('"')) == "already-secret"
