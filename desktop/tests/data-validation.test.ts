/**
 * 数据页静态校验单测：确认未校验状态不会被误报为“通过”，
 * 以及空闲调度的 `analyzeGroup` 仍保持原有规则。
 *
 * 运行：`npm run test:catalog`。
 */

import assert from "node:assert/strict"
import test from "node:test"

import {
  issueCount,
  issueLevelOf,
  secretFields,
  withIssues,
} from "../src/features/catalog/lib/data-issues.ts"
import type { DataGroup } from "../src/features/catalog/types.ts"

function group(overrides: Partial<DataGroup> = {}): DataGroup {
  return {
    id: "demo.yaml#g",
    file: "demo.yaml",
    path: "engine/test_data/test_cases/demo.yaml",
    group: "g",
    position: 1,
    form: "list",
    desc: "",
    rows: [
      {
        id: "g#0",
        index: 0,
        label: "first",
        values: { id: "one", password: "plain" },
      },
    ],
    rowCount: 1,
    labels: ["first"],
    secretPaths: [],
    fields: ["id", "password"],
    bindings: [],
    issues: [],
    issuesReady: false,
    sources: ["beta"],
    git: null,
    ...overrides,
  }
}

test("unvalidated groups are not reported as passed", () => {
  const pending = group()
  assert.equal(issueLevelOf(pending), null)
  assert.equal(issueCount(pending), 0)

  const ready = withIssues(pending)
  assert.equal(ready.issuesReady, true)
  assert.ok(ready.issues.some((issue) => issue.code === "plaintext-secret"))
  assert.equal(issueLevelOf(ready), "warn")
  assert.equal(issueCount(ready), ready.issues.length)
})

test("empty groups and field mismatches stay blocking errors", () => {
  const empty = withIssues(group({ rows: [], fields: [] }))
  assert.ok(empty.issues.some((issue) => issue.code === "empty-group"))
  assert.equal(issueLevelOf(empty), "error")

  const mismatched = withIssues(
    group({
      rows: [
        { id: "g#0", index: 0, label: "a", values: { id: "one" } },
        { id: "g#1", index: 1, label: "b", values: { id: "two", extra: 1 } },
      ],
      fields: ["id", "password"],
    })
  )
  assert.ok(mismatched.issues.some((issue) => issue.code === "field-mismatch"))
})

test("analyzeGroup keeps binding parameter checks", () => {
  const bound = withIssues(
    group({
      fields: ["id"],
      rows: [{ id: "g#0", index: 0, label: "a", values: { id: "one" } }],
      bindings: [
        {
          testFile: "tests/test_demo.py",
          className: "TestDemo",
          testName: "test_one",
          markerLine: 3,
          params: [],
          fixtures: [],
          unusedFields: [],
        },
      ],
    })
  )
  assert.ok(bound.issues.some((issue) => issue.code === "param-mismatch"))
})

test("secretFields is stable for the same group object", () => {
  const target = group()
  const first = secretFields(target)
  const second = secretFields(target)
  assert.deepEqual(first, ["password"])
  assert.equal(first, second)
})
