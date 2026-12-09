"""
SmartLogin 单元测试（不启动真实浏览器、不联网）。

锁住两类容易回退的约定：

1. 启动参数语义：
   - ``start_browser()`` 不传 ``headless`` 时必须传 None，交给 launch_browser 读配置
   - ``start_browser()`` 失败时停止 playwright，不把半启动状态留成"已启动"

2. 登录/缓存状态机：
   - ``login()`` 成功、登录函数抛错、等待登录超时三条路径
   - ``load_state()`` 的缓存缺失 / 有效 / 过期 / 损坏 JSON / 浏览器拒绝加载
   - ``save_state()`` 有页面与无页面
   - ``smart_login()`` 缓存命中不重登、缓存缺失才登录并保存、失败不得当成功

所有 page/context/browser 都是内存假对象；缓存走 tmp_path。
"""

from __future__ import annotations

import json
from datetime import datetime as real_datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

import auth.smart_login as smart_login_module
import core.cache_utils as cache_utils
from auth.smart_login import SmartLogin
from config import settings
from core.browser_launcher import launch_browser


# ==================== 真实浏览器替换品 ====================
class FakePage:
    def __init__(self, url: str = "https://dev.example.com/home"):
        self.url = url
        self.closed = False

    def close(self):
        self.closed = True


class FakeContext:
    def __init__(self, page: FakePage):
        self.page = page
        self.closed = False

    def new_page(self) -> FakePage:
        return self.page

    def close(self):
        self.closed = True


class FakeBrowser:
    def __init__(self, page: FakePage | None = None):
        self.page = page or FakePage()
        self.context_kwargs: list[dict] = []
        self.contexts: list[FakeContext] = []
        self.new_context_error: Exception | None = None
        self.closed = False

    def new_context(self, **kwargs) -> FakeContext:
        self.context_kwargs.append(kwargs)
        if self.new_context_error is not None:
            raise self.new_context_error
        context = FakeContext(self.page)
        self.contexts.append(context)
        return context

    def close(self):
        self.closed = True


class _StoppablePlaywright:
    def __init__(self):
        self.stopped = False

    def stop(self):
        self.stopped = True


class _FakeBrowserType:
    """只记录 launch 入参，不真的启动浏览器"""

    def __init__(self):
        self.calls: list[dict] = []

    def launch(self, **kwargs):
        self.calls.append(kwargs)
        return object()


class _FakePlaywright:
    def __init__(self):
        self.chromium = _FakeBrowserType()


class _FakePlaywrightManager:
    def start(self):
        return _FakePlaywright()


@pytest.fixture
def launch_calls(monkeypatch) -> list[dict]:
    """拦截 smart_login 内部的 launch_browser 与 sync_playwright"""
    calls: list[dict] = []

    def fake_launch(playwright, headless=None, extra_args=None):
        calls.append({"headless": headless, "extra_args": extra_args})
        return object()

    monkeypatch.setattr(smart_login_module, "launch_browser", fake_launch)
    monkeypatch.setattr(smart_login_module, "sync_playwright", lambda: _FakePlaywrightManager())
    return calls


def _make_login(login_func=None, env: str = "beta") -> SmartLogin:
    """已"启动"的 SmartLogin：browser 是假对象，不会再调用 sync_playwright"""
    smart = SmartLogin("alice", "hunter2", login_func=login_func, env=env)
    smart.browser = FakeBrowser()
    smart.is_browser_started = True
    return smart


def _seed_cache(expires: int = -1) -> None:
    """通过真实 save_storage_state 写入缓存 + sidecar，避免手写内部元数据格式"""
    state = {
        "cookies": [{"name": "sessionid", "value": "abc", "domain": ".example.com", "path": "/", "expires": expires}],
        "origins": [],
    }
    page = FakePage()
    page.context = SimpleNamespace(  # type: ignore[attr-defined]  # 运行期动态挂载的假 context
        storage_state=lambda *, path=None: Path(path).write_text(json.dumps(state), encoding="utf-8")
    )
    cache_utils.save_storage_state(page, "alice", "beta")


