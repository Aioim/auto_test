"""Per-file semantic providers used by the desktop sidecar.

The sidecar owns the file service, the watcher and the unit cache; this package
only turns one file (or the whole workspace) into a typed semantic unit. Keeping
the parsing here means the sidecar stays standard-library only while pytest,
PyYAML and the Git CLI keep running in the engine virtualenv.

Provider kinds:

* ``cases``   — one unit per ``tests/**/test_*.py`` file;
* ``data``    — one unit per ``test_data/test_cases/**/*.yaml`` file;
* ``dataMeta`` — the shared ``test_data/group-meta.yaml``;
* ``junit``   — the latest pytest XML report (feeds ``lastRun``);
* ``git``     — one workspace unit with the per-file Git state;
* ``runs``    — one workspace unit with the Allure run aggregation.

Units are immutable snapshots. Their ``version`` is a content hash (timestamps
excluded) and their ``inputs`` list the files that can invalidate them.
"""

from __future__ import annotations

from .model import PROVIDER_VERSIONS, SCHEMA_VERSION, Unit, make_unit, warning

__all__ = [
    "PROVIDER_VERSIONS",
    "SCHEMA_VERSION",
    "Unit",
    "make_unit",
    "warning",
]
