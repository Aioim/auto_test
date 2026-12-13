"""Method registration.

Each module owns one method group and exposes ``register(registry)``. Import
order is the order shown by ``--list-methods``; the table itself is sorted by
name so clients get stable output.
"""

from __future__ import annotations

from ..registry import Registry
from . import cases, engine, fs, git, project, run, system, watch, workspace


def register_all(registry: Registry) -> Registry:
    for module in (system, project, engine, fs, watch, workspace, cases, git, run):
        module.register(registry)
    return registry


def build_registry() -> Registry:
    return register_all(Registry())


__all__ = ["build_registry", "register_all"]
