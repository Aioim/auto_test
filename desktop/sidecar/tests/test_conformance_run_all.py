"""CI entry point: all bundled conformance profiles pass."""

from __future__ import annotations

from conformance.run_all import run_all


def test_all_profiles_pass() -> None:
    assert run_all() == 0
