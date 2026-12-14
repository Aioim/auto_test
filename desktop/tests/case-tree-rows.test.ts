/**
 * 用例模块树的压平逻辑（虚拟滚动的纯函数部分）。
 *
 * 运行：`npm run test:catalog`。
 */

import assert from "node:assert/strict"
import test from "node:test"

import {
  allCaseDirKeys,
  flattenCaseTree,
} from "../src/features/cases/lib/case-tree-rows.ts"
import type {
  CaseTreeEntry,
  TreeDirNode,
  TreeFileNode,
} from "../src/features/cases/types.ts"

function file(path: string): TreeFileNode {
  return {
    kind: "file",
    path,
    label: path.split("/").pop() ?? path,
    count: 1,
    git: null,
  }
}

function dir(path: string, children: CaseTreeEntry[]): TreeDirNode {
  return {
    kind: "dir",
    path,
    label: path.split("/").pop() ?? path,
    count: children.reduce((sum, entry) => sum + entry.count, 0),
    children,
  }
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
  assert.equal(rows[1].level, 2)
})

test("flattenCaseTree lists files of expanded nested dirs with depth", () => {
  const rows = flattenCaseTree(
    [
      dir("tests", [
        dir("tests/unit", [
          file("tests/unit/test_a.py"),
          file("tests/unit/test_b.py"),
        ]),
      ]),
    ],
    new Set(["tests", "tests/unit"])
  )

  assert.deepEqual(
    rows.map((row) => [row.key, row.kind, row.level]),
    [
      ["all", "all", 1],
      ["tests", "dir", 2],
      ["tests/unit", "dir", 3],
      ["tests/unit/test_a.py", "file", 4],
      ["tests/unit/test_b.py", "file", 4],
    ]
  )
  assert.equal(rows[1].expanded, true)
})

test("flattenCaseTree keeps root-level files and arbitrary layouts", () => {
  const rows = flattenCaseTree(
    [
      file("test_root.py"),
      dir("qa", [dir("qa/specs", [file("qa/specs/test_api.py")])]),
    ],
    new Set(["qa", "qa/specs"])
  )
  assert.deepEqual(
    rows.map((row) => row.key),
    ["all", "test_root.py", "qa", "qa/specs", "qa/specs/test_api.py"]
  )
  assert.equal(rows[1].level, 2)
})

test("allCaseDirKeys walks every directory level", () => {
  assert.deepEqual(
    allCaseDirKeys([
      file("test_root.py"),
      dir("qa", [dir("qa/specs", [file("qa/specs/test_api.py")])]),
    ]),
    ["qa", "qa/specs"]
  )
})

test("flattenCaseTree keeps 10k test files as rows, not DOM", () => {
  const files = Array.from({ length: 5000 }, (_, index) =>
    file(`tests/unit/test_case_${index}.py`)
  )
  const rows = flattenCaseTree(
    [dir("tests", [dir("tests/unit", files)])],
    new Set(["tests", "tests/unit"])
  )

  assert.equal(rows.length, 5003)
  assert.equal(rows.at(-1)?.key, "tests/unit/test_case_4999.py")
})
