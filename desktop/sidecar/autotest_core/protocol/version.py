"""Engine protocol versions and feature negotiation.

The engine protocol is versioned as ``major.minor``:

* ``major`` changes only for incompatible message shapes -- the host rejects
  any other major with ``E_ENGINE_PROTOCOL``;
* ``minor`` is additive only -- both sides take the smaller value, so a host
  and an adapter built against different minors still interoperate;
* ``features`` are capability flags carried by ``hello``; the effective list is
  the intersection, and unknown features are ignored by the side that does not
  know them.

``analysis.schema`` is deliberately **not** part of this module: it versions
the *meaning* of analyzed units (see :mod:`autotest_core.engines.manifest`) and
invalidates caches independently of the wire protocol.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, cast

from ..errors import ENGINE_PROTOCOL, RpcError

#: The host speaks major 2 only. Everything else is rejected before spawn.
SUPPORTED_MAJOR = 2

#: Minor implemented by this host; the effective minor is ``min`` of both.
LATEST_MINOR = 1

#: Default feature set offered by the host in ``hello``.
HOST_FEATURES: tuple[str, ...] = ("stream-analyze",)

_PROTOCOL_RE = re.compile(r"^(?P<major>\d{1,4})\.(?P<minor>\d{1,4})$")
_FEATURE_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")


def protocol_error(message: str, *, detail: str | None = None, **extra: Any) -> RpcError:
    """Build the single error shape used for protocol failures."""
    data: dict[str, Any] = {
        "code": "E_ENGINE_PROTOCOL",
        "stage": "protocol",
        "message": message,
        "detail": detail,
    }
    data.update(extra)
    return RpcError(ENGINE_PROTOCOL, "ENGINE_PROTOCOL", data)


@dataclass(frozen=True, order=True)
class ProtocolVersion:
    """A ``major.minor`` protocol version."""

    major: int
    minor: int

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}"

    def to_wire(self) -> dict[str, int]:
        return {"major": self.major, "minor": self.minor}

    @classmethod
    def parse(cls, value: Any, *, field: str = "protocol") -> ProtocolVersion:
        """Parse ``"2.1"``; anything else is a protocol error."""
        if not isinstance(value, str):
            raise protocol_error(
                f"{field} 必须是 major.minor 字符串",
                detail=f"实际类型：{type(value).__name__}",
                field=field,
            )
        match = _PROTOCOL_RE.match(value)
        if match is None:
            raise protocol_error(
                f"{field} 格式非法",
                detail=f"期望 major.minor（如 2.1），实际：{value!r}",
                field=field,
            )
        return cls(int(match.group("major")), int(match.group("minor")))

    @classmethod
    def from_wire(cls, value: Any, *, field: str = "protocol") -> ProtocolVersion:
        """Parse the ``{major, minor}`` object carried by ``hello``.

        Unknown fields are ignored on purpose: a newer adapter may add keys to
        the same object without breaking an older host.
        """
        if not isinstance(value, dict):
            raise protocol_error(
                f"{field} 必须是对象",
                detail=f"实际类型：{type(value).__name__}",
                field=field,
            )
        major = value.get("major")
        minor = value.get("minor")
        for key, item in (("major", major), ("minor", minor)):
            if isinstance(item, bool) or not isinstance(item, int) or item < 0:
                raise protocol_error(
                    f"{field}.{key} 必须是非负整数",
                    detail=f"实际值：{item!r}",
                    field=f"{field}.{key}",
                )
        return cls(cast(int, major), cast(int, minor))


def require_supported(
    version: ProtocolVersion,
    *,
    supported_major: int = SUPPORTED_MAJOR,
    source: str = "manifest",
) -> None:
    """Reject a declared major that the host cannot speak."""
    if version.major != supported_major:
        raise protocol_error(
            f"适配器协议主版本不受支持（需要 {supported_major}.x）",
            detail=f"{source} 声明 {version}",
            declared=str(version),
            supported=f"{supported_major}.x",
        )


def parse_features(value: Any, *, field: str = "features") -> tuple[str, ...]:
    """Validate a feature list; order is preserved and duplicates removed."""
    if value is None:
        return ()
    if not isinstance(value, list):
        raise protocol_error(
            f"{field} 必须是字符串数组",
            detail=f"实际类型：{type(value).__name__}",
            field=field,
        )
    seen: dict[str, None] = {}
    for index, item in enumerate(value):
        if not isinstance(item, str) or not _FEATURE_RE.match(item):
            raise protocol_error(
                f"{field}[{index}] 不是合法 feature 名",
                detail=f"实际值：{item!r}",
                field=f"{field}[{index}]",
            )
        seen.setdefault(item, None)
    return tuple(seen)


@dataclass(frozen=True)
class Negotiated:
    """Result of a successful ``hello`` handshake."""

    version: ProtocolVersion
    features: tuple[str, ...]
    host: ProtocolVersion
    adapter: ProtocolVersion

    def has(self, feature: str) -> bool:
        return feature in self.features


def negotiate(
    host: ProtocolVersion,
    adapter: ProtocolVersion,
    *,
    host_features: tuple[str, ...] | list[str] = HOST_FEATURES,
    adapter_features: tuple[str, ...] | list[str] = (),
) -> Negotiated:
    """Apply the ``hello`` rules: same major, min minor, feature intersection."""
    if host.major != adapter.major:
        raise protocol_error(
            "适配器协议主版本与宿主不一致",
            detail=f"宿主 {host}，适配器 {adapter}",
            host=str(host),
            adapter=str(adapter),
        )
    effective = ProtocolVersion(host.major, min(host.minor, adapter.minor))
    adapter_set = set(adapter_features)
    features = tuple(item for item in host_features if item in adapter_set)
    return Negotiated(
        version=effective,
        features=features,
        host=host,
        adapter=adapter,
    )


def hello_params(
    *,
    host: ProtocolVersion | None = None,
    features: tuple[str, ...] | list[str] = HOST_FEATURES,
) -> dict[str, Any]:
    """The ``params`` object for the ``hello`` request."""
    version = host or ProtocolVersion(SUPPORTED_MAJOR, LATEST_MINOR)
    return {"protocol": version.to_wire(), "features": list(features)}
