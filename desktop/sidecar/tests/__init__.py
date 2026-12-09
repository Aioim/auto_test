"""Test package bootstrap.

Sidecar tests live next to the package so they can be run with either
``python -m unittest discover -s tests -t .`` or pytest from
``desktop/sidecar``.

Temporary files are redirected into the repository's ``.tmp/`` directory:
the harness temp directory is readable but does not allow creating nested
directories in this environment, and the workspace is writable.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# In-process tests intentionally trigger exceptions; keep the tracebacks out
# of unittest output. CLI subprocess tests configure their own logger.
import logging  # noqa: E402

logging.getLogger("autotest_core").setLevel(logging.CRITICAL)

_REPO_ROOT = ROOT.parents[1]
TEST_TMP = _REPO_ROOT / ".tmp" / "sidecar-tests"
TEST_TMP.mkdir(parents=True, exist_ok=True)
for _name in ("TMP", "TEMP", "TMPDIR"):
    os.environ[_name] = str(TEST_TMP)
tempfile.tempdir = str(TEST_TMP)
