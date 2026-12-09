"""
APIClient 离线单测（不装 responses/requests_mock，不联网）。

用内存 FakeSession 替换 ``APIClient.session``，验证：

- ``json=`` → ``json_data`` → ``requests`` 的 ``json`` 映射，未知 kwarg 直接报错
- 2xx 返回响应；4xx/5xx 在 ``assert_status`` 处失败（``request()`` 本身不抛）
- 幂等方法重试次数与指数退避（monkeypatch ``time.sleep``）；POST 不重试
- 传输异常（超时/连接错误）原样上抛
- 响应 JSON 解析失败时回退到脱敏文本，不崩
- 请求体/查询参数/响应体/Allure 附件中的口令与 token 全部脱敏

这些用例只依赖 requests 的异常类型，不需要网络或真实服务。
"""

from __future__ import annotations

import contextlib
import inspect
import json
from types import SimpleNamespace

import pytest
import requests

import api_client.client as client_module
from api_client.client import APIClient


# ==================== 假对象 ====================
class FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        payload: dict | None = None,
        text: str | None = None,
        headers: dict | None = None,
        json_error: Exception | None = None,
    ):
        self.status_code = status_code
        self.headers = headers if headers is not None else {"Content-Type": "application/json"}
        self._payload = {} if payload is None else payload
        self._text = text
        self._json_error = json_error
        self.elapsed = SimpleNamespace(total_seconds=lambda: 0.01)

    @property
    def text(self) -> str:
        if self._text is not None:
            return self._text
        return json.dumps(self._payload, ensure_ascii=False)

    def json(self):
        if self._json_error is not None:
            raise self._json_error
        return self._payload


