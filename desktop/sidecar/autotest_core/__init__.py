"""AutoTest Desktop sidecar.

This package is the desktop-specific JSON-RPC 2.0 entrypoint. The data
engine itself (YAML scanning, pytest collection, Git, DB adapters) lives in
``engine/`` at the repository root and is invoked from here instead of being
copied into the desktop tree.

Protocol: NDJSON (one JSON value per line) over stdin/stdout. stdout carries
protocol frames only; diagnostics go to stderr.
"""

from __future__ import annotations

__version__ = "0.2.0"

#: Version of the JSON-RPC contract exposed by this sidecar. Bumped when a
#: method is removed or its result shape changes incompatibly.
PROTOCOL_VERSION = 2

#: Name used in logging and in ``ping`` responses.
APP_NAME = "autotest-core"

__all__ = ["APP_NAME", "PROTOCOL_VERSION", "__version__"]
