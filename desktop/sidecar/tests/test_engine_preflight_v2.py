"""Runtime tool preflight for v2 manifests."""

from __future__ import annotations

import sys

from autotest_core.engines.manifest import parse_manifest
from autotest_core.engines.preflight import check_tools, failed_tools


def manifest(tool: dict) -> object:
    return parse_manifest(
        {
            "schemaVersion": 2,
            "id": "tool-engine",
            "kind": "project",
            "protocol": "2.1",
            "language": {"id": "python"},
            "runtime": {"kind": "python", "tools": [tool]},
        }
    )


def python_tool(min_version: str | None = None) -> dict:
    value = {"name": "python", "probe": [sys.executable, "--version"]}
    if min_version:
        value["minVersion"] = min_version
    return value


def test_available_tool_passes() -> None:
    checks = check_tools(manifest(python_tool("3.0")))
    assert len(checks) == 1
    assert checks[0].ok is True
    assert checks[0].version


def test_too_old_version_fails() -> None:
    checks = check_tools(manifest(python_tool("99.0")))
    assert checks[0].ok is False
    assert "99.0" in checks[0].message
    assert failed_tools(checks)


def test_missing_tool_fails() -> None:
    checks = check_tools(
        manifest({"name": "missing", "probe": ["definitely-not-a-real-tool-xyz"]})
    )
    assert checks[0].ok is False
    assert "缺少" in checks[0].message


def test_bad_probe_fails() -> None:
    checks = check_tools(
        manifest({"name": "python", "probe": [sys.executable, "--bad-flag-xyz"]})
    )
    assert checks[0].ok is False
