from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading
import unittest
from pathlib import Path

from autotest_core.errors import PROJECT_INVALID, PROJECT_NOT_FOUND, RpcError
from autotest_core.methods import build_registry

from .helpers import PYTHON, ROOT, make_context, make_engine, new_temp_dir


def invoke(context, method: str, params=None):
    return build_registry().invoke(method, context, params or {})


def git_available() -> bool:
    return shutil.which("git") is not None


class ProjectTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = new_temp_dir()
        self.context = make_context(self.tmp)

    def tearDown(self) -> None:
        self.context.close()

    def test_open_detects_engine(self) -> None:
        root = self.tmp / "demo"
        engine = make_engine(root)
        result = invoke(self.context, "project.open", {"path": str(root)})
        project = result["project"]
        self.assertEqual(result["schemaVersion"], 1)
        self.assertEqual(Path(project["root"]), root.resolve())
        self.assertEqual(Path(project["engineRoot"]), engine.resolve())
        self.assertTrue(project["healthy"])
        self.assertTrue(Path(project["python"]).exists())

    def test_open_missing_path(self) -> None:
        with self.assertRaises(RpcError) as raised:
            invoke(self.context, "project.open", {"path": str(self.tmp / "missing")})
        self.assertEqual(raised.exception.code, PROJECT_NOT_FOUND)
        self.assertEqual(raised.exception.data["code"], "E_PROJECT_NOT_FOUND")

    def test_open_file_is_invalid(self) -> None:
        path = self.tmp / "file.txt"
        path.write_text("x", encoding="utf-8")
        with self.assertRaises(RpcError) as raised:
            invoke(self.context, "project.open", {"path": str(path)})
        self.assertEqual(raised.exception.code, PROJECT_INVALID)

    def test_open_with_explicit_engine_root(self) -> None:
        root = self.tmp / "project"
        root.mkdir()
        engine = self.tmp / "custom-engine"
        make_engine(self.tmp, worker_script=False)
        # Move the engine next to (not inside) the project root.
        shutil.move(str(self.tmp / "engine"), str(engine))
        result = invoke(
            self.context,
            "project.open",
            {"path": str(root), "engineRoot": str(engine)},
        )
        self.assertEqual(Path(result["project"]["engineRoot"]), engine.resolve())

    def test_info_and_close(self) -> None:
        root = self.tmp / "demo"
        make_engine(root)
        invoke(self.context, "project.open", {"path": str(root)})
        info = invoke(self.context, "project.info")
        self.assertEqual(Path(info["project"]["root"]), root.resolve())
        invoke(self.context, "project.close")
        self.assertIsNone(invoke(self.context, "project.info")["project"])

    def test_validate_reports_engine_and_scripts(self) -> None:
        root = self.tmp / "demo"
        make_engine(root)
        invoke(self.context, "project.open", {"path": str(root)})
        result = invoke(self.context, "project.validate")
        self.assertTrue(result["valid"])
        names = {item["name"] for item in result["checks"]}
        self.assertIn("engine", names)
        self.assertIn("semanticWorker", names)
        self.assertIn("python", names)

    def test_recent_is_persisted(self) -> None:
        root = self.tmp / "demo"
        make_engine(root)
        invoke(self.context, "project.open", {"path": str(root)})
        recent = invoke(self.context, "project.recent")
        self.assertEqual(Path(recent["recent"][0]["path"]), root.resolve())
        self.assertEqual(Path(recent["current"]), root.resolve())

    def test_doctor(self) -> None:
        root = self.tmp / "demo"
        make_engine(root)
        invoke(self.context, "project.open", {"path": str(root)})
        result = invoke(self.context, "doctor")
        self.assertIn("checks", result)
        self.assertEqual(result["protocolVersion"], 2)
        self.assertTrue(any(item["name"] == "engine" for item in result["checks"]))

    def test_diagnose_redacts_secrets(self) -> None:
        import os

        os.environ["AUTOTEST_PASSWORD"] = "super-secret"
        try:
            result = invoke(self.context, "diagnose")
            self.assertEqual(result["environment"]["variables"]["AUTOTEST_PASSWORD"], "***")
        finally:
            os.environ.pop("AUTOTEST_PASSWORD", None)

    @unittest.skipUnless(git_available(), "git not installed")
    def test_git_status_on_real_repo(self) -> None:
        root = self.tmp / "repo"
        make_engine(root)
        subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
        subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "add", "."],
            cwd=root,
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [
                "git",
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.com",
                "commit",
                "-m",
                "init",
            ],
            cwd=root,
            check=True,
            capture_output=True,
        )
        (root / "engine" / "tests" / "test_ok.py").write_text(
            "def test_changed():\n    assert True\n",
            encoding="utf-8",
        )
        result = invoke(self.context, "project.open", {"path": str(root)})
        git = result["project"]["git"]
        self.assertTrue(git["available"])
        self.assertGreaterEqual(git["counts"]["modified"], 1)
        status = invoke(self.context, "git.status")
        self.assertTrue(status["available"])
        self.assertIn(status["branch"], ("master", "main"))

    @unittest.skipUnless(git_available(), "git not installed")
    def test_open_answers_while_stdin_pipe_stays_open(self) -> None:
        """The Tauri host keeps the sidecar's stdin open for the whole session.

        Regression: the RPC loop parks in ``readline`` on that pipe. A git child
        used to inherit it and wait on it, which wedged ``project.open`` forever
        and left the window on its loading skeleton. Tests that pipe requests
        through ``subprocess.run(input=...)`` close stdin and would hide this.
        """
        root = self.tmp / "repo"
        make_engine(root)
        subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)

        env = {
            **os.environ,
            "PYTHONPATH": str(ROOT),
            "PYTHONIOENCODING": "utf-8",
            "AUTOTEST_SIDECAR_STATE": str(self.tmp / "state.json"),
        }
        process = subprocess.Popen(
            [PYTHON, "-m", "autotest_core"],
            cwd=str(ROOT),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        assert process.stdin is not None and process.stdout is not None
        lines: queue.Queue[str] = queue.Queue()
        threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True).start()
        try:
            process.stdin.write(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "project.open",
                        "params": {"path": str(root), "save": False},
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            process.stdin.flush()
            # Deliberately keep stdin open: that is how the desktop host runs it.
            try:
                raw = lines.get(timeout=20)
            except queue.Empty:
                self.fail("project.open 在 20s 内没有返回：git 很可能继承了 sidecar 的 stdin 管道")
        finally:
            process.stdin.close()
            process.kill()
            process.wait(timeout=10)

        frame = json.loads(raw)
        self.assertEqual(frame.get("id"), 1)
        self.assertNotIn("error", frame)


if __name__ == "__main__":
    unittest.main()
