/**
 * 用例模块树的压平逻辑（虚拟滚动的纯函数部分）。
 *
 * 运行：`npm run test:catalog`。
 */

import assert from "node:assert/strict"
import test from "node:test"

import { flattenCaseTree } from "../src/features/cases/lib/case-tree-rows.ts"
import type { TreeDirNode, TreeFileNode } from "../src/features/cases/types.ts"

function file(path: string): TreeFileNode {
  return { path, label: path.split("/").pop() ?? path, count: 1, git: null }
}

function dir(path: string, files: TreeFileNode[]): TreeDirNode {
  return { path, label: path.split("/").pop() ?? path, count: files.length, files }
}

test("flattenCaseTree puts 全部用例 first and hides collapsed dirs", () => {
  const rows = flattenCaseTree([dir("tests/unit", [file("tests/unit/test_a.py")])], new Set())

  assert.deepEqual(
    rows.map((row) => row.key),
    ["all", "tests/unit"]
  )
  assert.equal(rows[0].kind, "all")
  assert.equal(rows[0].level, 1)
  assert.equal(rows[1].kind, "dir")
  assert.equal(rows[1].expanded, false)
})

test("flattenCaseTree lists files of expanded dirs at level 2", () => {
  const rows = flattenCaseTree(
    [dir("tests/unit", [file("tests/unit/test_a.py"), file("tests/unit/test_b.py")])],
    new Set(["tests/unit"])
  )

  assert.deepEqual(
    rows.map((row) => [row.key, row.kind, row.level]),
    [
      ["all", "all", 1],
      ["tests/unit", "dir", 1],
      ["tests/unit/test_a.py", "file", 2],
      ["tests/unit/test_b.py", "file", 2],
    ]
  )
  assert.equal(rows[1].expanded, true)
})

test("flattenCaseTree keeps 10k test files as rows, not DOM", () => {
  const files = Array.from({ length: 5000 }, (_, index) =>
    file(`tests/unit/test_case_${index}.py`)
  )
  const rows = flattenCaseTree([dir("tests/unit", files)], new Set(["tests/unit"]))

  assert.equal(rows.length, 5002)
  assert.equal(rows.at(-1)?.key, "tests/unit/test_case_4999.py")
})
