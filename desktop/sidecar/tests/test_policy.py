"""BuildPolicy: per-domain budgets, retries and environment overrides."""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from autotest_core.services.policy import (
    DEFAULT_BUILD_RETRIES,
    DEFAULT_BUILD_TIMEOUTS,
    BuildPolicy,
)


class BuildPolicyTests(unittest.TestCase):
    def test_defaults_are_per_domain(self) -> None:
        policy = BuildPolicy()
        self.assertEqual(policy.timeout_for("data"), DEFAULT_BUILD_TIMEOUTS["data"])
        self.assertEqual(policy.timeout_for("cases"), DEFAULT_BUILD_TIMEOUTS["cases"])
        self.assertEqual(policy.retries, DEFAULT_BUILD_RETRIES)
        # An unknown domain must not explode: it gets the conservative default.
        self.assertGreater(policy.timeout_for("unknown"), 0)

    def test_snapshot_timeout_overrides_every_domain(self) -> None:
        with patch.dict(os.environ, {"AUTOTEST_SNAPSHOT_TIMEOUT": "120"}, clear=False):
            policy = BuildPolicy.from_env()
        for domain in DEFAULT_BUILD_TIMEOUTS:
            self.assertEqual(policy.timeout_for(domain), 120.0)

    def test_per_domain_override_wins(self) -> None:
        env = {
            "AUTOTEST_SNAPSHOT_TIMEOUT": "120",
            "AUTOTEST_BUILD_TIMEOUTS": "data=20, cases=600,bogus=1",
        }
        with patch.dict(os.environ, env, clear=False):
            policy = BuildPolicy.from_env()
        self.assertEqual(policy.timeout_for("data"), 20.0)
        self.assertEqual(policy.timeout_for("cases"), 600.0)
        # Unknown domains are ignored, the snapshot override still applies.
        self.assertEqual(policy.timeout_for("git"), 120.0)

    def test_retries_and_backoff(self) -> None:
        env = {"AUTOTEST_BUILD_RETRIES": "4", "AUTOTEST_BUILD_RETRY_BACKOFF": "0.1,0.3"}
        with patch.dict(os.environ, env, clear=False):
            policy = BuildPolicy.from_env()
        self.assertEqual(policy.retries, 4)
        self.assertEqual(policy.backoff, (0.1, 0.3))
        # A backoff list shorter than the attempt count clamps to the last value.
        self.assertEqual(policy.backoff_for(1), 0.1)
        self.assertEqual(policy.backoff_for(9), 0.3)

    def test_invalid_values_fall_back(self) -> None:
        env = {
            "AUTOTEST_SNAPSHOT_TIMEOUT": "nope",
            "AUTOTEST_BUILD_TIMEOUTS": "data=nope",
            "AUTOTEST_BUILD_RETRIES": "x",
            "AUTOTEST_BUILD_RETRY_BACKOFF": "x,y",
        }
        with patch.dict(os.environ, env, clear=False):
            policy = BuildPolicy.from_env()
        self.assertEqual(policy.timeout_for("data"), DEFAULT_BUILD_TIMEOUTS["data"])
        self.assertEqual(policy.retries, DEFAULT_BUILD_RETRIES)
        self.assertTrue(policy.backoff)

    def test_override_all_keeps_other_fields(self) -> None:
        policy = BuildPolicy(retries=1, backoff=(0.2,)).override_all(5)
        self.assertEqual(policy.timeout_for("runs"), 5.0)
        self.assertEqual(policy.retries, 1)
        self.assertEqual(policy.backoff, (0.2,))


if __name__ == "__main__":
    unittest.main()
