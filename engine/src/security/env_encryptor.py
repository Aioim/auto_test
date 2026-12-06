"""
🔐 .env 敏感字段加密工具

提供命令行和编程接口，用于加密/解密 .env 文件中的敏感字段。

使用示例：
    # 加密单个值（交互式）
    $ python -m security.env_encrypt DB_PASSWORD

    # 批量加密整个 .env 文件
    $ python -m security.env_encrypt --encrypt-file .env

    # 解密验证
    $ python -m security.env_encrypt --decrypt ENC[gAAAA...]
"""

import argparse
import os
import re
import sys
from pathlib import Path

from .secrets_manager import SecretsManager
from .secure_env_loader import SecureEnvLoader

# 与 key_rotator 一致：不受 1024 字节上限影响，长密文也必须识别为密文
_ENC_VALUE_RE = re.compile(r"^ENC\[[A-Za-z0-9_\-+=/]+\]$")


def _strip_matching_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def _split_inline_comment(text: str) -> tuple[str, str]:
    """把 ``VALUE # note`` 拆成 (VALUE, ' # note')，引号内的 # 不算注释。"""
    in_single = in_double = False
    for index, char in enumerate(text):
        if char == "'" and not in_double:
            in_single = not in_single
        elif char == '"' and not in_single:
            in_double = not in_double
        elif char == "#" and not in_single and not in_double and (index == 0 or text[index - 1] in " \t"):
            # 保留 " # note" 前面的空格，避免输出变成 "ENC[...]# note"
            return text[:index].rstrip(), " " + text[index:]
    return text.rstrip(), ""


def encrypt_value(value: str) -> str:
    """
    加密单个值并格式化为 ENC[...] 格式

    Args:
        value: 要加密的明文值

    Returns:
        str: ENC[base64_encoded_encrypted_value] 格式

    Example:
        #>>> encrypt_value("mysecretpassword")
        'ENC[gAAAAABkX9J3mZqV7XqV7XqV7XqV7XqV7XqV7XqV7XqV7XqV7XqV7XqV7XqV7XqV7]'
    """
    sm = SecretsManager()
    if not sm._fernet:
        raise RuntimeError("Fernet not initialized")

    encrypted_bytes = sm._fernet.encrypt(value.encode("utf-8"))
    return f"ENC[{encrypted_bytes.decode('utf-8')}]"


def decrypt_value(encrypted_str: str) -> str:
    """
    解密 ENC[...] 格式的值

    Args:
        encrypted_str: ENC[base64_encoded_encrypted_value] 格式

    Returns:
        str: 解密后的明文值

    Raises:
        ValueError: 如果 ENC[...] 格式无效
        cryptography.fernet.InvalidToken: 密钥不匹配或密文损坏（**不会**把密文
            当明文返回；调用方只 catch ValueError 时需要额外处理它）

    Example:
        #>>> decrypt_value("ENC[gAAAAABkX9J3mZqV7XqV7XqV7XqV7XqV7XqV7XqV7XqV7XqV7XqV7XqV7XqV7XqV7]")
        'mysecretpassword'
    """
    if not encrypted_str.startswith("ENC[") or not encrypted_str.endswith("]"):
        raise ValueError("Invalid ENC format: must be ENC[...]")

    encrypted_b64 = encrypted_str[4:-1]
    sm = SecretsManager()
    if not sm._fernet:
        raise RuntimeError("Fernet not initialized")

    encrypted_bytes = encrypted_b64.encode("utf-8")
    decrypted_bytes = sm._fernet.decrypt(encrypted_bytes)
    return decrypted_bytes.decode("utf-8")


