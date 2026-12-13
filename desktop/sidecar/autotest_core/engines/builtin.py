"""The bundled pytest engine: identity and auto-trust.

The product supports pytest only, so the engine is **app code, not a
user-supplied package**. A pytest project needs no ``autotest.engine.yaml`` of
its own: the opener recognises the project and binds this engine by id.

Seed policy (unchanged from the app start-up path):

* the bundled directory is the source of truth; an app upgrade or a moved
  checkout replaces the stale path;
* an entry the user installed under the same id is left alone -- it owns that
  id, and the opener must not silently switch it to our copy;
* trust is re-signed only for records this app wrote for exactly this
  directory (``by == "bundled"``), so a user's own trust decision is kept.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .manifest import ManifestError, load_manifest
from .registry import builtin_root

if TYPE_CHECKING:  # pragma: no cover - typing only
    from ..context import Context

__all__ = ["BUILTIN_PYTEST_ID", "ensure_bundled"]

#: The only engine id the single-framework product binds automatically.
BUILTIN_PYTEST_ID = "builtin-pytest"


def ensure_bundled(context: Context) -> Any | None:
    """Register and trust the bundled engine, returning its manifest.

    Idempotent and safe to call on every project open: the registry write only
    happens when the entry is missing or points at a stale bundled path, and
    the trust record is re-signed only when it is not already valid.
    """
    root = builtin_root()
    if root is None:
        return None
    try:
        manifest = load_manifest(root)
    except ManifestError:
        return None
    existing = context.registry_v2.find(manifest.id)
    if existing is not None and existing.root.resolve() != root.resolve():
        # A user-installed engine with the same id wins; do not hijack it.
        return None
    if existing is None:
        context.registry_v2.register(manifest)
    records = context.trust_v2.describe().get("installed") or {}
    record = records.get(manifest.id)
    own_record = record is None or (
        record.get("by") == "bundled"
        and os.path.normcase(str(record.get("root") or ""))
        == os.path.normcase(str(root))
    )
    if own_record and not context.trust_v2.check(manifest, scope="installed").ok:
        context.trust_v2.trust(manifest, by="bundled")
    return manifest
