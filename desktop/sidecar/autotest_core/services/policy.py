"""Build budgets shared by the sidecar services.

Kept in its own module so ``context``, ``providers`` and ``workspace`` can all
import it without a circular dependency.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

#: Per-domain hard budgets for one provider run. These bound a *single* engine
#: request; they are not a read deadline. Reads never wait for a build, so a
#: generous budget only decides when a stuck provider gets killed.
DEFAULT_BUILD_TIMEOUTS: dict[str, float] = {
    "data": 60.0,
    "cases": 300.0,
    "junit": 60.0,
    "git": 180.0,
    "runs": 300.0,
}
DEFAULT_BUILD_RETRIES = 2
DEFAULT_RETRY_BACKOFF: tuple[float, ...] = (0.5, 2.0, 5.0)


def _as_float(raw: str | None) -> float | None:
    """Parse an optional numeric env value; a typo must not break startup."""
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


@dataclass(frozen=True)
class BuildPolicy:
    """How long one provider may run, and how often a transient failure retries.

    Domains are independent: a slow ``cases`` collection or ``runs`` aggregation
    can never consume the ``data`` budget. Overrides come from the environment
    so a user with a very large project can raise a budget without a rebuild:

    * ``AUTOTEST_BUILD_TIMEOUTS="data=20,cases=600"`` (per domain)
    * ``AUTOTEST_SNAPSHOT_TIMEOUT=120`` (every domain at once)
    * ``AUTOTEST_BUILD_RETRIES=2``
    * ``AUTOTEST_BUILD_RETRY_BACKOFF="0.5,2,5"``
    """

    timeouts: Mapping[str, float] = field(default_factory=lambda: dict(DEFAULT_BUILD_TIMEOUTS))
    retries: int = DEFAULT_BUILD_RETRIES
    backoff: tuple[float, ...] = DEFAULT_RETRY_BACKOFF

    def timeout_for(self, domain: str) -> float:
        return float(self.timeouts.get(domain) or DEFAULT_BUILD_TIMEOUTS.get(domain, 60.0))

    def backoff_for(self, attempt: int) -> float:
        if not self.backoff:
            return 0.0
        index = max(0, min(attempt - 1, len(self.backoff) - 1))
        return float(self.backoff[index])

    def override_all(self, timeout: float) -> BuildPolicy:
        return BuildPolicy(
            timeouts={domain: float(timeout) for domain in self.timeouts},
            retries=self.retries,
            backoff=self.backoff,
        )

    def describe(self) -> dict[str, Any]:
        return {
            "timeouts": {domain: self.timeout_for(domain) for domain in sorted(self.timeouts)},
            "retries": self.retries,
            "backoff": list(self.backoff),
        }

    @classmethod
    def from_env(cls, *, all_timeout: float | None = None) -> BuildPolicy:
        timeouts = dict(DEFAULT_BUILD_TIMEOUTS)
        raw_all = _as_float(os.environ.get("AUTOTEST_SNAPSHOT_TIMEOUT"))
        if all_timeout is not None:
            for domain in timeouts:
                timeouts[domain] = float(all_timeout)
        elif raw_all is not None:
            for domain in timeouts:
                timeouts[domain] = raw_all
        for item in os.environ.get("AUTOTEST_BUILD_TIMEOUTS", "").split(","):
            name, _, raw = item.partition("=")
            name = name.strip()
            value = _as_float(raw)
            if not name or name not in timeouts or value is None:
                continue
            timeouts[name] = max(0.5, value)
        raw_retries = _as_float(os.environ.get("AUTOTEST_BUILD_RETRIES"))
        retries = max(0, int(raw_retries)) if raw_retries is not None else DEFAULT_BUILD_RETRIES
        parsed: list[float] = []
        for item in os.environ.get("AUTOTEST_BUILD_RETRY_BACKOFF", "").split(","):
            value = _as_float(item)
            if value is not None:
                parsed.append(max(0.0, value))
        backoff = tuple(parsed) if parsed else DEFAULT_RETRY_BACKOFF
        return cls(timeouts=timeouts, retries=retries, backoff=backoff)


__all__ = [
    "BuildPolicy",
    "DEFAULT_BUILD_RETRIES",
    "DEFAULT_BUILD_TIMEOUTS",
    "DEFAULT_RETRY_BACKOFF",
]