def fetch_and_decrypt_env_var(env_var: str) -> str:
    """
    解密 .env 文件中的加密字段

    Args:
        env_var: 环境变量名（例如：DB_PASSWORD）

    Returns:
        str: 解密后的明文值

    Raises:
        ValueError: 如果环境变量不存在或格式无效
        RuntimeError: 如果解密失败

    Example:
        #>>> fetch_and_decrypt_env_var("DB_PASSWORD")
        'mysecretpassword'
    """
    from dotenv import load_dotenv

    # 加载 .env 文件
    load_dotenv()

    # 获取环境变量值
    encrypted_value = os.getenv(env_var)
    if encrypted_value is None:
        raise ValueError(f"Environment variable '{env_var}' not found")

    # 检查是否为空值
    if not encrypted_value.strip():
        raise ValueError(f"Environment variable '{env_var}' is empty")

    try:
        # 解密值
        return decrypt_value(encrypted_value)
    except ValueError as e:
        # 重新抛出带有更详细信息的异常
        raise ValueError(f"Failed to decrypt '{env_var}': {str(e)}") from e
    except Exception as e:
        raise RuntimeError(f"Error decrypting '{env_var}': {str(e)}") from e


def decrypt_env_key(env_var: str) -> str:
    """已弃用：使用 fetch_and_decrypt_env_var 替代"""
    import warnings

    warnings.warn(
        "'decrypt_env_key' is deprecated, use 'fetch_and_decrypt_env_var' instead.",
        DeprecationWarning,
        stacklevel=3,
    )
    return fetch_and_decrypt_env_var(env_var)


def process_env_file(input_path: str, output_path: str | None = None):
    """
    加密 .env 文件中的敏感字段

    自动识别包含敏感关键词的字段并加密

    Args:
        input_path: 输入 .env 文件路径
        output_path: 输出文件路径（默认为 ``{input}.encrypted``）

    任一敏感字段加密失败时**不会写出输出文件**并以非零码退出：把未加密的
    .env 当成功产物交付比直接失败危险得多。

    Example:
        #>>> process_env_file(".env.dev", ".env.dev.encrypted")
    """
    input_file = Path(input_path)
    output_file = Path(output_path) if output_path else input_file.with_name(f"{input_file.name}.encrypted")

    if not input_file.exists():
        print(f"❌ Input file not found: {input_file}", file=sys.stderr)
        sys.exit(1)

    # 识别敏感字段（基于命名约定）
    sensitive_keys = SecureEnvLoader.SECRET_KEY_PATTERNS
    encrypted_count = 0
    failed_keys: list[str] = []
    output_lines: list[str] = []

    with open(input_file, encoding="utf-8") as f_in:
        lines = f_in.readlines()

    for line in lines:
        # 跳过空行/注释
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            output_lines.append(line)
            continue

        # 解析 key=value
        if "=" not in line:
            output_lines.append(line)
            continue

        parts = line.split("=", 1)
        if len(parts) != 2:
            output_lines.append(line)
            continue

        key, value = parts
        key_stripped = key.strip().lower()
        value_part, comment = _split_inline_comment(value.strip())
        unquoted = _strip_matching_quotes(value_part)

        # 已是密文（含引号包裹的 ENC[...]）就原样保留，绝不二次加密；
        # 超长密文也不能因为 MAX_ENC_LENGTH 被误判成明文。
        already_encrypted = bool(_ENC_VALUE_RE.match(unquoted))

        should_encrypt = (
            any(k in key_stripped for k in sensitive_keys)
            and not already_encrypted
            and bool(unquoted)
            and not unquoted.startswith("#")
        )

        if should_encrypt:
            try:
                encrypted = encrypt_value(unquoted)
            except Exception as e:
                print(f"  ❌ Failed to encrypt {key.strip()}: {e}", file=sys.stderr)
                failed_keys.append(key.strip())
                continue
            output_lines.append(f"{key}={encrypted}{comment}\n")
            encrypted_count += 1
            print(f"  🔒 Encrypted: {key.strip()}")
        else:
            output_lines.append(line)

    if failed_keys:
        print(
            f"\n❌ {len(failed_keys)} 个敏感字段加密失败，未写出 {output_file}：{', '.join(failed_keys)}\n"
            "   请检查密钥文件/权限后重试；拒绝输出未加密的 .env。",
            file=sys.stderr,
        )
        sys.exit(1)

    output_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = output_file.with_name(f".{output_file.name}.{os.getpid()}.tmp")
    try:
        tmp_file.write_text("".join(output_lines), encoding="utf-8")
        if os.name != "nt":
            os.chmod(tmp_file, 0o600)
        os.replace(tmp_file, output_file)
    finally:
        if tmp_file.exists():
            tmp_file.unlink(missing_ok=True)
    print(f"\n✅ Encrypted {encrypted_count} fields")
    print(f"   Input:  {input_file.resolve()}")
    print(f"   Output: {output_file.resolve()}")
    print("\n⚠️  CRITICAL NEXT STEPS:")
    print(f"   1. Verify output: diff {input_file.name} {output_file.name}")
    print(f"   2. NEVER commit {input_file.name} to Git")
    print(f"   3. Add to .gitignore: echo '{input_file.name}' >> .gitignore")
    print(f"   4. Deploy {output_file.name} as .env to production")