@pytest.fixture
def state_file(tmp_path, monkeypatch) -> Path:
    """把缓存路径固定到 tmp_path；写入与读取走同一份真实实现"""
    path = tmp_path / "alice_beta.json"
    monkeypatch.setattr(smart_login_module, "get_storage_state_path", lambda username, env=None: path)
    monkeypatch.setattr(cache_utils, "get_storage_state_path", lambda username, env=None: path)
    return path


# ==================== 启动参数（原有回归） ====================
def test_start_browser_defaults_to_config(launch_calls):
    """无参调用应传 headless=None（跟随配置），而不是写死 False"""
    SmartLogin("u", "p").start_browser()

    assert len(launch_calls) == 1
    assert launch_calls[0]["headless"] is None
    assert "--no-sandbox" in launch_calls[0]["extra_args"]


def test_start_browser_explicit_headless_overrides(launch_calls):
    SmartLogin("u", "p").start_browser(headless=True)

    assert launch_calls[0]["headless"] is True


def test_launch_browser_follows_config_when_headless_is_none(monkeypatch):
    monkeypatch.setattr(settings.browser, "headless", True)
    fake = _FakePlaywright()

    launch_browser(fake, headless=None)

    assert fake.chromium.calls[-1]["headless"] is True


def test_launch_browser_explicit_headless_wins_over_config(monkeypatch):
    monkeypatch.setattr(settings.browser, "headless", False)
    fake = _FakePlaywright()

    launch_browser(fake, headless=True)

    assert fake.chromium.calls[-1]["headless"] is True


# ==================== login() 三条路径 ====================
def test_login_success_invokes_login_func_with_page_and_credentials(monkeypatch):
    calls: list[tuple[FakePage, str, str]] = []
    waits: list[tuple[FakePage, int]] = []

    def login_func(page, username, password):
        calls.append((page, username, password))

    def wait_for_success(page, timeout=None):
        waits.append((page, timeout))

    monkeypatch.setattr(smart_login_module, "wait_for_login_success", wait_for_success)
    smart = _make_login(login_func)

    smart.login()

    assert len(calls) == 1
    page, username, password = calls[0]
    assert page is smart.page
    assert (username, password) == ("alice", "hunter2")
    assert waits == [(smart.page, smart_login_module.settings.login_timeout)]
    assert smart.browser.context_kwargs[0] == smart.context_options


def test_login_success_clears_password(monkeypatch):
    monkeypatch.setattr(smart_login_module, "wait_for_login_success", lambda page, timeout=None: None)
    smart = _make_login(lambda page, username, password: None)

    smart.login()

    assert not hasattr(smart, "_password")
    assert smart.page is not None


def test_login_rejects_missing_password_without_touching_browser():
    smart = _make_login()
    smart._clear_password()

    with pytest.raises(ValueError, match="密码不可用"):
        smart.login()

    assert smart.browser.context_kwargs == []
    assert smart.page is None


def test_login_propagates_login_func_failure_and_keeps_password(monkeypatch):
    def broken_login(page, username, password):
        raise RuntimeError("bad credentials")

    smart = _make_login(broken_login)

    with pytest.raises(RuntimeError, match="bad credentials"):
        smart.login()

    # 失败时不能假装成功：页面已创建，但密码没有被清除
    assert smart.page is not None
    assert smart._password == "hunter2"


def test_login_propagates_wait_timeout_and_keeps_password(monkeypatch):
    def still_on_login_page(page, timeout=None):
        raise TimeoutError("仍在登录页")

    monkeypatch.setattr(smart_login_module, "wait_for_login_success", still_on_login_page)
    smart = _make_login(lambda page, username, password: None)

    with pytest.raises(TimeoutError, match="仍在登录页"):
        smart.login()

    assert smart._password == "hunter2"


# ==================== load_state() ====================
def test_load_state_returns_false_when_cache_missing_without_starting_browser(state_file):
    smart = SmartLogin("alice", "hunter2", env="beta")

    assert smart.load_state() is False

    assert smart.is_browser_started is False
    assert smart.browser is None
    assert smart.page is None


def test_load_state_loads_valid_cache_into_new_context(state_file):
    _seed_cache()
    smart = _make_login()

    assert smart.load_state() is True

    assert smart.browser.context_kwargs[0]["storage_state"] == str(state_file)
    assert smart.browser.context_kwargs[0] == {"storage_state": str(state_file), **smart.context_options}
    assert smart.context is smart.browser.contexts[0]
    assert smart.page is smart.browser.page


