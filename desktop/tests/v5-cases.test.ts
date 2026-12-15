/**
 * V5 case browser helpers: semantic case payload to view model and run-state
 * lookup by pytest nodeid.
 */

import assert from "node:assert/strict"
import test from "node:test"

import {
  ASSET_LABELS,
  assetOf,
  caseStateOf,
  parseCase,
  SUITE_LABELS,
  suiteOf,
} from "../src/features/v5-cases/lib/cases.ts"

test("V5 case view model reads semantic payload", () => {
  const parsed = parseCase(
    {
      key: "tests/test_a.py::test_x[a]",
      title: "login works",
      locator: { uri: "tests/test_a.py", line: 12, endLine: 18 },
      resultKeys: ["tests/test_a.py::test_x[a]"],
      runTarget: "tests/test_a.py::test_x[a]",
      traits: {
        tags: ["smoke", "api"],
        params: ["a"],
        fixtures: ["client"],
        decorators: ["pytest.mark.smoke"],
        skip: { reason: "no network", source: "skipif" },
        feature: "login",
        story: "success",
        severity: "critical",
        doc: "docstring",
        signature: "test_x(client, a)",
        defLine: ["@pytest.mark.smoke", "def test_x(client, a):"],
      },
    },
    "fallback.py"
  )
  assert.ok(parsed)
  assert.equal(parsed.key, "tests/test_a.py::test_x[a]")
  assert.equal(parsed.file, "tests/test_a.py")
  assert.equal(parsed.line, 12)
  assert.equal(parsed.endLine, 18)
  assert.deepEqual(parsed.tags, ["smoke", "api"])
  assert.deepEqual(parsed.params, ["a"])
  assert.deepEqual(parsed.fixtures, ["client"])
  assert.equal(parsed.skip, "no network（skipif）")
  assert.equal(parsed.feature, "login")
  assert.equal(parsed.story, "success")
  assert.equal(parsed.severity, "critical")
  assert.deepEqual(parsed.defLine, [
    "@pytest.mark.smoke",
    "def test_x(client, a):",
  ])
})

test("V5 case view model falls back and maps run state by nodeid", () => {
  const parsed = parseCase(
    {
      key: "tests/test_b.py::test_plain",
      locator: { uri: "file:tests/test_b.py", line: 3 },
      traits: {},
    },
    "fallback.py"
  )
  assert.ok(parsed)
  assert.equal(parsed.title, "test_plain")
  assert.equal(parsed.file, "tests/test_b.py")
  assert.equal(parsed.endLine, 3)
  assert.equal(parsed.runTarget, "tests/test_b.py::test_plain")
  assert.equal(parseCase({}, "fallback.py"), null)

  const run = {
    cases: [
      { nodeid: "tests/test_b.py::test_plain", state: "failed" },
      { nodeid: "tests/test_b.py::test_other", state: "passed" },
    ],
  }
  assert.equal(
    caseStateOf(run as never, "tests/test_b.py::test_plain"),
    "failed"
  )
  assert.equal(caseStateOf(run as never, "missing"), null)
  assert.equal(caseStateOf(null, "tests/test_b.py::test_plain"), null)
})

test("V5 suite classification prefers markers and falls back to path segments", () => {
  assert.equal(suiteOf({ file: "tests/e2e/test_a.py", tags: ["api"] }), "api")
  assert.equal(suiteOf({ file: "tests/e2e/test_a.py", tags: [] }), "e2e")
  assert.equal(suiteOf({ file: "tests/unit/test_b.py", tags: [] }), "unit")
  assert.equal(suiteOf({ file: "tests/misc/test_c.py", tags: [] }), "other")
  assert.equal(SUITE_LABELS.api, "API")
})

test("V5 asset classification uses feature/story before the e2e fallback", () => {
  assert.equal(
    assetOf({
      file: "tests/e2e/test_a.py",
      tags: [],
      feature: "login",
      story: null,
    }),
    "business"
  )
  assert.equal(
    assetOf({
      file: "tests/e2e/test_a.py",
      tags: [],
      feature: null,
      story: null,
    }),
    "sample"
  )
  assert.equal(
    assetOf({
      file: "tests/unit/test_b.py",
      tags: ["unit"],
      feature: null,
      story: null,
    }),
    "framework"
  )
  assert.equal(ASSET_LABELS.framework, "框架自测")
})
