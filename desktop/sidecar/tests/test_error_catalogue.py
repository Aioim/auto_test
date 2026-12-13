"""The ``E_*`` catalogue must match what the sidecar actually emits.

``ERROR_CODES`` is the shared vocabulary the frontend switches on; a code that
is emitted but not listed (or the retired ``E_NOT_READY`` polling signal) is a
contract bug, not a style issue.
"""

from __future__ import annotations

import re
from pathlib import Path

from autotest_core.errors import ERROR_CODES

SOURCE_ROOT = Path(__file__).resolve().parents[1] / "autotest_core"
_LITERAL = re.compile(r'"(E_[A-Z0-9_]+)"')


def emitted_codes() -> set[str]:
    codes: set[str] = set()
    for path in SOURCE_ROOT.rglob("*.py"):
        codes.update(_LITERAL.findall(path.read_text(encoding="utf-8")))
    return codes


def test_every_emitted_code_is_catalogued() -> None:
    missing = sorted(emitted_codes() - set(ERROR_CODES))
    assert missing == [], f"未登记的 data.code: {missing}"


def test_retired_not_ready_signal_is_gone() -> None:
    assert "E_NOT_READY" not in emitted_codes()
    assert "E_NOT_READY" not in ERROR_CODES
