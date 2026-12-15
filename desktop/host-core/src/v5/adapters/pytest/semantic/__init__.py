"""Per-file semantic providers behind the built-in pytest adapter.

The adapter (``scripts/adapter_v2.py``) turns one file (or the whole
workspace) into typed semantic units for the v2 analyzer protocol. Keeping
the parsing here lets the host stay language-agnostic while pytest and PyYAML
keep running in the engine virtualenv.

Provider kinds:

* ``cases``   — one unit per test file (pytest collection + AST bindings);
* ``data``    — one unit per YAML data file (groups and rows);
* ``dataMeta`` — the shared ``group-meta.yaml`` (desc / sources).

Units are immutable snapshots. Their ``version`` is a content hash (timestamps
excluded) and their ``inputs`` list the files that can invalidate them.
"""

from __future__ import annotations

from .model import PROVIDER_VERSIONS, Unit, make_unit, warning

__all__ = [
    "PROVIDER_VERSIONS",
    "Unit",
    "make_unit",
    "warning",
]
