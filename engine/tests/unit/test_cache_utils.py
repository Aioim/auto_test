"""
Unit tests for get_role_credentials() in src/core/cache_utils.py

Tests cover:
- Plaintext env vars returned as-is
- ENC[...] encrypted values trigger decryption via decrypt_env_key()
- Fallback to single-account variables
- Missing env vars raise ValueError
- Edge cases
"""

import json
import os
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest


@pytest.fixture(autouse=True, scope="module")
def _ensure_module_loaded():
    """Pre-load core.cache_utils so @patch('core.cache_utils.xxx') resolves."""
    import core.cache_utils  # noqa: F401

    yield


@pytest.fixture(autouse=True)
def _clear_env_vars(monkeypatch):
    """临时移除测试前缀环境变量；monkeypatch 在用例结束后自动恢复原值。"""
    for key in list(os.environ):
        if key.startswith(("BETA_", "PROD_", "TEST_")):
            monkeypatch.delenv(key, raising=False)
    yield


class TestGetRoleCredentials:
    @patch("core.cache_utils.decrypt_env_key")
    @patch("core.cache_utils.SecureEnvLoader")
    def test_plaintext_password_returned_as_is(self, mock_loader, mock_decrypt, monkeypatch):
        from core.cache_utils import get_role_credentials

        mock_loader.is_encrypted_value.return_value = False
        monkeypatch.setenv("BETA_EMPLOYEE_USER", "alice")
        monkeypatch.setenv("BETA_EMPLOYEE_PASS", "plain-password")

        result = get_role_credentials("employee", env="beta")

        assert result == {"username": "alice", "password": "plain-password"}
        mock_decrypt.assert_not_called()

    @patch("core.cache_utils.decrypt_env_key")
    @patch("core.cache_utils.SecureEnvLoader")
    def test_encrypted_password_triggers_decryption(self, mock_loader, mock_decrypt, monkeypatch):
        from core.cache_utils import get_role_credentials

        mock_loader.is_encrypted_value.return_value = True
        mock_decrypt.return_value = "decrypted-secret"
        monkeypatch.setenv("BETA_ADMIN_USER", "admin1")
        monkeypatch.setenv("BETA_ADMIN_PASS", "ENC[gAAAAAB...]")

        result = get_role_credentials("admin", env="beta")

        assert result == {"username": "admin1", "password": "decrypted-secret"}
        mock_decrypt.assert_called_once_with("BETA_ADMIN_PASS")

    @patch("core.cache_utils.decrypt_env_key")
    @patch("core.cache_utils.SecureEnvLoader")
    def test_encrypted_password_with_plaintext_username(self, mock_loader, mock_decrypt, monkeypatch):
        from core.cache_utils import get_role_credentials

        mock_loader.is_encrypted_value.return_value = True
        mock_decrypt.return_value = "decrypted-secret"
        monkeypatch.setenv("BETA_MANAGER_USER", "bob")
        monkeypatch.setenv("BETA_MANAGER_PASS", "ENC[xyz...]")

        result = get_role_credentials("manager", env="beta")
        assert result["username"] == "bob"
        assert result["password"] == "decrypted-secret"

    @patch("core.cache_utils.decrypt_env_key")
    @patch("core.cache_utils.SecureEnvLoader")
    def test_fallback_to_single_account_plain(self, mock_loader, mock_decrypt, monkeypatch):
        from core.cache_utils import get_role_credentials

        mock_loader.is_encrypted_value.return_value = False
        monkeypatch.setenv("BETA_USERNAME", "fallback_user")
        monkeypatch.setenv("BETA_PASSWORD", "fallback_pass")

        result = get_role_credentials("nonexistent_role", env="beta")

        assert result == {"username": "fallback_user", "password": "fallback_pass"}
        mock_decrypt.assert_not_called()

    @patch("core.cache_utils.decrypt_env_key")
    @patch("core.cache_utils.SecureEnvLoader")
    def test_fallback_to_single_account_encrypted(self, mock_loader, mock_decrypt, monkeypatch):
        from core.cache_utils import get_role_credentials

        mock_loader.is_encrypted_value.return_value = True
        mock_decrypt.return_value = "decrypted-fallback"
        monkeypatch.setenv("BETA_USERNAME", "fallback_user")
        monkeypatch.setenv("BETA_PASSWORD", "ENC[fallback_enc...]")

        result = get_role_credentials("unknown_role", env="beta")

        assert result == {"username": "fallback_user", "password": "decrypted-fallback"}
        mock_decrypt.assert_called_once_with("BETA_PASSWORD")

    @patch("core.cache_utils.decrypt_env_key")
    @patch("core.cache_utils.SecureEnvLoader")
    def test_missing_role_vars_raise_value_error(self, mock_loader, mock_decrypt, monkeypatch):
        from core.cache_utils import get_role_credentials

        with pytest.raises(ValueError, match="未找到角色 'ghost' 的环境变量配置"):
            get_role_credentials("ghost", env="beta")

    @patch("core.cache_utils.decrypt_env_key")
    @patch("core.cache_utils.SecureEnvLoader")
    def test_partial_role_vars_raise_value_error(self, mock_loader, mock_decrypt, monkeypatch):
        from core.cache_utils import get_role_credentials

        mock_loader.is_encrypted_value.return_value = False
        monkeypatch.setenv("BETA_PARTIAL_USER", "someuser")

        with pytest.raises(ValueError, match="未找到角色 'partial' 的环境变量配置"):
            get_role_credentials("partial", env="beta")

    @patch("core.cache_utils.decrypt_env_key")
    @patch("core.cache_utils.SecureEnvLoader")
    @patch("core.cache_utils.settings")
    def test_default_env_from_settings(self, mock_settings, mock_loader, mock_decrypt, monkeypatch):
        from core.cache_utils import get_role_credentials

        mock_settings.env = "prod"
        mock_loader.is_encrypted_value.return_value = False
        monkeypatch.setenv("PROD_DEFAULT_USER", "default_user")
        monkeypatch.setenv("PROD_DEFAULT_PASS", "default_pass")

        result = get_role_credentials("default")
        assert result == {"username": "default_user", "password": "default_pass"}

    @patch("core.cache_utils.decrypt_env_key")
    @patch("core.cache_utils.SecureEnvLoader")
    def test_is_encrypted_not_called_for_missing_vars(self, mock_loader, mock_decrypt, monkeypatch):
        from core.cache_utils import get_role_credentials

        with pytest.raises(ValueError):
            get_role_credentials("ghost", env="beta")

        mock_loader.is_encrypted_value.assert_not_called()


