"""Provider descriptors and unit/delta types for the sidecar semantic layer."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

Granularity = Literal["file", "workspace"]

#: Provider versions are informational on the sidecar side; the engine worker
#: already folds its own provider version into every unit hash. Keep them in
#: sync with ``engine/scripts/semantic/model.py::PROVIDER_VERSIONS`` so logs and
#: diagnostics do not report two different versions for the same provider.
SCHEMA_VERSION = 1

RUNTIME_COMMAND = "autotest-core workspace"


@dataclass(frozen=True)
class ProviderSpec:
    """A registered semantic provider.

    ``include`` / ``global_inputs`` describe what the engine already knows; the
    sidecar uses them for diagnostics and for invalidation rules that cannot be
    derived from a unit's ``inputs`` (for example a brand-new test file).
    """

    kind: str
    granularity: Granularity
    include: tuple[str, ...] = ()
    global_inputs: tuple[str, ...] = ()
    provides: tuple[str, ...] = ()
    version: int = 1


PROVIDERS: tuple[ProviderSpec, ...] = (
    ProviderSpec(
        kind="cases",
        granularity="file",
        include=("tests/**/*.py",),
        global_inputs=("conftest.py", "pyproject.toml", "pytest.ini", "setup.cfg", "tox.ini"),
        provides=("cases", "data"),
    ),
    ProviderSpec(
        kind="data",
        granularity="file",
        include=("test_data/test_cases/**/*.yaml",),
        provides=("data",),
    ),
    ProviderSpec(
        kind="dataMeta",
        granularity="workspace",
        include=("test_data/group-meta.yaml",),
        global_inputs=("group-meta.yaml",),
        provides=("data",),
    ),
    ProviderSpec(
        kind="junit",
        granularity="workspace",
        include=("**/junit.xml",),
        global_inputs=("junit.xml",),
        provides=("cases",),
    ),
    ProviderSpec(
        kind="git",
        granularity="workspace",
        include=(".git/HEAD", ".git/index", "tests/**", "test_data/**"),
        provides=("git",),
    ),
    ProviderSpec(
        kind="runs",
        granularity="workspace",
        include=("output/allure-results/**",),
        provides=("runs",),
        # 2：payload 增加步骤 / 前后置 / 附件内容 / 描述等字段（与 engine 侧
        # PROVIDER_VERSIONS["runs"] 保持一致）
        version=2,
    ),
)

PROVIDER_BY_KIND = {spec.kind: spec for spec in PROVIDERS}

ALL_KINDS: tuple[str, ...] = tuple(spec.kind for spec in PROVIDERS)
FILE_KINDS: frozenset[str] = frozenset(spec.kind for spec in PROVIDERS if spec.granularity == "file")
WORKSPACE_KINDS: frozenset[str] = frozenset(spec.kind for spec in PROVIDERS if spec.granularity == "workspace")

#: Kinds built on workspace open. Only the data page baseline is eager: it is
#: the first screen and needs ``dataMeta`` before the env filter is trustworthy.
#: ``cases`` / ``junit`` / ``git`` / ``runs`` are built on first request so a
#: slow pytest collection or Git scan cannot delay the data list.
BOOTSTRAP_KINDS: tuple[str, ...] = ("data", "dataMeta")


@dataclass(frozen=True)
class Unit:
    kind: str
    uri: str
    version: str
    inputs: tuple[str, ...]
    payload: dict[str, Any]
    warnings: tuple[dict[str, str], ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "uri": self.uri,
            "version": self.version,
            "inputs": list(self.inputs),
            "payload": self.payload,
            "warnings": list(self.warnings),
        }


class SemanticError(RuntimeError):
    """A provider/unit/cache failure with a frontend-facing code."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        stage: str = "semantic",
        detail: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.stage = stage
        self.detail = detail


__all__ = [
    "ALL_KINDS",
    "BOOTSTRAP_KINDS",
    "FILE_KINDS",
    "PROVIDER_BY_KIND",
    "PROVIDERS",
    "ProviderSpec",
    "RUNTIME_COMMAND",
    "SCHEMA_VERSION",
    "SemanticError",
    "Unit",
    "WORKSPACE_KINDS",
]
