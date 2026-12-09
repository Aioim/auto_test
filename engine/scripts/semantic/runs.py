"""Run-center semantic provider.

The aggregation itself lives in :mod:`scripts.export_run_index` (the run center
is an established feature with step/fixture/attachment extraction). This module
only wraps it as a workspace unit so the sidecar can cache and version it. Keep
one implementation: importing the exporter avoids the two aggregators drifting.
"""

from __future__ import annotations

from pathlib import Path

from scripts import export_run_index as runs_mod

from .model import Unit, make_unit

DEFAULT_RESULTS_DIR = "output/allure-results"
DEFAULT_GAP_SECONDS = runs_mod.DEFAULT_GAP_SECONDS
DEFAULT_MAX_RUNS = runs_mod.DEFAULT_MAX_RUNS

build_index = runs_mod.build_index
group_runs = runs_mod.group_runs
read_results = runs_mod.read_results


def compute(
    engine_root: Path,
    repo_root: Path,
    *,
    gap_seconds: int = DEFAULT_GAP_SECONDS,
    max_runs: int = DEFAULT_MAX_RUNS,
) -> Unit:
    """Build the ``$runs`` workspace unit."""
    results_dir = engine_root / DEFAULT_RESULTS_DIR
    payload = build_index(
        results_dir,
        repo_root=repo_root,
        gap_seconds=max(1, gap_seconds),
        max_runs=max(1, max_runs),
    )
    try:
        relative = results_dir.resolve().relative_to(engine_root.resolve()).as_posix()
    except ValueError:
        relative = results_dir.as_posix()
    return make_unit("runs", "$runs", payload, inputs=[relative])


__all__ = [
    "DEFAULT_GAP_SECONDS",
    "DEFAULT_MAX_RUNS",
    "DEFAULT_RESULTS_DIR",
    "build_index",
    "compute",
    "group_runs",
    "read_results",
]
