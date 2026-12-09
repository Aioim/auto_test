"""
🔐 密钥轮换工具 - 企业级密钥管理

功能：
- 安全轮换 .secret_key
- 重新加密所有已加密的敏感数据
- 支持原子性操作（失败回滚）
- 生成轮换审计报告

使用示例：
    #>>> from security.key_rotation import KeyRotator
    #>>> rotator = KeyRotator()
    #>>> rotator.rotate(
    #...     backup_dir="/backup/keys",
    #...     env_files=[".env.production"]
    #... )
"""

import os
import re
import shutil
import stat
from contextlib import suppress
from datetime import datetime
from functools import wraps
from pathlib import Path
from typing import Any
from uuid import uuid4

from cryptography.fernet import Fernet
from filelock import FileLock

from config import PROJECT_ROOT
from logger import security_logger

from .secrets_manager import SecurityConfig, restrict_permissions

# 只在本模块内做“是否 ENC[...]”判定：不受 SecureEnvLoader 的 1024 字节上限
# 影响（长证书/长 token 也必须能轮换），避免静默跳过导致密文永久不可解。
_ENC_VALUE_RE = re.compile(r"^ENC\[(?P<token>[A-Za-z0-9_\-+=/]+)\]$")

# 旧密钥备份默认保留份数（超出按 mtime 删最旧）。备份是**明文密钥**，
# 无限堆积等于把历史主密钥永久留在磁盘上。
DEFAULT_KEY_BACKUP_KEEP = 10


def _backup_keep_count() -> int:
    raw = os.environ.get("AUTOTEST_KEY_BACKUP_KEEP", "").strip()
    if not raw:
        return DEFAULT_KEY_BACKUP_KEEP
    try:
        return max(0, int(raw))
    except ValueError:
        return DEFAULT_KEY_BACKUP_KEEP


