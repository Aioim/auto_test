"""Engine-side host modules: manifest parsing, registry, trust and preflight.

The v2 engine boundary lives here: nothing in this package spawns the engine by
itself, and the sidecar carries no second (v1) engine stack.
"""

from __future__ import annotations

from .manifest import (
    CAPABILITIES,
    MANIFEST_FILE,
    SCHEMA_VERSION,
    EngineManifest,
    ManifestError,
    load_manifest,
    load_manifest_text,
    parse_manifest,
)

__all__ = [
    "CAPABILITIES",
    "MANIFEST_FILE",
    "SCHEMA_VERSION",
    "EngineManifest",
    "ManifestError",
    "load_manifest",
    "load_manifest_text",
    "parse_manifest",
]
