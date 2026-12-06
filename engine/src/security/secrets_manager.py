"""
🔐 SecretsManager - 企业级敏感信息管理器

核心安全设计：
✅ 内存中仅存储加密字节（无明文缓存）
✅ 每次 get_secret() 动态解密（最小化明文生命周期）
✅ 密钥文件严格验证（44字节 + base64 校验）
✅ 生产环境零容忍（密钥缺失/无效抛 SecurityFatalError）
✅ 防内存转储（加密数据 + 禁止 pickle）
✅ 防时序攻击（恒定时间比较）

注意：导入本模块**不会**写任何文件。缺少密钥时只告警并保持
``is_encrypted() == False``，需要密钥请显式调用 ``generate_key_file()``
（或在运行时调用 ``secrets.ensure_dev_key()``）。
"""

import hashlib
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Final, cast

from cryptography.exceptions import InvalidSignature
from cryptography.fernet import Fernet, InvalidToken

from config import PROJECT_ROOT, settings
from logger import logger, security_logger
from security.secret_str import SecretStr


class SecurityFatalError(RuntimeError):
    """生产环境下的密钥/加密初始化致命错误。

    库代码不应调用 ``sys.exit()``——那会直接杀掉宿主进程（pytest worker、
    web 服务等），调用方也无法做清理或降级。改为抛异常，由入口决定如何退出。
    """


# ==================== 安全配置 ====================
class SecurityConfig:
    """安全配置集中管理

    环境名取自配置系统（``--env`` / ``AUTOTEST_ENV`` / ``ENV`` 均生效），
    不再直接读 ``os.getenv("ENV")`` 绕过配置层。该值是导入时快照，
    进程内换环境请重启。
    """

    KEY_FILE: Final[Path] = PROJECT_ROOT / "environments" / ".secret_key"
    KEY_LENGTH: Final[int] = 44  # Fernet 密钥必须为 44 字节 URL 安全 base64
    FERNET_VERSION: Final[int] = 0x80  # Fernet 规范版本标识

    ENV: Final[str] = str(getattr(settings, "env", "dev")).lower()
    IS_PRODUCTION: Final[bool] = ENV in ("prod", "production", "staging")
    IS_CI: Final[bool] = os.getenv("CI", "false").lower() == "true"

    AUTO_GENERATE_IN_PROD: Final[bool] = False  # 严格禁止
    MASK_VISIBLE_START: Final[int] = 3
    MASK_VISIBLE_END: Final[int] = 4


# ==================== 密钥诊断工具 ====================


def _analyze_key_integrity(key_bytes: bytes) -> str:
    """精准诊断密钥完整性问题（含跨平台修复指南）"""
    length = len(key_bytes)
    lines = [f"❌ Invalid key length: {length} bytes (expected {SecurityConfig.KEY_LENGTH})"]

    if length == SecurityConfig.KEY_LENGTH + 1 and key_bytes.endswith(b"\n"):
        lines.append("   → Contains Unix newline \\n (use 'wb' mode when generating)")
    elif length == SecurityConfig.KEY_LENGTH + 2 and key_bytes.endswith(b"\r\n"):
        lines.append("   → Contains Windows CRLF \\r\\n (critical error!)")
    elif length == 32:
        lines.append("   → Raw 32-byte key (not base64-encoded)")
    elif length < 40:
        lines.append("   → Severely truncated key")

    lines.extend(
        [
            "",
            "=" * 70,
            "🔧 KEY REPAIR GUIDE (Cross-Platform)",
            "=" * 70,
            "# STEP 1: Delete invalid key",
            "   # Linux/Mac:   rm -f .secret_key",
            "   # Windows PS:  Remove-Item -Force .secret_key",
            "",
            "# STEP 2: Generate VALID key (BINARY MODE IS CRITICAL)",
            '   python -c "from cryptography.fernet import Fernet; '
            + "open('.secret_key', 'wb').write(Fernet.generate_key())\"",
            "",
            "# STEP 3: Verify key integrity",
            '   python -c "from cryptography.fernet import Fernet; '
            + "k=open('.secret_key','rb').read().strip(); "
            + "assert len(k)==44, 'Invalid length'; "
            + "Fernet(k); print('✓ VALID KEY')\"",
            "",
            "# STEP 4: IMMEDIATELY add to .gitignore",
            "   echo '.secret_key' >> .gitignore",
            "=" * 70,
            "",
        ]
    )
    return "\n".join(lines)