def _prune_old_backups(directory: Path) -> None:
    """按保留策略删除最旧的密钥备份（保留 ``AUTOTEST_KEY_BACKUP_KEEP`` 份）"""
    keep = _backup_keep_count()
    if keep <= 0:
        return
    try:
        backups = sorted(
            directory.glob(".secret_key.backup.*"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
    except OSError as exc:
        security_logger.warning("扫描密钥备份失败: %s", exc)
        return
    for old in backups[keep:]:
        with suppress(OSError):
            old.unlink()
            security_logger.info("已按保留策略删除旧密钥备份: %s", old)


def _rotation_locked(func):
    """对轮换过程加跨进程独占锁，避免两个进程交错写 key/env。"""

    @wraps(func)
    def wrapper(self, *args, **kwargs):
        lock_path = str(self.current_key_path) + ".lock"
        with FileLock(lock_path, timeout=30):
            return func(self, *args, **kwargs)

    return wrapper


class KeyRotator:
    """
    密钥轮换器 - 安全管理加密密钥生命周期

    特性：
    - 原子性操作（失败自动回滚）
    - 完整审计日志
    - 支持 .env 文件重新加密
    - 备份旧密钥（可选）
    """

    def __init__(self):
        """初始化密钥轮换器"""
        self.current_key_path = SecurityConfig.resolve_key_path()

    @_rotation_locked
    def rotate(
        self,
        backup_dir: str | None = None,
        env_files: list[str] | None = None,
        dry_run: bool = False,
        allow_orphan_ciphers: bool = False,
    ) -> dict[str, Any]:
        """
        执行密钥轮换（全有或全无）

        流程：
        1. 读取并**先固化旧密钥**（关键：旧实现先生成新密钥，随后"用旧密钥
           解密"时读到的其实是新密钥，每个字段都 InvalidToken；异常被吞掉后
           旧密文原样保留 → 密钥已换、密文永久不可解）
        2. 备份当前密钥
        3. 在内存里把每个 ``ENC[...]`` 用旧钥解密、新钥加密，并立即用新钥解回比对
        4. 全部成功后才原子写入新密钥与各 .env
        5. 任一步失败：恢复旧密钥与所有原始文件

        Args:
            backup_dir: 备份目录路径（默认 ./key_backups）
            env_files: 需要重新加密的 .env 文件列表
            dry_run: 仅模拟操作，不实际修改
            allow_orphan_ciphers: 允许在**没有** env_files 时只换密钥。默认
                False：仅换钥会让现有 ``ENC[...]`` 永久不可解，属于不可逆数据
                风险，必须显式确认。

        Returns:
            Dict[str, Any]: 轮换报告

        Raises:
            FileNotFoundError: 当前密钥或待处理的 .env 不存在
            ValueError: 密钥文件格式非法，或未提供 env_files 且未显式接受风险
            RuntimeError: 重新加密失败（此时磁盘保持原状）

        Example:
            >>> rotator = KeyRotator()
            >>> report = rotator.rotate(
            ...     backup_dir="/secure/backups",
            ...     env_files=[".env.production"]
            ... )
        """
        security_logger.info("Starting key rotation (dry_run=%s)", dry_run)

        if not env_files and not dry_run and not allow_orphan_ciphers:
            # 只换密钥 = 所有既有 ENC[...] 永久不可解。默认拒绝，必须显式确认。
            raise ValueError(
                "必须提供 env_files：仅更换密钥会让现有 ENC[...] 密文永久不可解。"
                "若确认没有存量密文或接受该风险，请显式传 allow_orphan_ciphers=True。"
            )

        if not self.current_key_path.exists():
            raise FileNotFoundError(f"当前密钥不存在，无法轮换: {self.current_key_path}")

        # 1. 先固化旧密钥 —— 之后才允许生成/写新密钥
        old_key = self.current_key_path.read_bytes().strip()
        old_fernet = self._load_fernet(old_key, label="旧密钥")
        new_key = Fernet.generate_key()
        new_fernet = self._load_fernet(new_key, label="新密钥")

        # 2. 备份（dry_run 不写盘）
        backup_path = self._backup_current_key(backup_dir, dry_run)

        # 3. 内存重加密 + 逐字段自校验
        plans: list[tuple[Path, bytes, bytes]] = []
        env_results: list[dict[str, Any]] = []
        for env_file in env_files or []:
            env_path = Path(env_file)
            if not env_path.exists():
                raise FileNotFoundError(f"待重新加密的 .env 不存在: {env_path}")
            original = env_path.read_bytes()
            new_text, count = self._reencrypt_text(original.decode("utf-8"), old_fernet, new_fernet)
            plans.append((env_path, original, new_text.encode("utf-8")))
            env_results.append(
                {
                    "file": str(env_path),
                    "status": "success",
                    "reencrypted_fields": count,
                    "dry_run": dry_run,
                }
            )

        if not env_files and not dry_run:
            security_logger.warning("未提供 env_files：本次只更换密钥，现有 ENC[...] 密文将无法再解密")

        if dry_run:
            security_logger.info("Key rotation dry-run completed")
            return self._generate_rotation_report(backup_path, env_results, dry_run=True)

        # 4. 全部校验通过后才落盘
        try:
            self._atomic_write(self.current_key_path, new_key)
            for env_path, _original, new_bytes in plans:
                self._atomic_write(env_path, new_bytes)
        except Exception as e:
            security_logger.error("Key rotation failed, rolling back: %s", e)
            self._restore(old_key, plans)
            raise

        security_logger.info("Key rotation completed successfully")
        return self._generate_rotation_report(backup_path, env_results, dry_run=False)

    @staticmethod
    def _load_fernet(key: bytes, label: str = "密钥") -> Fernet:
        try:
            return Fernet(key)
        except Exception as e:  # noqa: BLE001 - 统一转成配置错误
            raise ValueError(f"{label}格式非法（需 44 字节 URL-safe base64）: {e}") from e

    @staticmethod
    def _reencrypt_text(text: str, old: Fernet, new: Fernet) -> tuple[str, int]:
        """把所有 ``ENC[...]`` 值从旧钥换成新钥，返回 (新文本, 字段数)

        每个字段在返回前都用新钥解回并比对明文，避免写出"解不开的新密文"。
        支持 ``KEY="ENC[...]"``（成对引号）；任何"看起来是密文却无法解析"的
        行都会整体中止，绝不静默保留旧密文。
        """
        result: list[str] = []
        count = 0
        for line in text.splitlines(keepends=True):
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in line:
                result.append(line)
                continue

            key, _, value = line.partition("=")
            raw_value = value.strip()
            unquoted = raw_value
            if len(unquoted) >= 2 and unquoted[0] == unquoted[-1] and unquoted[0] in "\"'":
                unquoted = unquoted[1:-1]

            match = _ENC_VALUE_RE.match(unquoted)
            if match is None:
                if "ENC[" in raw_value:
                    raise RuntimeError(f"无法解析的 ENC 值（可能带行内注释/非法字符），已中止轮换: {key.strip()}")
                result.append(line)
                continue

            plain = old.decrypt(match.group("token").encode("utf-8")).decode("utf-8")

            token = new.encrypt(plain.encode("utf-8")).decode("utf-8")
            new_cipher = f"ENC[{token}]"
            if new.decrypt(token.encode("utf-8")).decode("utf-8") != plain:
                raise RuntimeError(f"重新加密自校验失败: {key.strip()}")

            ending = "\r\n" if line.endswith("\r\n") else ("\n" if line.endswith("\n") else "")
            result.append(f"{key}={new_cipher}{ending}")
            count += 1
        return "".join(result), count

    @staticmethod
    def _atomic_write(path: Path, data: bytes, mode: int | None = None) -> None:
        """同目录临时文件 + fsync + os.replace，避免写一半的密钥/配置。

        POSIX 上保留原文件权限（默认 0600）：旧实现用默认 umask 新建临时文件，
        ``os.replace`` 后主密钥会从 0600 变成 0644。
        """
        if mode is None:
            try:
                mode = stat.S_IMODE(path.stat().st_mode)
            except OSError:
                mode = 0o600
        tmp_path = path.with_name(f"{path.name}.{os.getpid()}.{uuid4().hex[:8]}.tmp")
        try:
            with open(tmp_path, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            if os.name != "nt":
                os.chmod(tmp_path, mode)
            os.replace(tmp_path, path)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

    @staticmethod
    def discover_env_files() -> list[str]:
        """发现项目根下可能含 ``ENC[...]`` 的 .env 文件（排除模板/锁）。

        显式提供给调用方：``rotate(env_files=KeyRotator.discover_env_files())``。
        ``rotate(env_files=None)`` 仍表示"没有文件"，不会自动扫描真实 .env。
        """
        candidates: list[str] = []
        for path in sorted(PROJECT_ROOT.glob(".env*")):
            if not path.is_file() or path.name in {".env.example", ".env.sample"}:
                continue
            if path.name.endswith((".lock", ".tmp")):
                continue
            candidates.append(str(path))
        return candidates

    def _restore(self, old_key: bytes, plans: list[tuple[Path, bytes, bytes]]) -> None:
        """密钥轮换失败时恢复旧密钥与所有原始 .env 内容"""
        try:
            self._atomic_write(self.current_key_path, old_key)
            security_logger.warning("已恢复旧密钥: %s", self.current_key_path)
        except Exception as e:  # noqa: BLE001 - 回滚失败必须显式告警
            security_logger.critical("恢复旧密钥失败，请手工从备份恢复: %s", e)

        for env_path, original, _new in plans:
            try:
                self._atomic_write(env_path, original)
            except Exception as e:  # noqa: BLE001
                security_logger.critical("恢复 %s 失败，请手工从备份恢复: %s", env_path, e)

    def _backup_current_key(self, backup_dir: str | None, dry_run: bool) -> Path | None:
        """备份当前密钥"""
        if not self.current_key_path.exists():
            security_logger.warning("No current key to backup")
            return None

        # 生成备份文件名（时间戳 + 随机后缀：同秒并发轮换不会互相覆盖）
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_filename = f".secret_key.backup.{timestamp}_{uuid4().hex[:8]}"
        backup_dir_path = Path(backup_dir) if backup_dir else PROJECT_ROOT / "backups" / "key_backups"
        backup_path = backup_dir_path / backup_filename

        if not dry_run:
            # dry_run 不落盘：连备份目录都不创建
            backup_dir_path.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.current_key_path, backup_path)
            # 备份是明文密钥：权限必须与主密钥一致（Windows 上走 icacls）
            restrict_permissions(backup_path)
            _prune_old_backups(backup_dir_path)

            security_logger.info("Backed up current key to: %s", backup_path)

        return backup_path

    def _generate_rotation_report(
        self, backup_path: Path | None, env_results: list[dict[str, Any]], dry_run: bool
    ) -> dict[str, Any]:
        """生成轮换报告"""
        return {
            "timestamp": datetime.now().isoformat(),
            "dry_run": dry_run,
            "backup_path": str(backup_path) if backup_path else None,
            "env_files_processed": len(env_results),
            "env_files_success": sum(1 for r in env_results if r.get("status") == "success"),
            "env_files_failed": sum(1 for r in env_results if r.get("status") == "failed"),
            "env_details": env_results,
            "next_steps": [
                "1. Verify all services can start with new key",
                "2. Keep backup key for 30 days (rollback window)",
                "3. Update key rotation documentation",
                "4. Schedule next rotation (recommend: 90 days)",
            ]
            if not dry_run
            else ["Dry run completed successfully", "Run without --dry-run to perform actual rotation"],
        }

    def get_rotation_history(self, backup_dir: str | None = None) -> list[dict[str, Any]]:
        """
        获取密钥轮换历史

        Args:
            backup_dir: 备份目录路径；默认与 ``_backup_current_key`` 一致
                （``backups/key_backups``），不再是相对 CWD 的 ``./key_backups``。

        Returns:
            List[Dict[str, any]]: 轮换历史记录
        """
        backup_path = Path(backup_dir) if backup_dir else PROJECT_ROOT / "backups" / "key_backups"
        if not backup_path.exists():
            return []

        backups = sorted(backup_path.glob(".secret_key.backup.*"), key=lambda p: p.stat().st_mtime, reverse=True)

        history = []
        for backup in backups:
            stat = backup.stat()
            history.append(
                {
                    "timestamp": datetime.fromtimestamp(stat.st_mtime).isoformat(),
                    "path": str(backup),
                    "size": stat.st_size,
                }
            )

        return history


# ========== 便捷函数 ==========


def perform_key_rotation(
    backup_dir: str | None = None,
    env_files: list[str] | None = None,
    dry_run: bool = False,
    allow_orphan_ciphers: bool = False,
) -> dict[str, Any]:
    """
    便捷函数：执行密钥轮换

    Args:
        backup_dir: 备份目录路径
        env_files: 需要重新加密的 .env 文件列表
        dry_run: 仅模拟操作
        allow_orphan_ciphers: 未提供 env_files 时仍允许只换钥（默认拒绝）

    Returns:
        Dict[str, any]: 轮换报告

    Example:
        >>> report = perform_key_rotation(
        ...     backup_dir="/secure/backups",
        ...     env_files=[".env.production"],
        ...     dry_run=False
        ... )
    """
    rotator = KeyRotator()
    return rotator.rotate(
        backup_dir=backup_dir,
        env_files=env_files,
        dry_run=dry_run,
        allow_orphan_ciphers=allow_orphan_ciphers,
    )


# 保留旧名称别名（向后兼容）
def rotate_keys(
    backup_dir: str | None = None,
    env_files: list[str] | None = None,
    dry_run: bool = False,
    allow_orphan_ciphers: bool = False,
) -> dict[str, Any]:
    """已弃用：使用 perform_key_rotation 替代"""
    import warnings

    warnings.warn(
        "'rotate_keys' is deprecated, use 'perform_key_rotation' instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    return perform_key_rotation(
        backup_dir=backup_dir,
        env_files=env_files,
        dry_run=dry_run,
        allow_orphan_ciphers=allow_orphan_ciphers,
    )
