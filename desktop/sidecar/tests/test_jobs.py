from __future__ import annotations

import time
import unittest

from autotest_core.errors import (
    INVALID_PARAMS,
    RUN_BUSY,
    RUN_NOT_FOUND,
    RpcError,
)
from autotest_core.methods import build_registry
from autotest_core.services.engine import run_version
from autotest_core.services.project import open_project

from .helpers import make_context, make_engine, new_temp_dir

PYTEST_AVAILABLE = run_version([__import__("sys").executable, "-m", "pytest", "--version"])[0]


def invoke(context, method: str, params=None):
    return build_registry().invoke(method, context, params or {})


def wait_for_state(context, job_id: str, *, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = invoke(context, "run.status", {"jobId": job_id})
        if last["state"] != "running":
            return last
        time.sleep(0.05)
    raise AssertionError(f"job did not finish: {last}")


@unittest.skipUnless(PYTEST_AVAILABLE, "pytest is not available to the test interpreter")
class JobTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = new_temp_dir()
        self.context = make_context(self.tmp)
        self.root = self.tmp / "demo"
        make_engine(self.root)
        open_project(self.context, str(self.root))
        self.events: list[tuple[str, dict]] = []
        self.context.event_sink = lambda event_type, payload: self.events.append((event_type, payload))

    def tearDown(self) -> None:
        self.context.close()

    def test_run_success_emits_events(self) -> None:
        started = invoke(
            self.context,
            "run.start",
            {"targets": ["tests/test_ok.py"], "timeoutSec": 30},
        )
        job_id = started["jobId"]
        self.assertEqual(started["state"], "running")
        final = wait_for_state(self.context, job_id)
        self.assertEqual(final["state"], "succeeded")
        self.assertEqual(final["exitCode"], 0)
        self.assertGreaterEqual(len(final["logTail"]), 1)
        kinds = [kind for kind, _ in self.events]
        self.assertIn("run.started", kinds)
        self.assertIn("run.log", kinds)
        self.assertIn("run.finished", kinds)

    def test_invalid_target(self) -> None:
        with self.assertRaises(RpcError) as raised:
            invoke(self.context, "run.start", {"targets": ["../escape.py"]})
        self.assertEqual(raised.exception.code, INVALID_PARAMS)

    def test_missing_target(self) -> None:
        with self.assertRaises(RpcError) as raised:
            invoke(self.context, "run.start", {"targets": ["tests/nope.py"]})
        self.assertEqual(raised.exception.code, INVALID_PARAMS)

    def test_one_active_run(self) -> None:
        make_engine(
            self.root,
            test_files={"tests/test_slow.py": "import time\n\ndef test_slow():\n    time.sleep(3)\n"},
        )
        first = invoke(self.context, "run.start", {"targets": ["tests/test_slow.py"]})
        try:
            with self.assertRaises(RpcError) as raised:
                invoke(self.context, "run.start", {"targets": ["tests/test_ok.py"]})
            self.assertEqual(raised.exception.code, RUN_BUSY)
        finally:
            invoke(self.context, "run.cancel", {"jobId": first["jobId"]})
            wait_for_state(self.context, first["jobId"])

    def test_cancel(self) -> None:
        make_engine(
            self.root,
            test_files={"tests/test_slow.py": "import time\n\ndef test_slow():\n    time.sleep(10)\n"},
        )
        started = invoke(self.context, "run.start", {"targets": ["tests/test_slow.py"]})
        time.sleep(0.5)
        invoke(self.context, "run.cancel", {"jobId": started["jobId"]})
        final = wait_for_state(self.context, started["jobId"])
        self.assertIn(final["state"], ("canceled", "failed"))

    def test_status_unknown(self) -> None:
        with self.assertRaises(RpcError) as raised:
            invoke(self.context, "run.status", {"jobId": "nope"})
        self.assertEqual(raised.exception.code, RUN_NOT_FOUND)

    def test_list(self) -> None:
        started = invoke(self.context, "run.start", {"targets": ["tests/test_ok.py"]})
        wait_for_state(self.context, started["jobId"])
        result = invoke(self.context, "run.list", {"limit": 5})
        self.assertTrue(any(job["jobId"] == started["jobId"] for job in result["jobs"]))


if __name__ == "__main__":
    unittest.main()
