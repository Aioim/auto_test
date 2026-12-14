import assert from "node:assert/strict"
import test from "node:test"

import { validationSummary } from "../src/features/cases/lib/case-validation.ts"

test("validationSummary formats line/column and counts hidden diagnostics", () => {
  const diagnostics = [
    { line: 3, column: 5, message: "invalid syntax", severity: "error", code: "X" },
    { line: 0, column: 0, message: "unknown", severity: "error", code: "Y" },
    { line: 8, message: "try again", severity: "warning", code: "Z" },
    { message: "last", severity: "error", code: "W" },
  ]
  const summary = validationSummary(diagnostics, 3)
  assert.deepEqual(summary.shown.map((row) => row.text), [
    "第 3 行第 5 列：invalid syntax",
    "unknown",
    "第 8 行：try again",
  ])
  assert.equal(summary.hidden, 1)
})
