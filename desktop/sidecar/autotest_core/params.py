"""Parameter validation without a schema dependency.

Handlers receive a :class:`Params` wrapper instead of a raw dict. It supports
both JSON-RPC ``by-name`` objects and ``by-position`` arrays (the registry
declares positional names), and turns every type problem into ``-32602``.
"""

from __future__ import annotations

import builtins
from typing import Any

from .errors import invalid_params

_UNSET = object()

# Method names shadow builtins inside the class body; alias them so mypy can
# still resolve annotations such as ``Str | None``.
Str = builtins.str
Bool = builtins.bool
Int = builtins.int
Float = builtins.float
Dict = builtins.dict


class Params:
    """Validated access to a request's ``params`` member."""

    def __init__(
        self,
        raw: Any,
        *,
        method: str,
        positional: tuple[str, ...] = (),
    ) -> None:
        self.method = method
        self._positional = positional
        if raw is None:
            self._values: dict[str, Any] = {}
            self._source = "object"
            return
        if isinstance(raw, dict):
            self._values = dict(raw)
            self._source = "object"
            return
        if isinstance(raw, list):
            if len(raw) > len(positional):
                raise invalid_params(
                    method,
                    "params",
                    f"最多接受 {len(positional)} 个位置参数，收到 {len(raw)} 个",
                )
            self._values = dict(zip(positional, raw, strict=False))
            self._source = "array"
            return
        raise invalid_params(method, "params", "params 必须是对象或数组")

    # -- public accessors -------------------------------------------------
    def has(self, name: str) -> bool:
        """Whether the caller supplied this parameter (``null`` counts)."""
        return name in self._values

    def as_str(
        self,
        name: str,
        *,
        required: bool = False,
        default: Any = _UNSET,
        allow_empty: bool = False,
        choices: tuple[str, ...] | None = None,
        max_len: int = 4096,
    ) -> Str | None:
        value = self._value(name, required=required, default=default)
        if value is _UNSET:
            return None
        if value is None:
            if required:
                raise invalid_params(self.method, name, "不能为 null")
            return None
        if not isinstance(value, str):
            raise self._type_error(name, "string")
        if not allow_empty and not value:
            raise invalid_params(self.method, name, "不能为空字符串")
        if len(value) > max_len:
            raise invalid_params(self.method, name, f"长度不能超过 {max_len}")
        if choices is not None and value not in choices:
            raise invalid_params(
                self.method,
                name,
                f"只接受 {' / '.join(choices)}，收到 {value!r}",
            )
        return value

    def as_bool(
        self,
        name: str,
        *,
        required: bool = False,
        default: Any = _UNSET,
    ) -> Bool | None:
        value = self._value(name, required=required, default=default)
        if value is _UNSET:
            return None
        if value is None:
            if required:
                raise invalid_params(self.method, name, "不能为 null")
            return None
        if not isinstance(value, bool):
            raise self._type_error(name, "boolean")
        return value

    def as_int(
        self,
        name: str,
        *,
        required: bool = False,
        default: Any = _UNSET,
        minimum: int | None = None,
        maximum: int | None = None,
    ) -> Int | None:
        value = self._value(name, required=required, default=default)
        if value is _UNSET:
            return None
        if value is None:
            if required:
                raise invalid_params(self.method, name, "不能为 null")
            return None
        if isinstance(value, bool) or not isinstance(value, int):
            raise self._type_error(name, "integer")
        if minimum is not None and value < minimum:
            raise invalid_params(self.method, name, f"不能小于 {minimum}")
        if maximum is not None and value > maximum:
            raise invalid_params(self.method, name, f"不能大于 {maximum}")
        return value

    def as_float(
        self,
        name: str,
        *,
        required: bool = False,
        default: Any = _UNSET,
        minimum: float | None = None,
        maximum: float | None = None,
    ) -> Float | None:
        value = self._value(name, required=required, default=default)
        if value is _UNSET:
            return None
        if value is None:
            if required:
                raise invalid_params(self.method, name, "不能为 null")
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise self._type_error(name, "number")
        result = float(value)
        if minimum is not None and result < minimum:
            raise invalid_params(self.method, name, f"不能小于 {minimum}")
        if maximum is not None and result > maximum:
            raise invalid_params(self.method, name, f"不能大于 {maximum}")
        return result

    def as_str_list(
        self,
        name: str,
        *,
        required: bool = False,
        default: Any = _UNSET,
        max_items: int = 100,
        item_max_len: int = 512,
    ) -> list[Str] | None:
        value = self._value(name, required=required, default=default)
        if value is _UNSET:
            return None
        if value is None:
            if required:
                raise invalid_params(self.method, name, "不能为 null")
            return None
        if not isinstance(value, list):
            raise self._type_error(name, "array of strings")
        if len(value) > max_items:
            raise invalid_params(self.method, name, f"最多 {max_items} 项")
        result: list[str] = []
        for index, item in enumerate(value):
            if not isinstance(item, str):
                raise invalid_params(self.method, name, f"第 {index} 项不是字符串")
            if len(item) > item_max_len:
                raise invalid_params(
                    self.method,
                    name,
                    f"第 {index} 项超过 {item_max_len} 个字符",
                )
            result.append(item)
        return result

    def as_dict(
        self,
        name: str,
        *,
        required: bool = False,
        default: Any = _UNSET,
    ) -> Dict[str, Any] | None:
        value = self._value(name, required=required, default=default)
        if value is _UNSET:
            return None
        if value is None:
            if required:
                raise invalid_params(self.method, name, "不能为 null")
            return None
        if not isinstance(value, dict):
            raise self._type_error(name, "object")
        return dict(value)

    def as_list(
        self,
        name: str,
        *,
        required: bool = False,
        default: Any = _UNSET,
        max_items: int = 200,
    ) -> list[Any] | None:
        """A raw array (items are validated by the callee's own schema)."""
        value = self._value(name, required=required, default=default)
        if value is _UNSET:
            return None
        if value is None:
            if required:
                raise invalid_params(self.method, name, "不能为 null")
            return None
        if not isinstance(value, list):
            raise self._type_error(name, "array")
        if len(value) > max_items:
            raise invalid_params(self.method, name, f"最多 {max_items} 项")
        return list(value)

    # -- internals --------------------------------------------------------
    def _value(self, name: str, *, required: bool, default: Any) -> Any:
        if name in self._values:
            return self._values[name]
        if required:
            raise invalid_params(self.method, name, "缺少必填参数")
        return default

    def _type_error(self, name: str, expected: str) -> Exception:
        return invalid_params(
            self.method,
            name,
            f"类型应为 {expected}，收到 {type(self._values.get(name)).__name__}",
        )

    @property
    def source(self) -> str:
        """``object`` or ``array``; useful in debug logs."""
        return self._source