def test_load_state_starts_browser_when_cache_exists(state_file, monkeypatch):
    _seed_cache()
    smart = SmartLogin("alice", "hunter2", env="beta")

    def fake_start_browser():
        smart.browser = FakeBrowser()
        smart.is_browser_started = True

    monkeypatch.setattr(smart, "start_browser", fake_start_browser)

    assert smart.load_state() is True
    assert smart.is_browser_started is True
    assert smart.page is smart.browser.page


def test_load_state_backs_up_expired_cache_and_returns_false(state_file):
    _seed_cache(expires=1)
    smart = _make_login()

    assert smart.load_state() is False

    assert not state_file.exists()
    backups = list(state_file.parent.glob("alice_beta.json.bak.*"))
    assert len(backups) == 1
    # 过期缓存不能被当成已登录：没有创建 context/page
    assert smart.page is None
    assert smart.context is None


def test_load_state_does_not_start_browser_for_invalid_cache(state_file, monkeypatch):
    """过期/损坏缓存必须先备份删除，再决定是否启动浏览器"""
    _seed_cache(expires=1)
    smart = SmartLogin("alice", "hunter2", env="beta")
    started: list[int] = []
    monkeypatch.setattr(smart, "start_browser", lambda: started.append(1))

    assert smart.load_state() is False

    assert started == []
    assert not state_file.exists()


def test_load_state_backs_up_corrupt_json_and_returns_false(state_file):
    _seed_cache()
    state_file.write_text("{not valid json", encoding="utf-8")
    smart = _make_login()

    assert smart.load_state() is False

    assert not state_file.exists()
    assert len(list(state_file.parent.glob("alice_beta.json.bak.*"))) == 1
    assert smart.page is None


def test_load_state_keeps_cache_when_validation_is_unknown(state_file, monkeypatch):
    """锁超时/IO 异常时无法校验，不等于缓存坏了：不能归档，也不能启动浏览器"""
    _seed_cache()
    monkeypatch.setattr(
        smart_login_module,
        "check_storage_state",
        lambda *a, **kw: cache_utils.StorageStateStatus.UNKNOWN,
    )
    smart = _make_login()

    assert smart.load_state() is False

    assert state_file.exists(), "无法校验时保留缓存，其他 worker 可能正在用"
    assert list(state_file.parent.glob("alice_beta.json.bak.*")) == []
    assert smart.page is None


def test_load_state_deletes_cache_when_browser_rejects_storage_state(state_file):
    _seed_cache()
    smart = _make_login()
    smart.browser.new_context_error = RuntimeError("invalid storage state")

    assert smart.load_state() is False

    assert not state_file.exists()
    assert smart.page is None
    assert smart.context is None


def test_load_state_backup_name_uses_random_suffix(state_file, monkeypatch):
    """同秒并发不能因为备份名冲突直接失败；备份名必须带随机后缀"""

    class FixedDatetime:
        @classmethod
        def now(cls):
            return real_datetime(2026, 1, 2, 3, 4, 5)

    monkeypatch.setattr(smart_login_module, "datetime", FixedDatetime)
    _seed_cache(expires=1)
    backup = state_file.with_suffix(".json.bak.20260102030405")
    backup.write_text("old backup", encoding="utf-8")
    smart = _make_login()

    assert smart.load_state() is False

    backups = list(state_file.parent.glob("alice_beta.json.bak.*"))
    assert backup.exists()
    assert len(backups) == 2
    assert not state_file.exists()


# ==================== save_state() ====================
def test_save_state_persists_page_with_username_and_env(monkeypatch):
    saved: list[tuple[FakePage, str, str | None]] = []
    monkeypatch.setattr(
        smart_login_module,
        "save_storage_state",
        lambda page, username, env=None: saved.append((page, username, env)),
    )
    smart = _make_login(env="prod")
    smart.page = FakePage()

    smart.save_state()

    assert saved == [(smart.page, "alice", "prod")]


def test_save_state_without_page_does_not_persist(monkeypatch):
    saved = []
    monkeypatch.setattr(
        smart_login_module,
        "save_storage_state",
        lambda page, username, env=None: saved.append((page, username, env)),
    )
    smart = SmartLogin("alice", "hunter2", env="beta")

    smart.save_state()

    assert saved == []


