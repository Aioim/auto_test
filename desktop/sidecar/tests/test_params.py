from __future__ import annotations

import unittest

from autotest_core.errors import INVALID_PARAMS, RpcError
from autotest_core.params import Params


class ParamsTests(unittest.TestCase):
    def test_required_string(self) -> None:
        params = Params({"path": "E:/demo"}, method="project.open")
        self.assertEqual(params.as_str("path", required=True), "E:/demo")

    def test_missing_required_is_invalid_params(self) -> None:
        params = Params({}, method="project.open")
        with self.assertRaises(RpcError) as raised:
            params.as_str("path", required=True)
        self.assertEqual(raised.exception.code, INVALID_PARAMS)
        self.assertEqual(raised.exception.data["field"], "path")

    def test_explicit_null_is_not_a_string(self) -> None:
        params = Params({"path": None}, method="project.open")
        with self.assertRaises(RpcError):
            params.as_str("path", required=True)

    def test_optional_default(self) -> None:
        params = Params({}, method="snapshot.reload")
        self.assertEqual(params.as_str("scope", default="all"), "all")
        self.assertIsNone(params.as_str("since", default=None))

    def test_positional_mapping(self) -> None:
        params = Params(["E:/demo"], method="project.open", positional=("path",))
        self.assertEqual(params.as_str("path", required=True), "E:/demo")
        self.assertEqual(params.source, "array")

    def test_too_many_positional_arguments(self) -> None:
        with self.assertRaises(RpcError):
            Params([1, 2], method="ping", positional=("only",))

    def test_bool_is_not_int(self) -> None:
        params = Params({"limit": True}, method="run.list")
        with self.assertRaises(RpcError):
            params.as_int("limit", default=20)

    def test_int_range(self) -> None:
        params = Params({"limit": 0}, method="run.list")
        with self.assertRaises(RpcError):
            params.as_int("limit", default=20, minimum=1)

    def test_choices(self) -> None:
        params = Params({"env": "prod"}, method="run.start")
        with self.assertRaises(RpcError):
            params.as_str("env", default=None, choices=("beta", "alpha"))

    def test_str_list(self) -> None:
        params = Params({"targets": ["tests/a.py", "tests/b.py"]}, method="run.start")
        self.assertEqual(
            params.as_str_list("targets", default=["tests"]),
            ["tests/a.py", "tests/b.py"],
        )

    def test_str_list_rejects_non_strings(self) -> None:
        params = Params({"targets": ["ok", 2]}, method="run.start")
        with self.assertRaises(RpcError):
            params.as_str_list("targets", default=["tests"])

    def test_params_must_be_container(self) -> None:
        with self.assertRaises(RpcError):
            Params("nope", method="ping")


if __name__ == "__main__":
    unittest.main()