# ============================================================================
# storage_state 有效性：session cookie（expires = -1）不能被判成过期
# ============================================================================
class TestStorageStateValidity:
    """缓存判定必须同时覆盖 domain/path/账号/TTL；旧实现只看了 cookie 名 + 绝对过期"""

    @pytest.fixture(autouse=True)
    def _validity_settings(self, monkeypatch):
        fake = SimpleNamespace(
            env="beta",
            base_url="https://dev.example.com",
            login_url="https://dev.example.com/login",
            auth_cookie_names=["sessionid", "token", "auth_token", "jwt"],
            browser_state_cache_enabled=True,
            browser=SimpleNamespace(
                cache_dir=".browser_cache",
                cache_max_age=24 * 3600,
                session_cookie_max_age=12 * 3600,
            ),
        )
        monkeypatch.setattr("core.cache_utils.settings", fake)
        return fake

    @staticmethod
    def _write_state(
        path,
        cookies,
        *,
        username=None,
        created_at=None,
        domain="dev.example.com",
        path_scope="/",
    ):
        prepared = [{"domain": domain, "path": path_scope, **cookie} for cookie in cookies]
        path.write_text(json.dumps({"cookies": prepared, "origins": []}), encoding="utf-8")
        if username is not None:
            meta = {
                "version": 1,
                "username": username,
                "env": "beta",
                "created_at": time.time() if created_at is None else created_at,
                "domain": domain,
                "path": path_scope,
            }
            path.with_suffix(".meta.json").write_text(json.dumps(meta), encoding="utf-8")
        return path

    def test_session_cookie_with_expires_minus_one_is_valid(self, tmp_path):
        from core.cache_utils import is_storage_state_valid

        state = self._write_state(
            tmp_path / "session_beta.json",
            [{"name": "sessionid", "value": "abc", "expires": -1}],
        )
        # Playwright 用 -1 表示 session cookie：当前会话内可用，不是过期
        assert is_storage_state_valid(state) is True

    def test_session_cookie_without_expires_field_is_valid(self, tmp_path):
        from core.cache_utils import is_storage_state_valid

        state = self._write_state(
            tmp_path / "no_expires_beta.json",
            [{"name": "token", "value": "abc"}],
        )
        assert is_storage_state_valid(state) is True

    def test_future_expiry_is_valid(self, tmp_path):
        from core.cache_utils import is_storage_state_valid

        state = self._write_state(
            tmp_path / "future_beta.json",
            [{"name": "token", "value": "abc", "expires": time.time() + 3600}],
        )
        assert is_storage_state_valid(state) is True

    def test_past_expiry_is_invalid(self, tmp_path):
        from core.cache_utils import is_storage_state_valid

        state = self._write_state(
            tmp_path / "past_beta.json",
            [{"name": "token", "value": "abc", "expires": time.time() - 3600}],
        )
        assert is_storage_state_valid(state) is False

    def test_non_auth_cookie_does_not_count(self, tmp_path):
        from core.cache_utils import is_storage_state_valid

        state = self._write_state(
            tmp_path / "other_beta.json",
            [{"name": "theme", "value": "dark", "expires": time.time() + 3600}],
        )
        assert is_storage_state_valid(state) is False

    def test_missing_file_and_broken_json_are_invalid(self, tmp_path):
        from core.cache_utils import is_storage_state_valid

        assert is_storage_state_valid(tmp_path / "nope.json") is False

        broken = tmp_path / "broken.json"
        broken.write_text("{not json", encoding="utf-8")
        assert is_storage_state_valid(broken) is False

    def test_read_acquires_file_lock(self, tmp_path):
        """读缓存也必须持锁：mock 掉 FileLock 并断言进入了 with 块"""
        from core.cache_utils import is_storage_state_valid

        state = self._write_state(
            tmp_path / "alice_beta.json",
            [{"name": "sessionid", "value": "abc", "expires": -1}],
            username="alice",
        )
        with patch("core.cache_utils.FileLock") as lock_cls:
            assert is_storage_state_valid(state, username="alice") is True

        lock_cls.assert_called_once()
        lock_cls.return_value.__enter__.assert_called_once()
        lock_cls.return_value.__exit__.assert_called_once()

    def test_cookie_domain_mismatch_is_invalid(self, tmp_path):
        from core.cache_utils import is_storage_state_valid

        state = self._write_state(
            tmp_path / "domain_beta.json",
            [{"name": "sessionid", "value": "abc", "expires": -1, "domain": "evil.example.com"}],
        )
        assert is_storage_state_valid(state) is False

    def test_missing_cookie_domain_is_invalid(self, tmp_path):
        from core.cache_utils import is_storage_state_valid

        state = self._write_state(
            tmp_path / "no_domain_beta.json",
            [{"name": "sessionid", "value": "abc", "expires": -1, "domain": ""}],
        )
        assert is_storage_state_valid(state) is False

    def test_cookie_path_mismatch_is_invalid(self, tmp_path):
        from core.cache_utils import is_storage_state_valid

        state = self._write_state(
            tmp_path / "path_beta.json",
            [{"name": "sessionid", "value": "abc", "expires": -1, "path": "/admin"}],
        )
        assert is_storage_state_valid(state) is False

    def test_username_mismatch_is_invalid(self, tmp_path):
        from core.cache_utils import is_storage_state_valid

        state = self._write_state(
            tmp_path / "alice_beta.json",
            [{"name": "sessionid", "value": "abc", "expires": -1}],
            username="alice",
        )
        assert is_storage_state_valid(state, username="alice") is True
        assert is_storage_state_valid(state, username="bob") is False

    def test_metadata_username_must_match_filename(self, tmp_path):
        from core.cache_utils import is_storage_state_valid

        state = self._write_state(
            tmp_path / "bob_beta.json",
            [{"name": "sessionid", "value": "abc", "expires": -1}],
            username="alice",
        )
        assert is_storage_state_valid(state) is False

    def test_session_cookie_older_than_cap_is_invalid(self, tmp_path):
        from core.cache_utils import is_storage_state_valid

        state = self._write_state(
            tmp_path / "old_session_beta.json",
            [{"name": "sessionid", "value": "abc", "expires": -1}],
            username="alice",
            created_at=time.time() - 13 * 3600,
        )
        assert is_storage_state_valid(state) is False

    def test_cache_file_older_than_browser_ttl_is_invalid(self, tmp_path):
        from core.cache_utils import is_storage_state_valid

        state = self._write_state(
            tmp_path / "old_persistent_beta.json",
            [{"name": "token", "value": "abc", "expires": time.time() + 3600}],
            username="alice",
            created_at=time.time() - 25 * 3600,
        )
        assert is_storage_state_valid(state) is False


