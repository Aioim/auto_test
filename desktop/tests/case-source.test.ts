/** Source slicing uses the definition range, including decorators and body. */

import assert from "node:assert/strict"
import test from "node:test"

import { caseSourceFromText } from "../src/features/cases/lib/case-source.ts"
import type { CaseItem } from "../src/features/cases/types.ts"

const RAW = [
  "import pytest",
  "",
  "@pytest.mark.api",
  "def test_a():",
  "    value = 1",
  "    assert value",
  "",
  "def test_b():",
  "    pass",
].join("\n")

function item(line: number): CaseItem {
  return {
    id: "tests/test_a.py::test_a",
    file: "tests/test_a.py",
    line,
    defLine: [],
    className: null,
    func: "test_a",
    param: null,
    title: "test_a",
    doc: null,
    markers: [],
    feature: null,
    story: null,
    severity: null,
    skip: null,
    runTarget: null,
    data: null,
    fixtures: [],
    decorators: [],
    signature: "",
    lastRun: null,
    suite: "other",
    asset: "framework",
    description: null,
    paramTotal: 1,
    skipInfo: null,
    displayTitle: "test_a",
    git: null,
    order: 0,
  }
}

test("caseSourceFromText includes decorators through the function body", () => {
  const source = caseSourceFromText(item(3), RAW, [3, 6])
  assert.equal(source.start, 3)
  assert.equal(source.end, 6)
  assert.equal(
    source.body,
    "@pytest.mark.api\ndef test_a():\n    value = 1\n    assert value"
  )
})

test("caseSourceFromText falls back to the definition start when no range is available", () => {
  const source = caseSourceFromText(item(8), RAW, null)
  assert.equal(source.start, 8)
  assert.equal(source.end, 8)
  assert.equal(source.body, "def test_b():")
})
