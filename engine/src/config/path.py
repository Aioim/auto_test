"""Engine package root and the project root it is running for.

``ENGINE_ROOT`` is the framework package that ships with the app: locales,
templates and code defaults live there. ``PROJECT_ROOT`` is the project whose
tests are running; the adapter sets ``AUTOTEST_PROJECT_ROOT`` so a packaged,
read-only engine can serve a project on any drive. Without the variable (engine's
own test suite) both roots are the same directory, which keeps this repo's
workflow unchanged.
"""

from __future__ import annotations

import os
from pathlib import Path

ENGINE_ROOT = Path(__file__).parent.parent.parent.resolve()
PROJECT_ROOT = Path(os.environ.get("AUTOTEST_PROJECT_ROOT") or ENGINE_ROOT).expanduser().resolve()