# ============================================================================
# 配置热重载：模块级常量名不能再是导入时的快照
# ============================================================================
class TestLazyConfigSnapshot:
    def test_cache_file_lock_has_finite_timeout(self, tmp_path):
        """缓存锁不能无限等待：持锁进程卡死时所有 worker 会一起挂死。"""
        from core import cache_utils

        lock = cache_utils.FileLock(tmp_path / "probe.lock")

        assert lock.timeout == 30

    def test_module_constants_follow_settings_reload(self, monkeypatch):
        from core import cache_utils

        class _Log:
            cache_dir = ".browser_cache"

        class _FakeSettings:
            env = "beta"
            browser_state_cache_enabled = True
            login_enabled = True
            auth_cookie_names = ["sessionid"]
            login_success_selector = None
            login_timeout = 10000
            base_url = ""
            browser = _Log()
            token_cache_dir = ".token_cache"
            token_max_age = 60

        monkeypatch.setattr("core.cache_utils.settings", _FakeSettings())

        assert frozenset({"sessionid"}) == cache_utils.AUTH_COOKIE_NAMES
        assert cache_utils.LOGIN_TIMEOUT == 10000

        # 模拟热重载后的新配置对象
        _FakeSettings.auth_cookie_names = ["jwt"]
        _FakeSettings.login_timeout = 5000

        assert frozenset({"jwt"}) == cache_utils.AUTH_COOKIE_NAMES
        assert cache_utils.LOGIN_TIMEOUT == 5000

    def test_login_cache_dir_follows_settings(self, monkeypatch, tmp_path):
        from core import login_cache

        class _FakeSettings:
            token_cache_dir = str(tmp_path / "tokens")
            token_max_age = 120

        monkeypatch.setattr("core.login_cache.settings", _FakeSettings())

        assert tmp_path / "tokens" == login_cache.TOKEN_CACHE_DIR
        assert login_cache.TOKEN_MAX_AGE == 120

        cache = login_cache.TokenCache()
        cache.set("alice", "token-1")
        # 文件名带账号摘要（{prefix}_{digest}.json），不再等于可读 key 本身
        assert list((tmp_path / "tokens").glob("alice_*.json"))
        assert cache.get("alice") == "token-1"

        # 模块常量每次访问都重新解析，不是导入/首次访问时的快照
        _FakeSettings.token_max_age = 240
        assert login_cache.TOKEN_MAX_AGE == 240

    def test_login_cache_compat_wrappers_follow_settings(self, monkeypatch, tmp_path):
        from core import login_cache

        class _FakeSettings:
            token_cache_dir = str(tmp_path / "tokens")
            token_max_age = 300

        monkeypatch.setattr("core.login_cache.settings", _FakeSettings())

        login_cache.save_token("token-1", "alice")
        assert list((tmp_path / "tokens").glob("alice_*.json"))
        assert login_cache.get_token("alice") == "token-1"
        assert login_cache.cache_dir() == tmp_path / "tokens"
        assert login_cache.default_max_age() == 300

        login_cache.clear_token("alice")
        assert login_cache.get_token("alice") is None

    def test_login_cache_import_surface(self):
        """tests/api、tests/e2e 仍在用的旧导入路径必须继续可用"""
        from core.login_cache import TOKEN_CACHE_DIR, TokenCache, get_token, save_token  # noqa: F401

        assert callable(get_token)
        assert callable(save_token)
        assert isinstance(TOKEN_CACHE_DIR, Path)
        assert isinstance(TokenCache(), TokenCache)


