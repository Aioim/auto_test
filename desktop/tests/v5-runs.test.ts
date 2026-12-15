/**
 * V5 run comparison helpers: classify appeared, disappeared, changed and
 * unchanged case results, and render signed count deltas.
 */

import assert from "node:assert/strict"
import test from "node:test"

import { compareRunCases, deltaText } from "../src/features/v5-runs/lib/compare.ts"
import {
  fileOfNodeId,
  groupRunCasesByFile,
} from "../src/features/v5-runs/lib/suites.ts"

test("V5 run comparison classifies case state changes", () => {
  const base = {
    cases: [
      { nodeid: "tests/a.py::test_same", state: "passed" },
      { nodeid: "tests/a.py::test_fixed", state: "failed" },
      { nodeid: "tests/a.py::test_regressed", state: "passed" },
      { nodeid: "tests/a.py::test_removed", state: "skipped" },
    ],
  }
  const current = {
    cases: [
      { nodeid: "tests/a.py::test_same", state: "passed" },
      { nodeid: "tests/a.py::test_fixed", state: "passed" },
      { nodeid: "tests/a.py::test_regressed", state: "failed" },
      { nodeid: "tests/a.py::test_added", state: "passed" },
    ],
  }
  const rows = compareRunCases(base, current)
  const byId = Object.fromEntries(rows.map((row) => [row.nodeid, row]))
  assert.equal(byId["tests/a.py::test_same"].kind, "same")
  assert.equal(byId["tests/a.py::test_fixed"].kind, "changed")
  assert.equal(byId["tests/a.py::test_fixed"].base, "failed")
  assert.equal(byId["tests/a.py::test_fixed"].current, "passed")
  assert.equal(byId["tests/a.py::test_regressed"].kind, "changed")
  assert.equal(byId["tests/a.py::test_removed"].kind, "disappeared")
  assert.equal(byId["tests/a.py::test_added"].kind, "appeared")
})

test("V5 run comparison signs positive count deltas", () => {
  assert.equal(deltaText(2), "+2")
  assert.equal(deltaText(0), "0")
  assert.equal(deltaText(-3), "-3")
})

test("V5 run case suites group by the test file portion of the nodeid", () => {
  assert.equal(fileOfNodeId("tests/test_a.py::test_x[a]"), "tests/test_a.py")
  assert.equal(
    fileOfNodeId("tests/test_b.py::TestUsers::test_login"),
    "tests/test_b.py"
  )
  const groups = groupRunCasesByFile([
    { nodeid: "tests/test_a.py::test_one", state: "passed" },
    { nodeid: "tests/test_b.py::test_two", state: "failed" },
    { nodeid: "tests/test_a.py::test_three", state: "skipped" },
  ])
  assert.deepEqual(
    groups.map((group) => group.file),
    ["tests/test_a.py", "tests/test_b.py"]
  )
  assert.deepEqual(
    groups[0].cases.map((item) => item.nodeid),
    ["tests/test_a.py::test_one", "tests/test_a.py::test_three"]
  )
})
