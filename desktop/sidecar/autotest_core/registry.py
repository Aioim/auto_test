"""Method registry.

Methods are registered explicitly (no import-time magic beyond the package
list in :mod:`autotest_core.app`) so ``--list-methods`` and tests see exactly
the same table the server serves.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .errors import METHOD_NOT_FOUND, RpcError
from .params import Params

Handler = Callable[[Any, Params], Any]


@dataclass(frozen=True)
class ParamDoc:
    """Human-facing parameter description for ``--list-methods``."""

    name: str
    kind: str
    required: bool = False
    description: str = ""
    default: Any = None


@dataclass(frozen=True)
class MethodSpec:
    name: str
    handler: Handler
    summary: str = ""
    #: Names used when a client sends ``params`` as a JSON array.
    positional: tuple[str, ...] = ()
    params: tuple[ParamDoc, ...] = field(default_factory=tuple)

    def invoke(self, context: Any, raw_params: Any) -> Any:
        params = Params(raw_params, method=self.name, positional=self.positional)
        return self.handler(context, params)

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "summary": self.summary,
            "positional": list(self.positional),
            "params": [
                {
                    "name": param.name,
                    "type": param.kind,
                    "required": param.required,
                    "description": param.description,
                    **({"default": param.default} if param.default is not None else {}),
                }
                for param in self.params
            ],
        }


class Registry:
    def __init__(self) -> None:
        self._methods: dict[str, MethodSpec] = {}

    def add(self, spec: MethodSpec) -> None:
        if spec.name in self._methods:
            raise ValueError(f"duplicate method: {spec.name}")
        self._methods[spec.name] = spec

    def method(
        self,
        name: str,
        *,
        summary: str = "",
        positional: tuple[str, ...] = (),
        params: tuple[ParamDoc, ...] = (),
    ) -> Callable[[Handler], Handler]:
        """Decorator form: ``@registry.method("ping", summary="...")``."""

        def decorator(handler: Handler) -> Handler:
            self.add(
                MethodSpec(
                    name=name,
                    handler=handler,
                    summary=summary,
                    positional=positional,
                    params=params,
                )
            )
            return handler

        return decorator

    def get(self, name: str) -> MethodSpec:
        try:
            return self._methods[name]
        except KeyError as exc:
            raise RpcError(
                METHOD_NOT_FOUND,
                "METHOD_NOT_FOUND",
                {"method": name},
            ) from exc

    def invoke(self, name: str, context: Any, raw_params: Any) -> Any:
        return self.get(name).invoke(context, raw_params)

    def names(self) -> list[str]:
        return sorted(self._methods)

    def describe(self) -> list[dict[str, Any]]:
        return [self._methods[name].describe() for name in self.names()]