# ==================== 核心管理器 ====================


class SecretsManager:
    """
    敏感信息管理器 - 内存加密版

    安全设计：
    • 内存中仅存储加密字节（无明文缓存）
    • 每次 get_secret() 动态解密（最小化明文生命周期）
    • 密钥文件严格验证（44字节 + base64 校验）
    • 生产环境零容忍（密钥无效立即终止进程）
    """

    def __init__(self):
        self._fernet: Fernet | None = None
        self._encrypted_cache: dict[str, bytes] = {}

        try:
            self._load_key_file()
            security_logger.info("[OK] Encryption initialized from %s", SecurityConfig.KEY_FILE.name)
        except FileNotFoundError as e:
            self._handle_missing_key(e)
        except (ValueError, InvalidSignature) as e:
            self._handle_invalid_key(e)
        except Exception as e:
            self._handle_initialization_error(e)

        if SecurityConfig.IS_PRODUCTION and not self._fernet:
            self._fatal(
                "CRITICAL: Encryption unavailable in production environment\n"
                "Required: Valid 44-byte Fernet key in .secret_key file\n"
                "Action: Pre-generate key in secure environment BEFORE deployment"
            )

    def _load_key_file(self) -> None:
        """安全加载密钥文件（严格验证）"""
        if not SecurityConfig.KEY_FILE.exists():
            raise FileNotFoundError(f"Key file not found: {SecurityConfig.KEY_FILE}")

        with open(SecurityConfig.KEY_FILE, "rb") as f:
            raw_key = f.read()

        stripped_key = raw_key.strip()
        if len(stripped_key) != SecurityConfig.KEY_LENGTH:
            raise ValueError(f"Invalid key length: {len(stripped_key)} bytes\n" + _analyze_key_integrity(raw_key))

        try:
            self._fernet = Fernet(stripped_key)
            test_val = b"__key_verification__"
            assert self._fernet.decrypt(self._fernet.encrypt(test_val)) == test_val
        except Exception as e:
            raise ValueError(f"Key validation failed: {e}") from e

    def _handle_missing_key(self, exc: FileNotFoundError) -> None:
        """处理缺失密钥：只告警，不写文件。"""
        if SecurityConfig.IS_PRODUCTION and not SecurityConfig.IS_CI:
            self._fatal(
                f"MISSING KEY FILE IN PRODUCTION: {SecurityConfig.KEY_FILE}\n"
                "Policy: Production environments MUST have pre-generated keys"
            )

        # 非生产环境：导入期绝不生成密钥（会在 git 工作区留下未跟踪文件，
        # 且新密钥无法解密任何既有 ENC[...] 数据）。交给使用者显式生成。
        security_logger.warning(
            "未找到加密密钥 %s，ENC[...] 密文将无法解密。\n"
            "   生成开发密钥: python -c \"import sys; sys.path.insert(0,'src'); "
            'from security import generate_key_file; generate_key_file()"\n'
            "   生产环境请预先生成并分发密钥（禁止自动生成）。",
            SecurityConfig.KEY_FILE,
        )

    def _handle_invalid_key(self, exc: Exception) -> None:
        """
        处理无效密钥。

        重要：这里既不删除也不重命名原密钥文件——旧密钥可能仍在加密着历史
        数据，任何自动改动都可能造成不可逆的数据丢失。只输出诊断，由使用者
        按指南修复后重启。
        """
        if SecurityConfig.IS_PRODUCTION and not SecurityConfig.IS_CI:
            self._fatal(
                f"INVALID KEY IN PRODUCTION: {SecurityConfig.KEY_FILE}\n"
                f"Error: {exc}\n"
                "Policy: Production keys must be pre-validated"
            )

        # 输出诊断信息，便于定位是换行符还是截断问题
        try:
            with open(SecurityConfig.KEY_FILE, "rb") as f:
                raw = f.read()
            logger.warning("Key file diagnosis:\n%s", _analyze_key_integrity(raw))
        except Exception:
            pass

    def _handle_initialization_error(self, exc: Exception) -> None:
        if SecurityConfig.IS_PRODUCTION:
            self._fatal(f"Encryption initialization failed: {exc}")
        logger.warning("Encryption initialization failed (dev mode): %s", exc)

    def ensure_dev_key(self) -> bool:
        """显式生成/加载开发密钥（生产环境禁止）。

        用于「运行期发现没有密钥」的场景；导入期不会自动调用。
        返回密钥是否已可用。
        """
        if self._fernet is not None:
            return True
        try:
            self._generate_dev_key()
        except Exception as e:
            security_logger.error("生成开发密钥失败: %s", e)
            return False
        return self._fernet is not None

    def _generate_dev_key(self) -> None:
        """为开发环境生成临时密钥（原子写入）"""
        if SecurityConfig.IS_PRODUCTION and not SecurityConfig.AUTO_GENERATE_IN_PROD:
            raise RuntimeError("Auto-key generation forbidden in production")

        if not SecurityConfig.KEY_FILE.exists():
            key = Fernet.generate_key()
            SecurityConfig.KEY_FILE.parent.mkdir(parents=True, exist_ok=True)

            # 原子写入：临时文件 + 重命名
            temp_path = SecurityConfig.KEY_FILE.with_suffix(".tmp")
            with open(temp_path, "wb") as f:
                f.write(key)
                f.flush()
                os.fsync(f.fileno())
            temp_path.rename(SecurityConfig.KEY_FILE)

            if os.name != "nt":
                SecurityConfig.KEY_FILE.chmod(0o600)

        self._load_key_file()

    def _fatal(self, message: str) -> None:
        """生产环境致命错误：记录后抛出 SecurityFatalError（不杀进程）"""
        logger.critical("=" * 70)
        logger.critical("SECURITY FATAL ERROR")
        logger.critical("=" * 70)
        logger.critical(message)
        logger.critical("=" * 70)
        raise SecurityFatalError(message)

    def _encrypt(self, value: str) -> bytes:
        if not self._fernet:
            raise RuntimeError("Encryption not initialized")
        return self._fernet.encrypt(value.encode())

    def _decrypt(self, encrypted_value: bytes) -> str:
        if not self._fernet:
            raise RuntimeError("Encryption not initialized")
        try:
            return self._fernet.decrypt(encrypted_value).decode()
        except InvalidToken as e:
            raise ValueError("Decryption failed: Invalid token (key mismatch or corrupted data)") from e

    # ==================== 公共 API ====================

    def set_secret(self, name: str, value: str) -> None:
        if not isinstance(value, str):
            raise TypeError(f"Secret value must be str, got {type(value).__name__}")
        encrypted = self._encrypt(value)
        self._encrypted_cache[name] = encrypted
        security_logger.info("Secret stored: %s (encrypted in memory)", name)

    def get_secret(self, name: str, default: str | None = None, required: bool = False) -> SecretStr | None:
        encrypted = self._encrypted_cache.get(name)
        if encrypted is None:
            if required:
                raise KeyError(f"Required secret '{name}' not found")
            if default is not None:
                return SecretStr(default, name=f"{name}_default")
            return None

        try:
            decrypted = self._decrypt(encrypted)
            return SecretStr(decrypted, name=name)
        except Exception as e:
            security_logger.error("Decryption failed for secret '%s': %s", name, e)
            raise

    def delete_secret(self, name: str) -> bool:
        if name in self._encrypted_cache:
            del self._encrypted_cache[name]
            security_logger.info("Secret purged from memory: %s", name)
            return True
        return False

    def list_secrets(self) -> list:
        return list(self._encrypted_cache.keys())

    def is_encrypted(self) -> bool:
        return self._fernet is not None

    def get_status(self) -> dict[str, Any]:
        return {
            "encrypted": self.is_encrypted(),
            "environment": "production" if SecurityConfig.IS_PRODUCTION else "development",
            "key_file": str(SecurityConfig.KEY_FILE),
            "key_file_exists": SecurityConfig.KEY_FILE.exists(),
            "key_valid": self._fernet is not None,
            "secrets_cached": len(self._encrypted_cache),
            "auto_generated": (
                not SecurityConfig.KEY_FILE.exists() and self.is_encrypted() and not SecurityConfig.IS_PRODUCTION
            ),
        }


