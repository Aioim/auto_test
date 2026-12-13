#!/usr/bin/env python3
"""Run every bundled conformance profile (CI entry point).

Exit code 0 only when all profiles pass. Kept dependency-free so CI can call it
before/after packaging the sidecar.
"""

from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):  # pragma: no cover - direct script execution
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from conformance.runner import load_profile, run_conformance

BASE = Path(__file__).resolve().parent
REPO = BASE.parents[2]
ENGINES = {
    "python": REPO / "engine" / "analyzer_v2",
    "go": REPO / "engine" / "analyzer_v2_go",
    "java": REPO / "engine" / "analyzer_v2_java",
}


def run_all() -> int:
    failed = 0
    for name, engine in ENGINES.items():
        profile = load_profile(BASE / "profiles" / f"{name}.json")
        report = run_conformance(
            [sys.executable, str(engine / "analyzer.py")],
            cwd=engine,
            project_root=profile["project"],
            roots=profile["roots"],
            validate_fixture=profile["validate"],
        )
        bad = [check for check in report.checks if not check.ok]
        print(f"[{'PASS' if report.ok else 'FAIL'}] {name} ({report.duration_ms} ms)")
        for check in bad:
            print(f"  - {check.name}: {check.detail}")
        if not report.ok:
            failed += 1
    return 0 if failed == 0 else 1


def main() -> int:
    return run_all()


if __name__ == "__main__":  # pragma: no cover - CLI
    raise SystemExit(main())
