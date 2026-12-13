"""Engine trust v2: installed strict records vs project session scope."""

from __future__ import annotations

import hashlib
import json

from autotest_core.engines.manifest import load_manifest
from autotest_core.engines.trust import EngineTrustV2

from tests.helpers import new_temp_dir

MANIFEST = """
schemaVersion: 2
id: "trust-engine"
kind: "installed"
protocol: "2.1"
language: { id: "go", extensions: [".go"] }
runtime: { kind: "go" }
analysis:
  adapter: { command: ["run.sh"] }
  provides: ["cases"]
"""


def make_engine(manifest: str = MANIFEST, *, script: str = "echo hi") -> object:
    root = new_temp_dir() / "engine"
    root.mkdir()
    (root / "run.sh").write_text(script, encoding="utf-8")
    (root / "autotest.engine.yaml").write_text(manifest, encoding="utf-8")
    return load_manifest(root)


def test_installed_untrusted_then_trusted() -> None:
    manifest = make_engine()
    store = EngineTrustV2(new_temp_dir())
    assert store.check(manifest).ok is False
    trusted = store.trust(manifest)
    assert trusted.ok is True
    assert store.check(manifest).ok is True
    assert store.describe()["installed"]


def test_installed_manifest_change_revokes() -> None:
    manifest = make_engine()
    store = EngineTrustV2(new_temp_dir())
    store.trust(manifest)
    manifest.path.write_text(MANIFEST + '\n# changed\n', encoding="utf-8")
    reloaded = load_manifest(manifest.root)
    state = store.check(reloaded)
    assert state.ok is False
    assert any("清单" in reason for reason in state.reasons)


def test_installed_adapter_change_revokes() -> None:
    manifest = make_engine()
    store = EngineTrustV2(new_temp_dir())
    store.trust(manifest)
    (manifest.root / "run.sh").write_text("echo changed", encoding="utf-8")
    state = store.check(manifest)
    assert state.ok is False
    assert any("入口" in reason for reason in state.reasons)


def test_installed_root_mismatch_revokes() -> None:
    manifest = make_engine()
    store = EngineTrustV2(new_temp_dir())
    store.trust(manifest)
    moved = make_engine(script="other")
    state = store.check(moved)
    assert state.ok is False


def test_integrity_file_is_enforced() -> None:
    manifest = make_engine()
    files = {"bin/tool.txt": "payload"}
    (manifest.root / "bin").mkdir()
    (manifest.root / "bin" / "tool.txt").write_text(files["bin/tool.txt"], encoding="utf-8")
    digest = hashlib.sha256(files["bin/tool.txt"].encode()).hexdigest()
    (manifest.root / "SHA256SUMS").write_text(
        f"{digest}  bin/tool.txt\n", encoding="utf-8"
    )
    manifest.path.write_text(
        MANIFEST.replace(
            'analysis:', 'integrity: { files: "SHA256SUMS" }\nanalysis:'
        ),
        encoding="utf-8",
    )
    reloaded = load_manifest(manifest.root)
    store = EngineTrustV2(new_temp_dir())
    assert store.trust(reloaded).ok is True
    assert store.check(reloaded).ok is True
    (manifest.root / "bin" / "tool.txt").write_text("tampered", encoding="utf-8")
    state = store.check(reloaded)
    assert state.ok is False
    assert any("完整性" in reason for reason in state.reasons)


def test_project_scope_is_session_scoped() -> None:
    manifest = make_engine()
    app_data = new_temp_dir()
    store = EngineTrustV2(app_data)
    assert store.check(manifest, scope="project").ok is False
    store.trust(manifest, scope="project")
    assert store.check(manifest, scope="project").ok is True

    (manifest.root / "run.sh").write_text("echo changed", encoding="utf-8")
    state = store.check(manifest, scope="project")
    assert state.ok is True
    assert state.changed is True

    restarted = EngineTrustV2(app_data)
    assert restarted.check(manifest, scope="project").ok is False


def test_project_root_mismatch_is_rejected() -> None:
    manifest = make_engine()
    store = EngineTrustV2(new_temp_dir())
    store.trust(manifest, scope="project")
    other = make_engine()
    assert store.check(other, scope="project").ok is False


def test_corrupt_store_is_treated_as_empty() -> None:
    app_data = new_temp_dir()
    (app_data / "trust-v2.json").write_text("{not json", encoding="utf-8")
    manifest = make_engine()
    store = EngineTrustV2(app_data)
    assert store.check(manifest).ok is False
    store.trust(manifest)
    assert store.check(manifest).ok is True
    assert json.loads((app_data / "trust-v2.json").read_text(encoding="utf-8"))["schemaVersion"] == 2