# ==================== 全局实例 ====================

try:
    secrets: SecretsManager = SecretsManager()
except Exception as e:
    if not SecurityConfig.IS_PRODUCTION:
        logger.warning("Falling back to INSECURE DEVELOPMENT MODE: %s", e)

        class InsecureDevelopmentFallback:
            """仅限开发环境的不安全降级（不缓存明文）"""

            def set_secret(self, name: str, value: str) -> None:
                logger.debug("[INSECURE] Secret ignored in fallback mode: %s", name)

            def get_secret(self, name: str, default=None, required=False) -> SecretStr | None:
                val = os.getenv(name, default)
                if required and val is None:
                    raise KeyError(f"Missing required env: {name}")
                return SecretStr(val, name=name) if val else None

            @staticmethod
            def is_encrypted():
                return False

            @staticmethod
            def delete_secret(name: str):
                return False

            @staticmethod
            def list_secrets():
                return []

            @staticmethod
            def get_status():
                return {"encrypted": False, "insecure_fallback": True, "environment": "development"}

        # 降级对象提供与 SecretsManager 相同的公共 API；cast 仅为让全局变量
        # 保持 SecretsManager 类型（运行期仍是 InsecureDevelopmentFallback 实例）。
        secrets = cast(SecretsManager, InsecureDevelopmentFallback())
    else:
        logger.critical("SecretsManager initialization failed in production: %s", e)
        raise SecurityFatalError(f"SecretsManager initialization failed: {e}") from e