def encrypt_env_file(input_path: str, output_path: str | None = None):
    """已弃用：使用 process_env_file 替代"""
    import warnings

    warnings.warn(
        "'encrypt_env_file' is deprecated, use 'process_env_file' instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return process_env_file(input_path, output_path)


def interactive_encrypt():
    """交互式加密单个值"""
    print("=" * 60)
    print("🔐 .env Sensitive Value Encryptor")
    print("=" * 60)
    print("\nEnter the environment variable name (e.g., DB_PASSWORD):")

    try:
        key = input("> ").strip()
    except KeyboardInterrupt:
        print("\n\n❌ Operation cancelled by user")
        sys.exit(1)

    if not key:
        print("❌ Empty key", file=sys.stderr)
        sys.exit(1)

    print(f"\nEnter the value for {key}:")
    try:
        value = input("> ").strip()
    except KeyboardInterrupt:
        print("\n\n❌ Operation cancelled by user")
        sys.exit(1)

    if not value:
        print("❌ Empty value", file=sys.stderr)
        sys.exit(1)

    try:
        encrypted = encrypt_value(value)
    except Exception as e:
        print(f"❌ Encryption failed: {e}", file=sys.stderr)
        sys.exit(1)

    print("\n" + "=" * 60)
    print("✅ ENCRYPTED VALUE")
    print("=" * 60)
    print(f"\n{key}={encrypted}\n")
    print("=" * 60)
    print("\n📋 Copy-paste this line into your .env file")
    print("\n⚠️  SECURITY REMINDERS:")
    print("   • NEVER commit .env with sensitive values to Git")
    print("   • Add .env to .gitignore: echo '.env' >> .gitignore")
    print("   • Rotate keys quarterly using security.rotate_keys()")


def main():
    """命令行入口"""
    parser = argparse.ArgumentParser(
        description="🔐 Secure .env encryption tool",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Interactive mode
  python -m security.env_encrypt

  # Encrypt single value
  python -m security.env_encrypt DB_PASSWORD

  # Encrypt entire .env file
  python -m security.env_encrypt --encrypt-file .env

  # Decrypt for verification
  python -m security.env_encrypt --decrypt "ENC[gAAAA...]"
        """,
    )
    parser.add_argument("key", nargs="?", help="Environment variable name (interactive mode)")
    parser.add_argument("--encrypt-file", metavar="PATH", help="Encrypt sensitive fields in .env file")
    parser.add_argument("--decrypt", metavar="ENC_VALUE", help="Decrypt an ENC[...] value for verification")
    parser.add_argument("--output", metavar="PATH", help="Output file for --encrypt-file")
    parser.add_argument("--version", action="version", version="%(prog)s 1.0")

    args = parser.parse_args()

    try:
        if args.decrypt:
            decrypted = decrypt_value(args.decrypt)
            print(f"Decrypted value: {decrypted}")
        elif args.encrypt_file:
            process_env_file(args.encrypt_file, args.output)
        elif args.key:
            print(f"Encrypting value for {args.key}...")
            try:
                value = input("Value: ").strip()
            except KeyboardInterrupt:
                print("\n\n❌ Operation cancelled by user")
                sys.exit(1)

            if not value:
                print("❌ Empty value", file=sys.stderr)
                sys.exit(1)

            encrypted = encrypt_value(value)
            print(f"{args.key}={encrypted}")
        else:
            interactive_encrypt()
    except KeyboardInterrupt:
        print("\n\n❌ Operation cancelled by user")
        sys.exit(1)
    except Exception as e:
        print(f"❌ Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