# ============================================================================
# Token 缓存：并发持锁、fsync、Windows PermissionError 重试
# ============================================================================
class TestTokenCachePersistenceAndLocking:
    @pytest.fixture(autouse=True)
    def _token_settings(self, monkeypatch, tmp_path):
        fake = SimpleNamespace(token_cache_dir=str(tmp_path / "tokens"), token_max_age=3600)
        monkeypatch.setattr("core.cache_utils.settings", fake)
        return fake

    def test_roundtrip_and_expiry(self, _token_settings):
        from core.cache_utils import get_token, save_token

        save_token("token-1", "alice")
        assert get_token("alice") == "token-1"
        assert get_token("alice", max_age=0) == "token-1"  # 0 回退默认 TTL

        # 手工把 timestamp 改老，模拟过期
        cache_file = next(Path(_token_settings.token_cache_dir).glob("alice_*.json"))
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        data["timestamp"] = time.time() - 7200
        cache_file.write_text(json.dumps(data), encoding="utf-8")
        assert get_token("alice", max_age=60) is None

    def test_get_token_acquires_file_lock(self):
        from core.cache_utils import get_token, save_token

        save_token("token-1", "alice")  # 先正常写入，避免被 mock 的锁影响

        with patch("core.cache_utils.FileLock") as lock_cls:
            assert get_token("alice") == "token-1"

        lock_cls.assert_called_once()
        lock_cls.return_value.__enter__.assert_called_once()

    def test_save_token_calls_fsync(self):
        from core.cache_utils import save_token

        with patch("core.cache_utils.os.fsync") as fsync:
            save_token("token-1", "alice")

        fsync.assert_called()

    def test_replace_permission_error_is_retried(self):
        from core.cache_utils import save_token

        side_effect = [PermissionError("locked"), PermissionError("locked"), None]
        with (
            patch("core.cache_utils.os.replace", side_effect=side_effect) as replace,
            patch("core.cache_utils.time.sleep") as sleep,
        ):
            save_token("token-1", "alice")

        assert replace.call_count == 3
        assert sleep.call_count == 2

    def test_replace_permission_error_exhausted_raises(self):
        from core.cache_utils import CacheWriteError, save_token

        with (
            patch("core.cache_utils.os.replace", side_effect=PermissionError("locked")) as replace,
            patch("core.cache_utils.time.sleep"),
            pytest.raises(CacheWriteError, match="已重试 3 次"),
        ):
            save_token("token-1", "alice")

        assert replace.call_count == 3


