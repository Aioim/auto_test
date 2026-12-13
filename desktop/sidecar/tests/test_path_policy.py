"""PathPolicy: the single read/write boundary for project roots."""

from __future__ import annotations

import os
import unittest

from autotest_core.path_policy import PathError, PathPolicy
from autotest_core.project import ProjectRootV2

from .helpers import new_temp_dir


class PathPolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = new_temp_dir()
        self.project = self.tmp / "project"
        for name in ("tests", "test_data", "src"):
            (self.project / name).mkdir(parents=True, exist_ok=True)
        self.engine = self.tmp / "engine"
        (self.engine / "scripts").mkdir(parents=True, exist_ok=True)
        (self.engine / "scripts" / "adapter.py").write_text("x\n", encoding="utf-8")
        self.policy = PathPolicy.build(
            self.project,
            engine_root=self.engine,
            project_roots=[
                ProjectRootV2(id="cases", kind="testCase", path="tests"),
                ProjectRootV2(id="data", kind="testData", path="test_data"),
                ProjectRootV2(id="code", kind="code", path="src"),
            ],
            authoring_kinds={"testCase", "testData"},
        )

    def _assert_code(self, code: str, callable_) -> None:  # noqa: ANN001
        with self.assertRaises(PathError) as raised:
            callable_()
        self.assertEqual(raised.exception.code, code, str(raised.exception))

    def test_project_relative_resolution(self) -> None:
        resolved = self.policy.resolve(None, "tests/api/test_a.py")
        self.assertEqual(resolved.root_id, "cases")
        self.assertEqual(resolved.relative, "api/test_a.py")
        self.assertEqual(
            self.policy.project_relative("cases", resolved.relative),
            "tests/api/test_a.py",
        )
        self.assertEqual(self.policy.root_kind("cases"), "testCase")

    def test_longest_prefix_wins(self) -> None:
        policy = PathPolicy.build(
            self.project,
            engine_root=self.engine,
            project_roots=[
                ProjectRootV2(id="all", kind="code", path="."),
                ProjectRootV2(id="cases", kind="testCase", path="tests"),
            ],
            authoring_kinds=set(),
        )
        self.assertEqual(policy.resolve(None, "tests/x.py").root_id, "cases")
        self.assertEqual(policy.resolve(None, "src/x.py").root_id, "all")

    def test_explicit_root_id_uses_root_relative_paths(self) -> None:
        resolved = self.policy.resolve("cases", "api/test_a.py")
        self.assertEqual(resolved.relative, "api/test_a.py")
        self.assertEqual(resolved.kind, "testCase")

    def test_escapes_are_rejected(self) -> None:
        self._assert_code("E_OUTSIDE_ROOT", lambda: self.policy.resolve(None, "../x"))
        self._assert_code(
            "E_OUTSIDE_ROOT", lambda: self.policy.resolve("cases", "../x")
        )
        self._assert_code(
            "E_OUTSIDE_ROOT", lambda: self.policy.resolve(None, "C:/Windows/x")
        )
        self._assert_code(
            "E_OUTSIDE_ROOT", lambda: self.policy.resolve(None, "/etc/passwd")
        )
        self._assert_code(
            "E_INVALID_PATH", lambda: self.policy.resolve(None, "tests/bad\x00name")
        )
        self._assert_code("E_INVALID_PATH", lambda: self.policy.resolve("nope", "x"))

    def test_unknown_project_path_falls_back_to_engine(self) -> None:
        resolved = self.policy.resolve(None, "scripts/adapter.py")
        self.assertEqual(resolved.root_id, "engine")
        self.assertEqual(resolved.origin, "engine")

    def test_unreachable_path_is_outside_root(self) -> None:
        policy = PathPolicy.build(
            self.project,
            engine_root=None,
            project_roots=[ProjectRootV2(id="cases", kind="testCase", path="tests")],
            authoring_kinds={"testCase"},
        )
        with self.assertRaises(PathError) as raised:
            policy.resolve(None, "src/x.py")
        self.assertEqual(raised.exception.code, "E_OUTSIDE_ROOT")

    def test_writes_are_limited_to_authoring_roots(self) -> None:
        allowed = self.policy.resolve_write(None, "tests/test_a.py")
        self.assertEqual(allowed.root_id, "cases")
        allowed_data = self.policy.resolve_write(None, "test_data/demo.yaml")
        self.assertEqual(allowed_data.root_id, "data")
        self._assert_code(
            "E_NOT_AUTHORABLE", lambda: self.policy.resolve_write(None, "src/page.py")
        )
        self._assert_code(
            "E_READONLY", lambda: self.policy.resolve_write(None, "scripts/adapter.py")
        )
        self.assertFalse(self.policy.writable("code"))
        self.assertFalse(self.policy.writable("engine"))

    def test_nested_engine_is_never_writable_through_a_project_root(self) -> None:
        engine = self.project / "vendor" / "engine"
        engine.mkdir(parents=True, exist_ok=True)
        (engine / "adapter.py").write_text("x\n", encoding="utf-8")
        policy = PathPolicy.build(
            self.project,
            engine_root=engine,
            project_roots=[
                ProjectRootV2(id="all", kind="testCase", path="."),
                ProjectRootV2(id="cases", kind="testCase", path="tests"),
            ],
            authoring_kinds={"testCase"},
        )

        # 项目根的 "." 覆盖了 vendor/engine，但引擎包仍然只读。
        self._assert_code(
            "E_READONLY",
            lambda: policy.resolve_write(None, "vendor/engine/adapter.py"),
        )
        self.assertEqual(
            policy.resolve_write(None, "tests/test_a.py").root_id, "cases"
        )

    def test_engine_as_the_project_root_stays_editable(self) -> None:
        # 引擎仓库本身被当作项目：引擎根 == 项目根，写入照旧按项目根判断。
        policy = PathPolicy.build(
            self.project,
            engine_root=self.project,
            project_roots=[ProjectRootV2(id="cases", kind="testCase", path="tests")],
            authoring_kinds={"testCase"},
        )
        self.assertEqual(
            policy.resolve_write(None, "tests/test_a.py").root_id, "cases"
        )

    def test_deny_list_blocks_generated_directories(self) -> None:
        for path in (
            "tests/.git/config",
            "tests/__pycache__/x.pyc",
            "tests/output/x.json",
            "test_data/.venv/py",
        ):
            with self.subTest(path=path):
                self._assert_code(
                    "E_READONLY",
                    lambda path=path: self.policy.resolve_write(None, path),
                )

    def test_windows_name_normalization_cannot_bypass_the_deny_list(self) -> None:
        # Windows strips trailing dots/spaces from a component, so ".git."
        # used to resolve to ".git/config" without matching the deny prefix.
        for path in (
            "tests/.git./config",
            "tests/.autotest./x",
            "tests/name.../x",
            "tests/name /x",
        ):
            with self.subTest(path=path):
                self._assert_code(
                    "E_INVALID_PATH",
                    lambda path=path: self.policy.resolve_write(None, path),
                )

    def test_alternate_data_streams_are_rejected(self) -> None:
        for path in ("tests/x.py:stream", "test_data/demo.yaml:1"):
            with self.subTest(path=path):
                self._assert_code(
                    "E_INVALID_PATH",
                    lambda path=path: self.policy.resolve(None, path),
                )

    def test_windows_device_names_are_rejected(self) -> None:
        for path in ("tests/aux.py", "tests/con", "tests/com1.txt", "test_data/nul.yaml"):
            with self.subTest(path=path):
                self._assert_code(
                    "E_INVALID_PATH",
                    lambda path=path: self.policy.resolve(None, path),
                )

    def test_contains(self) -> None:
        self.assertTrue(self.policy.contains(self.project / "tests" / "x.py"))
        self.assertTrue(self.policy.contains(self.engine / "scripts" / "adapter.py"))
        self.assertFalse(self.policy.contains(self.tmp / "outside.py"))

    def test_reserved_engine_root_id_is_rejected(self) -> None:
        with self.assertRaises(PathError):
            PathPolicy.build(
                self.project,
                engine_root=self.engine,
                project_roots=[ProjectRootV2(id="engine", kind="code", path="src")],
                authoring_kinds=set(),
            )

    def test_symlink_escape_is_rejected(self) -> None:
        outside = self.tmp / "secret.txt"
        outside.write_text("secret", encoding="utf-8")
        link = self.project / "tests" / "escape.py"
        try:
            os.symlink(outside, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlink 不可用")
        self._assert_code(
            "E_OUTSIDE_ROOT", lambda: self.policy.resolve("cases", "escape.py")
        )

    def test_ambiguity_is_reported(self) -> None:
        policy = PathPolicy.build(
            self.project,
            engine_root=None,
            project_roots=[
                ProjectRootV2(id="a", kind="testCase", path="tests"),
                ProjectRootV2(id="b", kind="testCase", path="tests"),
            ],
            authoring_kinds={"testCase"},
        )
        self._assert_code("E_INVALID_PATH", lambda: policy.resolve(None, "tests/x.py"))


if __name__ == "__main__":
    unittest.main()