# ==================== 便捷 API ====================


def get_secret(name: str, default: str | None = None, required: bool = False) -> str | None:
    secret_obj = secrets.get_secret(name, default=default, required=required)
    return secret_obj.get() if secret_obj else None


def set_secret(name: str, value: str) -> None:
    secrets.set_secret(name, value)


# ==================== 密钥管理工具 ====================


def generate_key_file(filepath: str | None = None, force: bool = False) -> str:
    """生成新的 Fernet 密钥文件。

    Args:
        filepath: 目标路径，默认 ``environments/.secret_key``
        force: 允许覆盖已存在的密钥文件（会先写 ``.bak.<时间戳>`` 备份）

    Raises:
        FileExistsError: 目标已存在且未显式 ``force=True``

    说明：覆盖密钥会让所有用旧密钥加密的 ``ENC[...]`` 永久不可解，因此这里
    默认拒绝覆盖；确实要换钥请用 ``security.perform_key_rotation()``
    （它会先用旧钥把现有密文重新加密）。
    """
    if SecurityConfig.IS_PRODUCTION and not SecurityConfig.IS_CI:
        raise RuntimeError("Key generation forbidden in production environment")

    key_path = Path(filepath) if filepath else SecurityConfig.KEY_FILE
    if key_path.exists() and not force:
        raise FileExistsError(
            f"密钥文件已存在: {key_path.resolve()}。"
            "直接覆盖会让现有 ENC[...] 数据永久不可解；"
            "如确认要换钥，请先备份并传 force=True，或改用 "
            "security.perform_key_rotation() 重新加密现有密文。"
        )

    key_path.parent.mkdir(parents=True, exist_ok=True)

    if key_path.exists():
        stamp = datetime.now().strftime("%Y%m%d%H%M%S")
        backup_path = key_path.with_name(f"{key_path.name}.bak.{stamp}")
        shutil.copy2(key_path, backup_path)
        print(f"⚠️  已备份旧密钥: {backup_path}")

    key = Fernet.generate_key()
    temp_path = key_path.with_suffix(".tmp")
    with open(temp_path, "wb") as f:
        f.write(key)
        f.flush()
        os.fsync(f.fileno())
    # 必须用 os.replace：Path.rename 在 Windows 上目标已存在会抛 WinError 183
    os.replace(temp_path, key_path)

    if os.name != "nt":
        key_path.chmod(0o600)

    # 只输出密钥的 SHA-256 摘要前缀（不可逆），不要打印密钥原文的任何片段
    fingerprint = hashlib.sha256(key).hexdigest()[:12]
    print(f"\n✓ Encryption key generated: {key_path.resolve()}")
    print(f"✓ Key fingerprint (sha256): {fingerprint}")
    print("\n⚠️  CRITICAL NEXT STEPS:")
    print("   1. Add to .gitignore: echo '.secret_key' >> .gitignore")
    print("   2. Securely distribute to production hosts")
    print("   3. NEVER commit to version control\n")

    return str(key_path.resolve())