# ============================================================================
# 保存登录状态：写入 sidecar 元数据，读回时可校验账号归属
# ============================================================================
class TestSaveStorageStateMetadata:
    @pytest.fixture(autouse=True)
    def _browser_settings(self, monkeypatch, tmp_path):
        fake = SimpleNamespace(
            env="beta",
            base_url="https://dev.example.com",
            login_url="https://dev.example.com/login",
            auth_cookie_names=["sessionid", "token", "auth_token", "jwt"],
            browser_state_cache_enabled=True,
            browser=SimpleNamespace(
                cache_dir=str(tmp_path / "browser"),
                cache_max_age=24 * 3600,
                session_cookie_max_age=12 * 3600,
            ),
        )
        monkeypatch.setattr("core.cache_utils.settings", fake)
        return fake

    @staticmethod
    def _fake_page(cookies):
        class _Context:
            def storage_state(self, path):
                Path(path).write_text(
                    json.dumps({"cookies": cookies, "origins": []}),
                    encoding="utf-8",
                )

        return SimpleNamespace(context=_Context())

    def test_save_writes_metadata_and_enforces_account(self, _browser_settings):
        from core.cache_utils import is_storage_state_valid, save_storage_state

        page = self._fake_page(
            [{"name": "sessionid", "value": "abc", "domain": "dev.example.com", "path": "/", "expires": -1}]
        )
        with patch("core.cache_utils.os.fsync") as fsync:
            save_storage_state(page, "alice", "beta")
        fsync.assert_called()

        state = next(Path(_browser_settings.browser.cache_dir).glob("alice_*_beta.json"))
        meta_path = state.with_suffix(".meta.json")
        assert state.exists()
        assert meta_path.exists()
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        assert meta["username"] == "alice"
        assert meta["env"] == "beta"

        assert is_storage_state_valid(state) is True
        assert is_storage_state_valid(state, username="alice") is True
        assert is_storage_state_valid(state, username="bob") is False

    def test_storage_state_is_serialized_outside_lock(self, _browser_settings, monkeypatch):
        """大 SPA 序列化可达数秒：持锁序列化会让其他 worker 全部锁超时"""
        from core import cache_utils

        events: list[str] = []

        class _RecordingLock:
            def __init__(self, path):
                events.append("lock_init")

            def __enter__(self):
                events.append("lock_enter")
                return self

            def __exit__(self, *exc_info):
                events.append("lock_exit")
                return False

        cookies = [{"name": "sessionid", "value": "abc", "domain": "dev.example.com", "path": "/", "expires": -1}]

        class _Context:
            def storage_state(self, path):
                events.append("storage_state")
                Path(path).write_text(json.dumps({"cookies": cookies, "origins": []}), encoding="utf-8")

        monkeypatch.setattr(cache_utils, "FileLock", _RecordingLock)
        cache_utils.save_storage_state(SimpleNamespace(context=_Context()), "alice", "beta")

        assert events.index("storage_state") < events.index("lock_enter")

    def test_check_storage_state_returns_unknown_on_lock_error(self, _browser_settings, monkeypatch):
        """锁超时/IO 异常 ≠ 缓存无效：不能据此删缓存"""
        from core import cache_utils

        page = self._fake_page(
            [{"name": "sessionid", "value": "abc", "domain": "dev.example.com", "path": "/", "expires": -1}]
        )
        cache_utils.save_storage_state(page, "alice", "beta")
        state = next(Path(_browser_settings.browser.cache_dir).glob("alice_*_beta.json"))

        class _TimeoutLock:
            def __init__(self, path):
                pass

            def __enter__(self):
                raise TimeoutError("lock timeout")

            def __exit__(self, *exc_info):
                return False

        monkeypatch.setattr(cache_utils, "FileLock", _TimeoutLock)

        assert cache_utils.check_storage_state(state, "alice", env="beta") is cache_utils.StorageStateStatus.UNKNOWN
        assert cache_utils.is_storage_state_valid(state, "alice", env="beta") is False
        assert state.exists(), "无法校验时不能删除缓存"

    def test_legacy_cache_name_is_still_accepted(self, _browser_settings):
        """升级后历史缓存（无摘要）不能被判为无效，否则会触发全量重登"""
        from core import cache_utils

        state = Path(_browser_settings.browser.cache_dir) / "alice_beta.json"
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(
            json.dumps(
                {
                    "cookies": [
                        {"name": "sessionid", "value": "abc", "domain": "dev.example.com", "path": "/", "expires": -1}
                    ],
                    "origins": [],
                }
            ),
            encoding="utf-8",
        )
        meta = {
            "version": 1,
            "username": "alice",
            "env": "beta",
            "created_at": time.time(),
            "domain": "dev.example.com",
            "path": "/",
        }
        state.with_suffix(".meta.json").write_text(json.dumps(meta), encoding="utf-8")

        assert cache_utils.check_storage_state(state, "alice", env="beta") is cache_utils.StorageStateStatus.VALID


