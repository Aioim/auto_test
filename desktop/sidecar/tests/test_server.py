from __future__ import annotations

import io
import json
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from autotest_core.app import _read_stdin_line
from autotest_core.protocol import OVERLONG_LINE

from .helpers import PYTHON, ROOT, new_temp_dir, parse_stdout, response_for, run_cli


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.state = new_temp_dir() / "state.json"

    def tearDown(self) -> None:
        pass

    def test_version(self) -> None:
        completed = run_cli(["--version"], state=self.state)
        self.assertEqual(completed.returncode, 0)
        self.assertIn("autotest-core", completed.stdout)
        self.assertIn("protocol 1", completed.stdout)

    def test_script_entrypoint(self) -> None:
        """PyInstaller executes the file directly, without package context."""
        completed = subprocess.run(
            [PYTHON, str(ROOT / "autotest_core" / "__main__.py"), "--version"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("autotest-core", completed.stdout)

    def test_list_methods(self) -> None:
        completed = run_cli(["--list-methods"], state=self.state)
        self.assertEqual(completed.returncode, 0)
        methods = json.loads(completed.stdout)
        names = {method["name"] for method in methods}
        self.assertTrue(
            {
                "ping",
                "project.open",
                "project.config.set",
                "project.roots",
                "project.scan",
                "project.paths",
                "engine.list",
                "engine.register",
                "engine.trust",
                "workspace.open",
                "workspace.get",
                "fs.readText",
                "run.start",
            }
            <= names
        )

    def test_call_once(self) -> None:
        completed = run_cli(["--call", "ping"], state=self.state)
        self.assertEqual(completed.returncode, 0)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["result"]["protocolVersion"], 1)
        self.assertIn("appData", payload["result"])

    def test_call_unknown_method(self) -> None:
        completed = run_cli(["--call", "nope"], state=self.state)
        self.assertEqual(completed.returncode, 1)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["error"]["code"], -32601)


class StdioServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.state = new_temp_dir() / "state.json"

    def tearDown(self) -> None:
        pass

    def test_end_to_end_frames(self) -> None:
        lines = [
            '{"jsonrpc":"2.0","id":1,"method":"ping"}',
            '{"jsonrpc":"2.0","method":"ping"}',
            '[{"jsonrpc":"2.0","id":2,"method":"ping"},{"jsonrpc":"2.0","method":"ping"}]',
            "{not json",
            '{"jsonrpc":"2.0","id":3,"method":"shutdown"}',
        ]
        completed = run_cli([], input_lines=lines, state=self.state)
        self.assertEqual(completed.returncode, 0)
        frames = parse_stdout(completed)
        # Every stdout line must be a protocol frame; logs stay on stderr.
        self.assertTrue(
            all(
                (isinstance(frame, dict) and frame.get("jsonrpc") == "2.0") or isinstance(frame, list)
                for frame in frames
            )
        )

        ping = response_for(frames, 1)
        self.assertEqual(ping["result"]["app"], "autotest-core")
        batch = next(frame for frame in frames if isinstance(frame, list))
        self.assertEqual(len(batch), 1)
        self.assertEqual(batch[0]["id"], 2)
        parse_error = next(
            frame for frame in frames if isinstance(frame, dict) and frame.get("id") is None and "error" in frame
        )
        self.assertEqual(parse_error["error"]["code"], -32700)
        shutdown = response_for(frames, 3)
        self.assertTrue(shutdown["result"]["ok"])
        self.assertIn("sidecar ready", completed.stderr)

    def test_stdout_is_pure_ndjson(self) -> None:
        completed = run_cli(
            [],
            input_lines=[
                '{"jsonrpc":"2.0","id":1,"method":"doctor"}',
                '{"jsonrpc":"2.0","id":2,"method":"shutdown"}',
            ],
            state=self.state,
            timeout=60,
        )
        self.assertEqual(completed.returncode, 0)
        for line in completed.stdout.splitlines():
            self.assertIsInstance(json.loads(line), (dict, list))

    def test_overlong_line_is_rejected_with_a_protocol_error(self) -> None:
        fake_stdin = SimpleNamespace(buffer=io.BytesIO(b"01234567890\n"))
        with (
            patch.object(sys, "stdin", fake_stdin),
            patch("autotest_core.app.MAX_LINE_BYTES", 10),
        ):
            self.assertEqual(_read_stdin_line(), OVERLONG_LINE)

    def test_invalid_json_only_line(self) -> None:
        completed = run_cli(
            [],
            input_lines=["not-json", '{"jsonrpc":"2.0","id":1,"method":"shutdown"}'],
            state=self.state,
        )
        frames = parse_stdout(completed)
        self.assertTrue(any(frame.get("error", {}).get("code") == -32700 for frame in frames))


if __name__ == "__main__":
    unittest.main()