class FakeSession:
    """实现 request() 的假 Session；按顺序吐出响应或异常"""

    def __init__(self, outcomes: list | None = None):
        self.calls: list[dict] = []
        self.outcomes = outcomes if outcomes is not None else [FakeResponse()]
        self.headers: dict = {}
        self.closed = False

    def request(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def close(self):
        self.closed = True


class RecordingLogger:
    def __init__(self):
        self.messages: list[str] = []

    def _record(self, message, *args, **kwargs):
        self.messages.append(str(message) if not args else message % args)

    info = debug = warning = error = critical = _record


class RecordingAllure:
    class attachment_type:
        TEXT = "text"

    def __init__(self):
        self.attachments: list[str] = []
        self.steps: list[str] = []

    def attach(self, body, name=None, attachment_type=None):
        self.attachments.append(body)

    @contextlib.contextmanager
    def step(self, title):
        self.steps.append(title)
        yield


@pytest.fixture
def client() -> APIClient:
    api = APIClient("https://api.test", max_tries=3, backoff_base=1.0, backoff_max=10.0)
    api.session = FakeSession()
    yield api
    api.close()


@pytest.fixture
def log(monkeypatch) -> RecordingLogger:
    logger = RecordingLogger()
    monkeypatch.setattr(client_module, "logger", logger)
    return logger


@pytest.fixture
def allure(monkeypatch) -> RecordingAllure:
    recorder = RecordingAllure()
    monkeypatch.setattr(client_module, "allure", recorder)
    return recorder


# ==================== 参数映射 ====================
def test_json_alias_maps_to_json_payload(client, log):
    response = FakeResponse(payload={"ok": True})
    client.session = FakeSession([response])

    result = client.post("/login", json={"username": "alice", "password": "hunter2"})

    assert result is response
    call = client.session.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "https://api.test/login"
    assert call["json"] == {"username": "alice", "password": "hunter2"}
    assert "json_data" not in call
    assert call["timeout"] == 30


def test_json_data_is_forwarded_as_requests_json(client):
    response = FakeResponse(payload={"ok": True})
    client.session = FakeSession([response])

    client.put("/user", json_data={"name": "alice"})

    assert client.session.calls[0]["json"] == {"name": "alice"}


def test_json_and_json_data_together_are_rejected(client):
    with pytest.raises(TypeError, match="只能传一个"):
        client.post("/login", json={"a": 1}, json_data={"b": 2})


def test_unknown_kwarg_is_rejected_before_sending(client):
    with pytest.raises(TypeError, match="不支持的参数"):
        client.post("/login", bogus_option=True)

    assert client.session.calls == []


# ==================== 状态码 ====================
def test_2xx_returns_response_and_logs_status(client, log):
    response = FakeResponse(status_code=201, payload={"id": 1})
    client.session = FakeSession([response])

    result = client.post("/items", json={"name": "x"})

    assert result is response
    assert result.status_code == 201
    assert any("201" in message for message in log.messages)


@pytest.mark.parametrize("status", [400, 404, 500, 503], ids=["400", "404", "500", "503"])
def test_4xx_5xx_response_returned_then_assert_status_raises(client, status):
    """request() 不自动抛错；业务断言由 assert_status 负责（当前契约）"""
    response = FakeResponse(status_code=status, payload={"error": "bad"})
    client.session = FakeSession([response])

    result = client.get("/resource")

    assert result is response
    assert result.status_code == status
    with pytest.raises(AssertionError, match="Expected status 200"):
        client.assert_status(result, 200)


def test_assert_status_accepts_list(client):
    response = FakeResponse(status_code=404, payload={})

    assert client.assert_status(response, [200, 404]) is client


# ==================== 重试与退避 ====================
def test_retry_recovers_after_transport_errors(client, monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(client_module.time, "sleep", sleeps.append)
    response = FakeResponse(payload={"ok": True})
    client.session = FakeSession(
        [
            requests.exceptions.Timeout("first"),
            requests.exceptions.Timeout("second"),
            response,
        ]
    )

    result = client.get("/health")

    assert result is response
    assert len(client.session.calls) == 3
    assert sleeps == [1.0, 2.0]


def test_retry_exhausted_raises_last_exception(client, monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(client_module.time, "sleep", sleeps.append)
    client.max_tries = 3
    client.session = FakeSession([requests.exceptions.Timeout("always down")])

    with pytest.raises(requests.exceptions.Timeout, match="always down"):
        client.get("/health")

    assert len(client.session.calls) == 3
    assert sleeps == [1.0, 2.0]


def test_retry_backoff_is_capped(client, monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(client_module.time, "sleep", sleeps.append)
    client.backoff_base = 10.0
    client.backoff_max = 15.0
    client.session = FakeSession([requests.exceptions.ConnectionError("down")])

    with pytest.raises(requests.exceptions.ConnectionError):
        client.get("/health")

    assert sleeps == [10.0, 15.0]


def test_post_is_not_retried(client, monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(client_module.time, "sleep", sleeps.append)
    client.session = FakeSession([requests.exceptions.Timeout("down")])

    with pytest.raises(requests.exceptions.Timeout):
        client.post("/orders", json={"sku": "x"})

    assert len(client.session.calls) == 1
    assert sleeps == []


# ==================== 超时与传输异常 ====================
def test_explicit_timeout_overrides_default(client):
    client.session = FakeSession([FakeResponse(payload={})])

    client.get("/slow", timeout=5)

    assert client.session.calls[0]["timeout"] == 5


def test_connection_error_propagates_to_caller(client):
    client.session = FakeSession([requests.exceptions.ConnectionError("dns failure")])

    with pytest.raises(requests.exceptions.ConnectionError, match="dns failure"):
        client.get("/health")


# ==================== 响应解析失败 ====================
def test_response_json_parse_failure_falls_back_to_masked_text(client, log):
    malformed = FakeResponse(
        status_code=200,
        headers={"Content-Type": "application/json"},
        text='{"password": "raw-response-secret"}',
        json_error=json.JSONDecodeError("Expecting value", "{", 0),
    )
    client.session = FakeSession([malformed])

    result = client.get("/broken-json")

    assert result is malformed
    combined = "\n".join(log.messages)
    assert "raw-response-secret" not in combined
    assert "***" in combined


# ==================== 脱敏 ====================
def test_request_secrets_are_masked_in_logs(client, log):
    response = FakeResponse(
        payload={"access_token": "resp-token-999", "user": {"password": "resp-pass-888"}},
    )
    client.session = FakeSession([response])

    client.post(
        "/login?access_token=url-token-123",
        json={"username": "alice", "password": "hunter2-secret", "nested": {"token": "token-456"}},
        params={"sessionid": "session-789", "page": 1},
        headers={"Authorization": "Bearer eyJhbGciOiJIUzI1NiJ9.abc"},
    )

    combined = "\n".join(log.messages)
    for secret in (
        "hunter2-secret",
        "token-456",
        "session-789",
        "url-token-123",
        "resp-token-999",
        "resp-pass-888",
        "eyJhbGciOiJIUzI1NiJ9",
    ):
        assert secret not in combined
    assert "***" in combined


def test_allure_attachments_omit_request_secrets(client, allure):
    client.session = FakeSession([FakeResponse(payload={"access_token": "resp-token-999"})])

    client.post(
        "/login?access_token=url-token-123",
        json={"password": "hunter2-secret"},
        params={"sessionid": "session-789"},
        headers={"Authorization": "Bearer bear-token-abc"},
    )

    combined = "\n".join(allure.attachments)
    for secret in ("hunter2-secret", "session-789", "url-token-123", "bear-token-abc", "resp-token-999"):
        assert secret not in combined
    assert "***" in combined


def test_request_is_not_decorated_with_allure_step():
    """回归：``@allure.step`` 会通过 ``func_parameters`` 把实参写进报告

    ``allure_commons`` 的 ``StepContext.__call__`` 会序列化函数的全部实参，
    ``json={"password": ...}`` 与 ``Authorization`` 会绕过 ``_request_impl``
    里的脱敏直达 allure-results。request() 必须是普通函数。
    """
    assert inspect.isfunction(client_module.APIClient.request)


def test_allure_step_title_omits_request_secrets(client, allure):
    client.session = FakeSession([FakeResponse(payload={"ok": True})])

    client.post(
        "/login?access_token=url-token-123",
        json={"username": "alice", "password": "hunter2-secret"},
        headers={"Authorization": "Bearer bear-token-abc"},
    )

    assert allure.steps, "request() 应产生一个 allure step"
    joined = "\n".join(allure.steps)
    for secret in ("hunter2-secret", "url-token-123", "bear-token-abc"):
        assert secret not in joined


def test_close_closes_underlying_session(client):
    client.session = FakeSession()

    client.close()

    assert client.session.closed is True


def test_transport_error_text_is_masked_in_logs_and_allure(client, log, allure):
    """异常原文常带完整 URL/body：日志与错误附件都不能泄露口令"""
    error = requests.exceptions.ConnectionError("POST https://api.test/login?password=hunter2 failed token=token-abc")
    client.session = FakeSession([error])

    with pytest.raises(requests.exceptions.ConnectionError):
        client.post("/login?password=hunter2")

    combined = "\n".join(log.messages) + "\n" + "\n".join(allure.attachments)
    assert "hunter2" not in combined
    assert "token-abc" not in combined
    assert "***" in combined


def test_tuple_params_are_masked(client, log, allure):
    """requests 支持 params=[("password", ...)]，tuple 也必须脱敏（H14 回归）"""
    client.session = FakeSession([FakeResponse(200, {"ok": True})])

    client.get("/users", params=[("password", "hunter2")])

    combined = "\n".join(log.messages) + "\n" + "\n".join(allure.attachments)
    assert "hunter2" not in combined


def test_bearer_opaque_token_is_masked():
    """预脱敏不能先把 Bearer 替换掉，导致后面的 opaque token 泄露"""
    masked = APIClient._mask_sensitive_strings("Request failed: Authorization: Bearer opaque-token-xyz")

    assert "opaque-token-xyz" not in masked


# ==================== 企业 CA：CUSTOM_CA_BUNDLE 必须有消费者 ====================
def test_custom_ca_bundle_is_forwarded_to_requests(client, monkeypatch, tmp_path):
    ca = tmp_path / "corp-ca.pem"
    ca.write_text("-----BEGIN CERTIFICATE-----", encoding="utf-8")
    monkeypatch.setenv("CUSTOM_CA_BUNDLE", str(ca))

    client.get("/health")

    assert client.session.calls[0]["verify"] == str(ca)


def test_explicit_verify_wins_over_custom_ca_bundle(client, monkeypatch, tmp_path):
    ca = tmp_path / "corp-ca.pem"
    ca.write_text("-----BEGIN CERTIFICATE-----", encoding="utf-8")
    monkeypatch.setenv("CUSTOM_CA_BUNDLE", str(ca))

    client.get("/health", verify=False)

    assert client.session.calls[0]["verify"] is False


def test_missing_ca_bundle_is_ignored(client, monkeypatch, tmp_path):
    monkeypatch.setenv("CUSTOM_CA_BUNDLE", str(tmp_path / "gone.pem"))

    client.get("/health")

    assert "verify" not in client.session.calls[0]
