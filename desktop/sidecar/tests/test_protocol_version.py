"""Protocol version negotiation (design doc 6.2)."""

from __future__ import annotations

import pytest
from autotest_core.errors import RpcError
from autotest_core.protocol.version import (
    HOST_FEATURES,
    ProtocolVersion,
    hello_params,
    negotiate,
    parse_features,
    require_supported,
)


def test_parse_valid() -> None:
    assert ProtocolVersion.parse("2.1") == ProtocolVersion(2, 1)
    assert str(ProtocolVersion.parse("2.0")) == "2.0"


@pytest.mark.parametrize("value", ["2", "2.1.0", "v2.1", "2.x", "", None, 2.1])
def test_parse_invalid(value: object) -> None:
    with pytest.raises(RpcError) as excinfo:
        ProtocolVersion.parse(value)
    assert excinfo.value.data["code"] == "E_ENGINE_PROTOCOL"


def test_from_wire_ignores_unknown_keys() -> None:
    version = ProtocolVersion.from_wire({"major": 2, "minor": 7, "future": True})
    assert version == ProtocolVersion(2, 7)


def test_from_wire_rejects_bool() -> None:
    with pytest.raises(RpcError):
        ProtocolVersion.from_wire({"major": True, "minor": 1})


def test_require_supported() -> None:
    require_supported(ProtocolVersion(2, 9))
    with pytest.raises(RpcError) as excinfo:
        require_supported(ProtocolVersion(1, 0))
    assert excinfo.value.data["declared"] == "1.0"


def test_negotiate_takes_min_minor_and_intersection() -> None:
    result = negotiate(
        ProtocolVersion(2, 1),
        ProtocolVersion(2, 4),
        host_features=("stream-analyze", "cancel"),
        adapter_features=("stream-analyze", "unknown-feature"),
    )
    assert result.version == ProtocolVersion(2, 1)
    assert result.features == ("stream-analyze",)


def test_negotiate_adapter_older_minor() -> None:
    result = negotiate(ProtocolVersion(2, 3), ProtocolVersion(2, 1))
    assert result.version == ProtocolVersion(2, 1)


def test_negotiate_major_mismatch() -> None:
    with pytest.raises(RpcError) as excinfo:
        negotiate(ProtocolVersion(2, 1), ProtocolVersion(3, 0))
    data = excinfo.value.data
    assert data["host"] == "2.1"
    assert data["adapter"] == "3.0"


def test_hello_params_shape() -> None:
    params = hello_params()
    assert params["protocol"] == {"major": 2, "minor": 1}
    assert params["features"] == list(HOST_FEATURES)


def test_parse_features_validation() -> None:
    assert parse_features(["a", "a", "b-1"]) == ("a", "b-1")
    with pytest.raises(RpcError):
        parse_features(["Bad Feature"])
    with pytest.raises(RpcError):
        parse_features("stream")