# ============================================================================
# 登录成功判定：不能再是恒真式
# ============================================================================
class _FakeLoginPage:
    def __init__(self, url: str) -> None:
        self.url = url
        self.selector_calls: list[tuple[str, int | None]] = []

    def wait_for_selector(self, selector: str, timeout: int | None = None) -> None:
        self.selector_calls.append((selector, timeout))


class _FakeLoginSettings:
    def __init__(
        self,
        base_url: str = "",
        login_url: str = "",
        selector: str | None = None,
        login_timeout: int = 10000,
    ) -> None:
        self.base_url = base_url
        self.login_url = login_url
        self.login_success_selector = selector
        self.login_timeout = login_timeout


class TestWaitForLoginSuccess:
    """旧实现用 ``wait_for_url(f"{base_url}**")``，连登录页自身都匹配 → 立即返回"""

    def _patch(self, monkeypatch, **kwargs):
        settings_obj = _FakeLoginSettings(**kwargs)
        monkeypatch.setattr("core.cache_utils.settings", settings_obj)
        return settings_obj

    def test_login_page_url_falls_back_to_base_url(self, monkeypatch):
        from core import cache_utils

        self._patch(monkeypatch, base_url="https://example.com")
        assert cache_utils.login_page_url() == "https://example.com/login"

    def test_is_login_url_ignores_query_and_sibling_paths(self, monkeypatch):
        from core import cache_utils

        self._patch(monkeypatch, login_url="https://example.com/login")
        assert cache_utils.is_login_url("https://example.com/login?next=/a")
        assert cache_utils.is_login_url("https://example.com/login/help")
        assert not cache_utils.is_login_url("https://example.com/login-help")
        assert not cache_utils.is_login_url("https://other.example.com/login")

    def test_returns_when_already_off_login_page(self, monkeypatch):
        from core import cache_utils

        self._patch(monkeypatch, login_url="https://example.com/login")
        page = _FakeLoginPage("https://example.com/dashboard")

        cache_utils.wait_for_login_success(page, timeout=50)

    def test_times_out_when_still_on_login_page(self, monkeypatch):
        from core import cache_utils

        self._patch(monkeypatch, login_url="https://example.com/login", login_timeout=10)
        page = _FakeLoginPage("https://example.com/login")

        with pytest.raises(TimeoutError, match="登录未成功"):
            cache_utils.wait_for_login_success(page, timeout=10)

    def test_selector_takes_priority_over_url(self, monkeypatch):
        from core import cache_utils

        self._patch(monkeypatch, selector=".user-avatar", login_url="https://example.com/login")
        page = _FakeLoginPage("https://example.com/login")

        cache_utils.wait_for_login_success(page, timeout=500)

        assert page.selector_calls == [(".user-avatar", 500)]

    def test_without_login_url_raises(self, monkeypatch):
        from core import cache_utils

        self._patch(monkeypatch)
        page = _FakeLoginPage("https://example.com/login")

        with pytest.raises(RuntimeError, match="无法判断登录是否成功"):
            cache_utils.wait_for_login_success(page, timeout=50)


