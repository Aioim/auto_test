"""SemanticStore: projections, joins, invalidation plans and push deltas."""

from __future__ import annotations

import json
import unittest

from autotest_core.services.semantic.model import Unit
from autotest_core.services.semantic.store import SemanticStore, diff_projections

from .helpers import new_temp_dir


def _unit(kind: str, uri: str, payload: dict, *, version: str = "", inputs=(), warnings=()) -> Unit:
    return Unit(
        kind=kind,
        uri=uri,
        version=version or f"{kind}-{uri}",
        inputs=tuple(inputs),
        payload=payload,
        warnings=tuple(warnings),
    )


def _case_unit(
    file: str,
    row_id: str,
    func: str,
    *,
    last_run=None,
    bindings=(),
    inputs=None,
    version: str = "",
) -> Unit:
    return _unit(
        "cases",
        file,
        {
            "rows": [
                {
                    "id": row_id,
                    "file": file,
                    "func": func,
                    "className": None,
                    "param": None,
                    "lastRun": last_run,
                }
            ],
            "ranges": {f"{file}::::{func}": [1, 2]},
            "bindings": list(bindings),
            "junitKeys": {row_id: [f"{file[:-3].replace('/', '.')}::{func}"]},
            "sourceHash": "hash-" + file,
        },
        inputs=inputs if inputs is not None else (file,),
        version=version,
    )


class SemanticStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = new_temp_dir()
        self.store = SemanticStore(last_run_path=self.tmp / "workspace-last-run.json")

    def _seed(self) -> None:
        self.store.apply(
            [
                _case_unit(
                    "tests/unit/test_a.py",
                    "tests/unit/test_a.py::test_one",
                    "test_one",
                    bindings=[
                        {
                            "file": "demo.yaml",
                            "group": "g",
                            "testFile": "tests/unit/test_a.py",
                            "className": "",
                            "testName": "test_one",
                            "markerLine": 3,
                            "signature": ["value", "fixture"],
                        }
                    ],
                ),
                _case_unit("tests/unit/test_b.py", "tests/unit/test_b.py::test_two", "test_two"),
                _unit(
                    "data",
                    "test_data/test_cases/demo.yaml",
                    {
                        "groups": [
                            {
                                "file": "demo.yaml",
                                "group": "g",
                                "position": 1,
                                "form": "list",
                                "desc": "",
                                "rows": [{"value": 1}],
                                "fields": ["value"],
                            }
                        ]
                    },
                    inputs=("test_data/test_cases/demo.yaml",),
                ),
                _unit(
                    "dataMeta",
                    "$data-meta",
                    {"meta": {"demo.yaml#g": {"desc": "说明", "sources": ["beta", "prod"]}}},
                ),
                _unit(
                    "junit",
                    "$junit",
                    {
                        "results": {
                            "tests.unit.test_a::test_one": {
                                "state": "passed",
                                "durationMs": 3,
                                "message": None,
                            }
                        }
                    },
                ),
                _unit(
                    "git",
                    "$git",
                    {"repo": {"available": False, "error": "no"}, "files": {"engine/a.py": {}}},
                ),
                _unit("runs", "$runs", {"generatedAt": "", "runs": [], "notes": []}),
            ],
            replace_kinds=("cases", "data", "dataMeta", "junit", "git", "runs"),
        )

    def test_cases_projection_merges_junit_and_order(self) -> None:
        self._seed()
        cases = self.store.projection("cases")
        self.assertEqual(cases["meta"]["caseCount"], 2)
        self.assertEqual(cases["meta"]["fileCount"], 2)
        self.assertEqual(cases["fileOrder"], ["tests/unit/test_a.py", "tests/unit/test_b.py"])
        row = cases["files"]["tests/unit/test_a.py"]["rows"][0]
        self.assertEqual(row["lastRun"]["state"], "passed")
        self.assertIsNone(cases["files"]["tests/unit/test_b.py"]["rows"][0]["lastRun"])

    def test_data_projection_joins_bindings_and_sources(self) -> None:
        self._seed()
        data = self.store.projection("data")
        group = data["groups"][0]
        self.assertEqual(group["desc"], "说明")
        self.assertEqual(group["sources"], ["beta", "prod"])
        self.assertEqual(
            group["bindings"],
            [
                {
                    "testFile": "tests/unit/test_a.py",
                    "className": "",
                    "testName": "test_one",
                    "markerLine": 3,
                    "params": ["value"],
                    "fixtures": ["fixture"],
                }
            ],
        )
        self.assertEqual(data["files"]["demo.yaml"], "data-test_data/test_cases/demo.yaml")
        self.assertFalse(any(item["code"] == "unknown-group" for item in data["warnings"]))

    def test_data_projection_reports_unknown_group_and_missing_identity(self) -> None:
        self._seed()
        self.store.apply(
            [
                _case_unit(
                    "tests/unit/test_c.py",
                    "tests/unit/test_c.py::test_three",
                    "test_three",
                    bindings=[
                        {
                            "file": "demo.yaml",
                            "group": "missing",
                            "testFile": "tests/unit/test_c.py",
                            "className": "",
                            "testName": "test_three",
                            "markerLine": 5,
                            "signature": ["value"],
                        }
                    ],
                )
            ]
        )
        self.store.apply([_unit("dataMeta", "$data-meta", {"meta": {}})], replace_kinds=("dataMeta",))
        data = self.store.projection("data")
        codes = {item["code"] for item in data["warnings"]}
        self.assertIn("unknown-group", codes)
        self.assertIn("missing-identity", codes)

    def test_plan_splits_file_and_workspace_work(self) -> None:
        self._seed()

        file_dirty = self.store.invalidate([("engine", "tests/unit/test_a.py")])
        plans = self.store.plan(file_dirty)
        modes = {plan.mode for plan in plans}
        self.assertIn("files", modes)
        self.assertIn("all", modes)
        file_plan = next(plan for plan in plans if plan.mode == "files")
        self.assertEqual(file_plan.files, {"cases": ["tests/unit/test_a.py"]})
        all_plans = [plan for plan in plans if plan.mode == "all"]
        self.assertTrue(any("git" in plan.kinds for plan in all_plans))

        global_dirty = self.store.invalidate([("engine", "tests/conftest.py")])
        plans = self.store.plan(global_dirty)
        # Independent projections are separate worker requests: cases must not
        # wait for Git, and one provider failure must not fail the whole batch.
        self.assertTrue(plans)
        self.assertEqual({plan.mode for plan in plans}, {"all"})
        self.assertIn("cases", {kind for plan in plans for kind in plan.kinds})

    def test_plan_splits_workspace_providers(self) -> None:
        self._seed()
        dirty = self.store.invalidate(
            [
                ("project", ".git/HEAD"),
                ("engine", "output/allure-results/a-result.json"),
                ("engine", "test_data/group-meta.yaml"),
            ]
        )
        plans = self.store.plan(dirty)
        self.assertEqual(len(plans), 3)
        self.assertEqual({plan.mode for plan in plans}, {"all"})
        self.assertEqual(
            {kind for plan in plans for kind in plan.kinds},
            {"git", "runs", "dataMeta"},
        )
        self.assertTrue(all(len(plan.kinds) == 1 for plan in plans))

    def test_truncated_invalidates_everything(self) -> None:
        dirty = self.store.invalidate([], truncated=True)
        plans = self.store.plan(dirty)
        self.assertTrue(plans)
        self.assertEqual({plan.mode for plan in plans}, {"all"})
        self.assertEqual(
            {kind for plan in plans for kind in plan.kinds},
            {"cases", "data", "dataMeta", "junit", "git", "runs"},
        )
        # data + dataMeta stay together; every other provider is isolated.
        self.assertEqual(
            sorted(len(plan.kinds) for plan in plans),
            [1, 1, 1, 1, 2],
        )

    def test_delta_contains_only_changed_case_files(self) -> None:
        self._seed()
        before = self.store.projections()
        self.store.apply(
            [
                _case_unit(
                    "tests/unit/test_a.py",
                    "tests/unit/test_a.py::test_one",
                    "test_one",
                    version="changed-v2",
                )
            ]
        )
        after = self.store.projections()
        delta = diff_projections(before, after)

        cases = delta["kinds"]["cases"]
        self.assertIn("tests/unit/test_a.py", cases["files"])
        self.assertNotIn("tests/unit/test_b.py", cases["files"])

    def test_delta_marks_removed_file_as_null(self) -> None:
        self._seed()
        before = self.store.projections()
        self.store.remove([("cases", "tests/unit/test_b.py")])
        after = self.store.projections()
        delta = diff_projections(before, after)
        self.assertIsNone(delta["kinds"]["cases"]["files"]["tests/unit/test_b.py"])

    def test_delta_includes_last_run_change_without_unit_change(self) -> None:
        self._seed()
        before = self.store.projections()
        self.store.apply(
            [
                _unit(
                    "junit",
                    "$junit",
                    {
                        "results": {
                            "tests.unit.test_a::test_one": {
                                "state": "failed",
                                "durationMs": 9,
                                "message": "boom",
                            }
                        }
                    },
                )
            ],
            replace_kinds=("junit",),
        )
        after = self.store.projections()
        delta = diff_projections(before, after)
        unit = delta["kinds"]["cases"]["files"]["tests/unit/test_a.py"]
        self.assertEqual(unit["rows"][0]["lastRun"]["state"], "failed")

    def test_last_run_is_persisted_and_carried(self) -> None:
        self._seed()
        self.store.projections()
        raw = json.loads((self.tmp / "workspace-last-run.json").read_text(encoding="utf-8"))
        ids = {row["id"] for row in raw["rows"]}
        self.assertIn("tests/unit/test_a.py::test_one", ids)

        fresh = SemanticStore(last_run_path=self.tmp / "workspace-last-run.json")
        fresh.apply(
            [
                _case_unit(
                    "tests/unit/test_a.py",
                    "tests/unit/test_a.py::test_one",
                    "test_one",
                ),
                _unit("junit", "$junit", {"results": {}}),
            ],
            replace_kinds=("cases", "junit"),
        )
        row = fresh.projection("cases")["files"]["tests/unit/test_a.py"]["rows"][0]
        self.assertEqual(row["lastRun"]["state"], "passed")


if __name__ == "__main__":
    unittest.main()
