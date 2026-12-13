/**
 * 数据文件树的压平 / 键盘行号逻辑（虚拟滚动的纯函数部分）。
 *
 * 运行：`npm run test:catalog`。
 */

import assert from "node:assert/strict"
import test from "node:test"

import { flattenDataTree } from "../src/features/catalog/lib/tree-rows.ts"
import { nextRowIndex, rowWindow } from "../src/lib/row-window.ts"
import type { DataTreeEntry } from "../src/features/catalog/types.ts"

function file(name: string, path: string): DataTreeEntry {
  return {
    kind: "file",
    key: `file:${path}`,
    file: path,
    name,
    path: `engine/test_data/test_cases/${path}`,
    groups: [],
    rows: 0,
    git: null,
  }
}

function dir(name: string, children: DataTreeEntry[]): DataTreeEntry {
  return {
    kind: "dir",
    key: `dir:${name}`,
    name,
    path: `test_data/test_cases/${name}`,
    children,
    files: children.length,
    groups: children.length,
    rows: 0,
  }
}

test("flattenDataTree puts 全部数据 first and hides collapsed children", () => {
  const rows = flattenDataTree([dir("mod00", [file("a.yaml", "mod00/a.yaml")])], new Set())

  assert.deepEqual(
    rows.map((row) => row.key),
    ["all", "dir:mod00"]
  )
  assert.equal(rows[0].level, 1)
  assert.equal(rows[0].kind, "all")
  assert.equal(rows[1].level, 2)
  assert.equal(rows[1].expanded, false)
})

test("flattenDataTree walks expanded dirs with depth and aria level", () => {
  const tree = [
    dir("mod00", [
      file("a.yaml", "mod00/a.yaml"),
      dir("mod00/sub", [file("b.yaml", "mod00/sub/b.yaml")]),
    ]),
  ]
  const rows = flattenDataTree(tree, new Set(["dir:mod00", "dir:mod00/sub"]))

  assert.deepEqual(
    rows.map((row) => [row.key, row.depth, row.level]),
    [
      ["all", 0, 1],
      ["dir:mod00", 0, 2],
      ["file:mod00/a.yaml", 1, 3],
      ["dir:mod00/sub", 1, 3],
      ["file:mod00/sub/b.yaml", 2, 4],
    ]
  )
})

test("flattenDataTree keeps 10k files as rows, not DOM", () => {
  const children = Array.from({ length: 500 }, (_, index) =>
    file(`case_${index}.yaml`, `mod00/case_${index}.yaml`)
  )
  const rows = flattenDataTree([dir("mod00", children)], new Set(["dir:mod00"]))

  assert.equal(rows.length, 502)
  assert.equal(rows.at(-1)?.key, "file:mod00/case_499.yaml")
})

test("nextRowIndex clamps and handles Home/End", () => {
  assert.equal(nextRowIndex("ArrowDown", 0, 3), 1)
  assert.equal(nextRowIndex("ArrowDown", 2, 3), 2)
  assert.equal(nextRowIndex("ArrowUp", 0, 3), 0)
  assert.equal(nextRowIndex("Home", 2, 3), 0)
  assert.equal(nextRowIndex("End", 0, 3), 2)
  assert.equal(nextRowIndex("ArrowDown", -1, 3), 0)
  assert.equal(nextRowIndex("ArrowUp", -1, 3), 2)
  assert.equal(nextRowIndex("ArrowDown", 0, 0), -1)
})

test("rowWindow keeps the window small and clamps to the list", () => {
  const base = { total: 10_000, rowHeight: 28, overscan: 8 }

  assert.deepEqual(
    rowWindow({ ...base, scrollTop: 0, viewportHeight: 500 }),
    { start: 0, end: 34 }
  )
  // Scrolled deep: the window starts at the row above the viewport.
  const deep = rowWindow({ ...base, scrollTop: 2800, viewportHeight: 500 })
  assert.equal(deep.start, 92)
  assert.ok(deep.end - deep.start <= 34)

  // A filter can shrink the list while the scroll offset stays large.
  assert.deepEqual(
    rowWindow({ ...base, total: 3, scrollTop: 28_000, viewportHeight: 500 }),
    { start: 2, end: 3 }
  )

  // A pending focus row outside the window is mounted for the focus effect.
  const pending = rowWindow({
    ...base,
    scrollTop: 0,
    viewportHeight: 500,
    pendingIndex: 5_000,
  })
  assert.ok(pending.start <= 5_000 && pending.end > 5_000)

  assert.deepEqual(rowWindow({ ...base, total: 0, scrollTop: 0, viewportHeight: 500 }), {
    start: 0,
    end: 0,
  })
})
