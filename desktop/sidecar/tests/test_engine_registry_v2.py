"""Engine registry v2 + project resolution from installed packages."""

from __future__ import annotations

import sys
from pathlib import Path

from autotest_core.engines.manifest import load_manifest
from autotest_core.engines.registry import RegistryV2
from autotest_core.methods import build_registry
from autotest_core.services.project import open_project

from tests.helpers import make_context, new_temp_dir, write_project_file

MANIFEST = """
schemaVersion: 2
id: "installed-engine"
version: "1.0.0"
kind: "installed"
protocol: "2.1"
language: { id: "python", extensions: [".py"] }
runtime: { kind: "python" }
analysis:
  adapter: { command: ["__PYTHON__", "analyzer.py"] }
  provides: ["cases"]
"""


def make_engine() -> Path:
    root = new_temp_dir() / "engine"
    root.mkdir()
    (root / "analyzer.py").write_text("print('x')", encoding="utf-8")
    (root / "autotest.engine.yaml").write_text(
        MANIFEST.replace("__PYTHON__", sys.executable.replace("\\", "/")),
        encoding="utf-8",
    )
    return root


def test_registry_round_trip() -> None:
    root = make_engine()
    manifest = load_manifest(root)
    registry = RegistryV2(new_temp_dir())
    entry = registry.register(manifest)
    assert entry.id == "installed-engine"
    assert registry.find("installed-engine") is not None
    assert registry.load("installed-engine").id == "installed-engine"
    registry.set_enabled("installed-engine", False)
    assert registry.load("installed-engine") is None
    registry.set_enabled("installed-engine", True)
    assert registry.unregister("installed-engine") is True
    assert registry.find("installed-engine") is None


def test_project_resolves_registered_engine() -> None:
    engine_root = make_engine()
    context = make_context(new_temp_dir())
    manifest = load_manifest(engine_root)
    context.registry_v2.register(manifest)

    project = new_temp_dir() / "project"
    project.mkdir()
    (project / "tests").mkdir()
    write_project_file(
        project,
        'schemaVersion: 2\nengine: { id: "installed-engine" }\n'
        'roots: [{ id: "cases", kind: "testCase", path: "tests" }]\n',
    )
    opened = open_project(context, str(project))
    assert opened.v2 is not None
    assert context.workspace_v2.manifest is not None
    assert context.workspace_v2.manifest.id == "installed-engine"
    assert context.workspace_v2.available["cases"] is True
    context.close()


def test_engine_register_rpc_accepts_v2_manifest() -> None:
    engine_root = make_engine()
    context = make_context(new_temp_dir())
    registry = build_registry()
    result = registry.invoke(
        "engine.register", context, {"root": str(engine_root)}
    )
    assert result["schemaVersion"] == 2
    assert result["engine"]["id"] == "installed-engine"
    assert context.registry_v2.find("installed-engine") is not None

    listing = registry.invoke("engine.list", context, {})
    assert listing["schemaVersion"] == 2
    assert listing["engines"][0]["id"] == "installed-engine"
    assert listing["engines"][0]["state"] == "attention"

    info = registry.invoke(
        "engine.info", context, {"engineId": "installed-engine"}
    )
    assert info["engine"]["id"] == "installed-engine"

    disabled = registry.invoke(
        "engine.enable",
        context,
        {"engineId": "installed-engine", "enabled": False},
    )
    assert disabled["schemaVersion"] == 2
    assert disabled["engine"]["enabled"] is False
    assert registry.invoke("engine.list", context, {})["engines"][0]["state"] == "disabled"

    removed = registry.invoke(
        "engine.unregister", context, {"engineId": "installed-engine"}
    )
    assert removed["ok"] is True
    assert context.registry_v2.find("installed-engine") is None
    context.close()


def test_disabled_registered_engine_opens_without_engine() -> None:
    engine_root = make_engine()
    context = make_context(new_temp_dir())
    context.registry_v2.register(load_manifest(engine_root))
    context.registry_v2.set_enabled("installed-engine", False)
    project = new_temp_dir() / "project"
    project.mkdir()
    (project / "tests").mkdir()
    write_project_file(
        project,
        'schemaVersion: 2\nengine: { id: "installed-engine" }\n'
        'roots: [{ id: "cases", kind: "testCase", path: "tests" }]\n',
    )
    open_project(context, str(project))
    assert context.workspace_v2.manifest is None
    assert context.workspace_v2.available["cases"] is False
    context.close()
