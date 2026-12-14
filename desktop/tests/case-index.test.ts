/** Case suite/asset derivation and the generic nested directory tree. */

import assert from "node:assert/strict"
import test from "node:test"

import { assetOf, suiteOf } from "../src/features/cases/lib/case-health.ts"
import { scopeLabelOf, treeOf } from "../src/features/cases/lib/case-filters.ts"
import type { CaseItem } from "../src/features/cases/types.ts"

function item(overrides: Partial<CaseItem> = {}): CaseItem {
  return {
    id: "tests/test_a.py::test_a",
    file: "tests/test_a.py",
    line: 1,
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
    ...overrides,
  }
}

test("suiteOf prefers markers, then path segments, else other", () => {
  assert.equal(
    suiteOf(item({ markers: ["e2e"], file: "tests/unit/test_a.py" })),
    "e2e"
  )
  assert.equal(
    suiteOf(item({ markers: ["api"], file: "qa/specs/test_a.py" })),
    "api"
  )
  assert.equal(
    suiteOf(item({ markers: [], file: "qa/integration/test_a.py" })),
    "other"
  )
  assert.equal(
    suiteOf(item({ markers: [], file: "tests/unit/test_a.py" })),
    "unit"
  )
})

test("assetOf uses restored feature/story metadata and e2e suite", () => {
  assert.equal(assetOf(item({ feature: "登录" })), "business")
  assert.equal(assetOf(item({ story: "注册", markers: [] })), "business")
  assert.equal(assetOf(item({ markers: ["e2e"] })), "sample")
  assert.equal(assetOf(item({ markers: [] })), "framework")
})

test("treeOf keeps arbitrary roots, nested dirs and root-level files", () => {
  const tree = treeOf([
    item({ file: "test_root.py" }),
    item({ file: "qa/api/test_a.py", id: "qa/api/test_a.py::test_a" }),
    item({ file: "qa/api/test_a.py", id: "qa/api/test_a.py::test_b" }),
    item({ file: "qa/api/deep/test_b.py", id: "qa/api/deep/test_b.py::test_b" }),
    item({ file: "specs/unit/test_c.py", id: "specs/unit/test_c.py::test_c" }),
  ])

  assert.deepEqual(
    tree.map((entry) => [entry.kind, entry.path, entry.count]),
    [
      ["dir", "qa", 3],
      ["dir", "specs", 1],
      ["file", "test_root.py", 1],
    ]
  )
  const qa = tree[0]
  assert.equal(qa.kind, "dir")
  if (qa.kind !== "dir") return
  assert.deepEqual(
    qa.children.map((entry) => [entry.kind, entry.path]),
    [["dir", "qa/api"]]
  )
  const api = qa.children[0]
  assert.equal(api.kind, "dir")
  if (api.kind !== "dir") return
  assert.deepEqual(
    api.children.map((entry) => [entry.kind, entry.path, entry.count]),
    [
      ["dir", "qa/api/deep", 1],
      ["file", "qa/api/test_a.py", 2],
    ]
  )
})

test("scopeLabelOf resolves nested dirs and files", () => {
  const tree = treeOf([
    item({ file: "qa/api/test_a.py", id: "qa/api/test_a.py::test_a" }),
  ])
  assert.equal(scopeLabelOf(tree, "qa"), "qa")
  assert.equal(scopeLabelOf(tree, "qa/api/test_a.py"), "test_a.py")
  assert.equal(scopeLabelOf(tree, "missing"), "missing")
})
