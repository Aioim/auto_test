"""
密钥轮换回归测试

对应 A1：旧实现先生成新密钥、再"用旧密钥解密"，每个字段都 InvalidToken，
异常被吞掉后旧密文原样保留 —— 密钥已换、`ENC[...]` 永久不可解。
本文件锁定三件事：换钥后新钥能解、旧钥被拒、失败时磁盘保持原状。
"""

from pathlib import Path

import pytest
from cryptography.fernet import Fernet, InvalidToken

from security import generate_key_file
from security.key_rotator import KeyRotator


def _write_key(path: Path) -> bytes:
    key = Fernet.generate_key()
    path.write_bytes(key)
    return key


def _encrypt(fernet: Fernet, text: str) -> str:
    return f"ENC[{fernet.encrypt(text.encode('utf-8')).decode('utf-8')}]"


def _env_value(env_path: Path, key: str = "A") -> str:
    """取出 ``KEY=ENC[...]`` 里的 Fernet token"""
    for line in env_path.read_text(encoding="utf-8").splitlines():
        if line.startswith(f"{key}=ENC["):
            return line[len(f"{key}=ENC[") : -1]
    raise AssertionError(f"{key} 不是 ENC[...]：{env_path.read_text(encoding='utf-8')}")


def _rotator(key_path: Path) -> KeyRotator:
    rotator = KeyRotator()
    rotator.current_key_path = key_path
    return rotator


def test_rotation_reencrypts_with_new_key(tmp_path):
    key_path = tmp_path / ".secret_key"
    old_key = _write_key(key_path)
    env_path = tmp_path / ".env"
    env_path.write_text(f"# comment\nA={_encrypt(Fernet(old_key), 's3cret')}\nB=plain\n", encoding="utf-8")

    report = _rotator(key_path).rotate(backup_dir=str(tmp_path / "backups"), env_files=[str(env_path)])

    new_key = key_path.read_bytes().strip()
    assert new_key != old_key
    assert Fernet(new_key).decrypt(_env_value(env_path).encode()).decode() == "s3cret"

    with pytest.raises(InvalidToken):
        Fernet(old_key).decrypt(_env_value(env_path).encode())

    # 非密文行保持原样
    assert "B=plain" in env_path.read_text(encoding="utf-8")
    assert report["env_details"][0]["reencrypted_fields"] == 1
    assert report["env_files_success"] == 1


def test_dry_run_changes_nothing(tmp_path):
    key_path = tmp_path / ".secret_key"
    key = _write_key(key_path)
    env_path = tmp_path / ".env"
    env_path.write_text("A=" + _encrypt(Fernet(key), "x") + "\n", encoding="utf-8")

    before = (key_path.read_bytes(), env_path.read_bytes())
    report = _rotator(key_path).rotate(backup_dir=str(tmp_path / "backups"), env_files=[str(env_path)], dry_run=True)

    assert (key_path.read_bytes(), env_path.read_bytes()) == before
    assert report["dry_run"] is True
    assert not (tmp_path / "backups").exists()


def test_failure_leaves_key_and_env_untouched(tmp_path):
    """某个字段不是用当前密钥加密的 → 整体失败，不能留下"半换钥"状态"""
    key_path = tmp_path / ".secret_key"
    _write_key(key_path)
    env_path = tmp_path / ".env"
    env_path.write_text("A=" + _encrypt(Fernet(Fernet.generate_key()), "x") + "\n", encoding="utf-8")

    before = (key_path.read_bytes(), env_path.read_bytes())

    with pytest.raises(InvalidToken):
        _rotator(key_path).rotate(backup_dir=str(tmp_path / "backups"), env_files=[str(env_path)])

    assert (key_path.read_bytes(), env_path.read_bytes()) == before


def test_missing_env_file_keeps_key(tmp_path):
    key_path = tmp_path / ".secret_key"
    before = _write_key(key_path)

    with pytest.raises(FileNotFoundError):
        _rotator(key_path).rotate(backup_dir=str(tmp_path / "backups"), env_files=[str(tmp_path / "nope.env")])

    assert key_path.read_bytes() == before


def test_generate_key_file_refuses_overwrite(tmp_path):
    target = tmp_path / ".secret_key"
    generate_key_file(str(target))
    original = target.read_bytes()

    with pytest.raises(FileExistsError, match="已存在"):
        generate_key_file(str(target))

    assert target.read_bytes() == original


def test_generate_key_file_force_backs_up_old_key(tmp_path):
    target = tmp_path / ".secret_key"
    generate_key_file(str(target))
    original = target.read_bytes()

    generate_key_file(str(target), force=True)

    backups = list(tmp_path.glob(".secret_key.bak.*"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == original
    assert target.read_bytes() != original


# ============================================================================
# 密钥加固：路径可覆盖、备份保留策略、历史目录一致
# ============================================================================
def test_secret_key_path_can_be_overridden(monkeypatch, tmp_path):
    """按环境分钥：AUTOTEST_SECRET_KEY_PATH 覆盖默认路径"""
    from security.secrets_manager import SecurityConfig

    custom = tmp_path / "prod.key"
    monkeypatch.setenv("AUTOTEST_SECRET_KEY_PATH", str(custom))

    assert SecurityConfig.resolve_key_path() == custom

    monkeypatch.delenv("AUTOTEST_SECRET_KEY_PATH")
    assert SecurityConfig.resolve_key_path() == SecurityConfig.KEY_FILE


def test_key_backups_are_pruned_by_retention(monkeypatch, tmp_path):
    """备份是明文密钥，不能无限堆积"""
    key_path = tmp_path / ".secret_key"
    _write_key(key_path)
    env_path = tmp_path / ".env"
    env_path.write_text("B=plain\n", encoding="utf-8")
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    for index in range(3):
        old = backup_dir / f".secret_key.backup.20200101_00000{index}_deadbeef"
        old.write_bytes(b"k")
    monkeypatch.setenv("AUTOTEST_KEY_BACKUP_KEEP", "2")

    _rotator(key_path).rotate(backup_dir=str(backup_dir), env_files=[str(env_path)])

    remaining = sorted(p.name for p in backup_dir.glob(".secret_key.backup.*"))
    assert len(remaining) == 2, remaining


def test_rotation_history_defaults_to_the_real_backup_dir(tmp_path, monkeypatch):
    """默认目录必须与 _backup_current_key 的落盘目录一致（原来指向 ./key_backups）"""
    from security import key_rotator as rotator_module

    monkeypatch.setattr(rotator_module, "PROJECT_ROOT", tmp_path)
    backup_dir = tmp_path / "backups" / "key_backups"
    backup_dir.mkdir(parents=True)
    (backup_dir / ".secret_key.backup.20200101_000000_abc").write_bytes(b"k")

    history = KeyRotator().get_rotation_history()

    assert len(history) == 1