# ==================== smart_login() 状态机 ====================
def test_smart_login_returns_cached_page_without_relogin(state_file, monkeypatch):
    _seed_cache()
    login_calls: list[tuple] = []
    saved: list[tuple] = []
    monkeypatch.setattr(
        smart_login_module,
        "save_storage_state",
        lambda page, username, env=None: saved.append((page, username, env)),
    )
    smart = _make_login(lambda page, username, password: login_calls.append((page, username, password)))

    page = smart.smart_login()

    assert page is smart.page
    assert login_calls == []
    assert saved == []


def test_smart_login_logs_in_and_saves_when_cache_missing(state_file, monkeypatch):
    waits: list[tuple[FakePage, int]] = []
    saved: list[tuple[FakePage, str, str | None]] = []
    login_calls: list[tuple[FakePage, str, str]] = []

    monkeypatch.setattr(
        smart_login_module,
        "wait_for_login_success",
        lambda page, timeout=None: waits.append((page, timeout)),
    )
    monkeypatch.setattr(
        smart_login_module,
        "save_storage_state",
        lambda page, username, env=None: saved.append((page, username, env)),
    )

    def login_func(page, username, password):
        login_calls.append((page, username, password))

    smart = _make_login(login_func)

    page = smart.smart_login()

    assert page is smart.page
    assert login_calls == [(smart.page, "alice", "hunter2")]
    assert waits == [(smart.page, smart_login_module.settings.login_timeout)]
    assert saved == [(smart.page, "alice", "beta")]
    assert not hasattr(smart, "_password")


def test_smart_login_does_not_save_when_login_wait_times_out(state_file, monkeypatch):
    def still_on_login_page(page, timeout=None):
        raise TimeoutError("仍未离开登录页")

    saved = []
    monkeypatch.setattr(smart_login_module, "wait_for_login_success", still_on_login_page)
    monkeypatch.setattr(
        smart_login_module,
        "save_storage_state",
        lambda page, username, env=None: saved.append((page, username, env)),
    )
    smart = _make_login()

    with pytest.raises(RuntimeError, match="智能登录失败"):
        smart.smart_login()

    # 未认证状态绝不能写入缓存，浏览器也要被清理
    assert saved == []
    assert smart.is_browser_started is False
    assert smart.browser.closed is True
    assert smart.page is None


def test_smart_login_wraps_login_failure_and_stops_browser(state_file, monkeypatch):
    saved = []
    monkeypatch.setattr(
        smart_login_module,
        "save_storage_state",
        lambda page, username, env=None: saved.append((page, username, env)),
    )
    smart = _make_login(lambda page, username, password: (_ for _ in ()).throw(ValueError("no account")))

    with pytest.raises(RuntimeError, match="智能登录失败") as excinfo:
        smart.smart_login()

    assert isinstance(excinfo.value.__cause__, ValueError)
    assert saved == []
    assert smart.is_browser_started is False


def test_start_browser_failure_stops_playwright_and_reraises(monkeypatch):
    created: list[_StoppablePlaywright] = []

    def fake_sync_playwright():
        playwright = _StoppablePlaywright()
        created.append(playwright)
        return SimpleNamespace(start=lambda: playwright)

    def exploding_launch(playwright, headless=None, extra_args=None):
        raise RuntimeError("browser binary missing")

    monkeypatch.setattr(smart_login_module, "sync_playwright", fake_sync_playwright)
    monkeypatch.setattr(smart_login_module, "launch_browser", exploding_launch)
    smart = SmartLogin("alice", "hunter2")

    with pytest.raises(RuntimeError, match="browser binary missing"):
        smart.start_browser()

    assert created[0].stopped is True
    assert smart.playwright is None
    assert smart.is_browser_started is False


def test_context_manager_does_not_swallow_exceptions(monkeypatch):
    smart = _make_login()
    smart.page = FakePage()
    monkeypatch.setattr(smart, "smart_login", lambda: smart.page)

    page, context = smart.__enter__()

    assert page is smart.page
    assert context is None  # 假 browser 未经 load_state/login，未建 context
    assert smart.__exit__(ValueError, ValueError("boom"), None) is False
    assert smart.page is None
    assert smart.browser.closed is True