def test_token_cache_is_scoped_by_environment(monkeypatch, tmp_path):
    fake = SimpleNamespace(token_cache_dir=str(tmp_path / "tokens"), token_max_age=3600, env="beta")
    monkeypatch.setattr("core.cache_utils.settings", fake)
    from core.cache_utils import get_token, save_token

    save_token("token-beta", "alice")
    assert get_token("alice") == "token-beta"

    fake.env = "prod"
    assert get_token("alice") is None


def test_token_cache_rejects_filename_collision_between_accounts(monkeypatch, tmp_path):
    fake = SimpleNamespace(token_cache_dir=str(tmp_path / "tokens"), token_max_age=3600, env="beta")
    monkeypatch.setattr("core.cache_utils.settings", fake)
    from core.cache_utils import get_token, save_token

    save_token("token-a", "user@corp.com")

    # 文件名现在带账号摘要，两个账号不再落到同一个文件；payload 的 username
    # 仍会二次校验，确保即便有人手工改名也无法串用 token
    assert get_token("usercorp.com") is None


def test_storage_path_does_not_collide_for_sanitize_equivalent_accounts(monkeypatch, tmp_path):
    """``qa+admin@corp.com`` 与 ``qaadmin@corp.com`` 清洗后同名，必须靠摘要区分"""
    fake = SimpleNamespace(
        env="beta",
        base_url="https://dev.example.com",
        browser_state_cache_enabled=True,
        browser=SimpleNamespace(cache_dir=str(tmp_path / "browser"), cache_max_age=86400, session_cookie_max_age=43200),
    )
    monkeypatch.setattr("core.cache_utils.settings", fake)
    from core.cache_utils import _sanitize_key, get_storage_state_path

    plus = get_storage_state_path("qa+admin@corp.com")
    plain = get_storage_state_path("qaadmin@corp.com")

    assert _sanitize_key("qa+admin@corp.com") == _sanitize_key("qaadmin@corp.com")
    assert plus is not None and plain is not None
    assert plus.name != plain.name
