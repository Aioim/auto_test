"""``python -m autotest_core`` entrypoint.

The absolute import (instead of ``from .app``) keeps this file usable as a
PyInstaller script entry too, where the file is executed without a package
context; the small sys.path shim covers running the file directly during
debugging.
"""

from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from autotest_core.app import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
