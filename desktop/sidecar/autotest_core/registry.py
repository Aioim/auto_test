"""Method registry.

Methods are registered explicitly (no import-time magic beyond the package
list in :mod:`autotest_core.app`) so ``--list-methods`` and tests see exactly
the same table the server serves.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .errors import ENGINE_TOOLCHAIN, ENGINE_UNTRUSTED, METHOD_NOT_FOUND, RpcError
from .params import Params

Handler = Callable[[Any, Params], Any]

#: ``none`` = always allowed, ``trusted`` = user approved these engine bytes,
#: ``runnable`` = trusted *and* the toolchain preflight passed.
REQUIREMENTS = ("none", "trusted", "runnable")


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
    #: Trust gate enforced *before* the handler runs (see ``REQUIREMENTS``).
    requires: str = "none"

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
        requires: str = "none",
    ) -> Callable[[Handler], Handler]:
        """Decorator form: ``@registry.method("ping", summary="...")``."""
        if requires not in REQUIREMENTS:
            raise ValueError(f"unknown requirement: {requires}")

        def decorator(handler: Handler) -> Handler:
            self.add(
                MethodSpec(
                    name=name,
                    handler=handler,
                    summary=summary,
                    positional=positional,
                    params=params,
                    requires=requires,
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
        spec = self.get(name)
        _enforce_requirement(spec, context)
        return spec.invoke(context, raw_params)

    def names(self) -> list[str]:
        return sorted(self._methods)

    def describe(self) -> list[dict[str, Any]]:
        return [self._methods[name].describe() for name in self.names()]


def _enforce_requirement(spec: MethodSpec, context: Any) -> None:
    """One gate for every write/execute method.

    Putting the check here means a new method cannot forget it: the v2 trust
    state lives on the open workspace and is one bit, so it is not
    re-implemented per handler. A project without an engine is left alone (the
    handler returns a precise ``E_NOT_AUTHORABLE``/``E_ENGINE_NOT_FOUND``).
    """
    if spec.requires == "none":
        return
    workspace = getattr(context, "workspace_v2", None)
    if workspace is None or workspace.manifest is None:
        return
    trust = workspace.trust_state or {}
    if not trust.get("ok"):
        raise RpcError(
            ENGINE_UNTRUSTED,
            "ENGINE_UNTRUSTED",
            {
                "code": "E_UNTRUSTED",
                "stage": "trust",
                "message": "引擎未受信任，已拒绝该操作",
                "detail": "；".join(trust.get("reasons") or []) or None,
            },
        )
    if spec.requires != "runnable":
        return
    from .engines.preflight import check_tools, failed_tools
    from .engines.toolchain import project_python

    python = project_python(
        context.project_configs,
        workspace.root,
        engine_root=workspace.manifest.root,
    )
    failed = failed_tools(
        check_tools(
            workspace.manifest,
            project_root=workspace.root,
            python=python,
        )
    )
    if failed:
        raise RpcError(
            ENGINE_TOOLCHAIN,
            "ENGINE_TOOLCHAIN",
            {
                "code": "E_TOOLCHAIN",
                "stage": "preflight",
                "message": f"运行环境不完整：{', '.join(check.name for check in failed)}",
                # The interpreter is the actionable half: the UI can jump to
                # 「项目配置」 with this path shown instead of only a tool name.
                "python": python,
                "hint": "在「项目配置」里选择该项目的 Python 解释器（或修正其依赖）",
                # Stable action id: the UI offers this as 「修复运行环境」.
                "fix": "project.python.repair",
                "detail": [check.as_dict() for check in failed],
            },
        )
