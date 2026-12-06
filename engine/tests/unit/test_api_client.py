"""APIClient 参数契约与脱敏回归（不联网）"""

import pytest

from api_client.client import APIClient


class FakeResponse:
    status_code = 200
    headers = {"Content-Type": "application/json"}
    text = "{}"

    def json(self):
        return {}


class RecordingSession:
    """记录 requests.Session.request 收到的关键字参数"""

    def __init__(self):
        self.calls = []

    def request(self, **kwargs):
        self.calls.append(kwargs)
        return FakeResponse()

    def close(self):
        pass


@pytest.fixture
def client():
    api = APIClient("https://api.test")
    api.session = RecordingSession()
    return api


def test_json_alias_maps_to_payload(client):
    """requests 习惯写法 json=... 必须能用（旧实现会 duplicate keyword TypeError）"""
    client.post("/login", json={"username": "alice"})
    assert client.session.calls[-1]["json"] == {"username": "alice"}


def test_json_data_still_supported(client):
    client.post("/login", json_data={"username": "alice"})
    assert client.session.calls[-1]["json"] == {"username": "alice"}


def test_json_and_json_data_conflict(client):
    with pytest.raises(TypeError, match="只能传一个"):
        client.post("/login", json={"a": 1}, json_data={"b": 2})


def test_unknown_kwarg_is_rejected(client):
    with pytest.raises(TypeError, match="不支持的参数"):
        client.post("/login", bogus_option=True)


def test_known_passthrough_kwarg_is_forwarded(client):
    client.get("/health", verify=False)
    assert client.session.calls[-1]["verify"] is False


def test_custom_auth_header_counts_as_sensitive():
    assert APIClient._is_sensitive_key("X-Auth-Token")
    assert APIClient._is_sensitive_key("X-Api-Key")
    assert not APIClient._is_sensitive_key("monkey")


def test_bearer_token_is_masked_in_url_display():
    """旧实现只遮住 "Bearer" 这个词，后面的 token 原样返回"""
    masked = APIClient._mask_sensitive_strings(
        "GET https://api.test/x?token=abc Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.abc"
    )
    assert "eyJhbGciOiJIUzI1NiJ9" not in masked
    assert "abc" not in masked
