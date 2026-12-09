"""Provider descriptor invariants.

The sidecar keeps an informational copy of each provider version. It must match
``engine/scripts/semantic/model.py::PROVIDER_VERSIONS`` so diagnostics never
report two different versions for the same provider.
"""

from __future__ import annotations

import unittest

from autotest_core.services.semantic.model import ALL_KINDS, PROVIDER_BY_KIND


class ProviderVersionTest(unittest.TestCase):
    def test_runs_provider_version_matches_engine(self) -> None:
        # engine 侧 ``PROVIDER_VERSIONS["runs"] == 2``（payload 增加步骤/附件等）
        self.assertEqual(PROVIDER_BY_KIND["runs"].version, 2)

    def test_every_kind_has_a_descriptor(self) -> None:
        self.assertEqual(set(PROVIDER_BY_KIND), set(ALL_KINDS))
        for kind, spec in PROVIDER_BY_KIND.items():
            self.assertEqual(spec.kind, kind)
            self.assertGreaterEqual(spec.version, 1)


if __name__ == "__main__":
    unittest.main()
