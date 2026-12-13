/**
 * 数据页派生层：group 路径必须来自项目相对的 dataRoot，而不是写死 engine/。
 *
 * 运行：`npm run test:catalog`。
 */

import assert from "node:assert/strict"
import test from "node:test"

import { createTestDataIndex } from "../src/features/catalog/lib/data-index.ts"
import type { RawDataGroup } from "../src/features/catalog/types.ts"
import type { GitFileState } from "../src/features/git/types.ts"

function raw(overrides: Partial<RawDataGroup> = {}): RawDataGroup {
  return {
    file: "demo.yaml",
    group: "g",
    position: 1,
    form: "list",
    desc: "",
    rowCount: 1,
    labels: ["first"],
    secretPaths: [],
    issues: [],
    fields: ["value"],
    bindings: [],
    sources: ["beta"],
    ...overrides,
  }
}

function gitFile(path: string): GitFileState {
  return {
    path,
    lifecycle: "modified",
    tracked: true,
    merged: false,
    dirty: true,
    staged: false,
    status: ".M",
    head: null,
    remote: null,
    history: [],
  }
}

test("group paths use the project data root", () => {
  const [group] = createTestDataIndex({
    groups: [raw()],
    dataRoot: "test_data/test_cases",
    gitFiles: {},
  })
  assert.equal(group.path, "test_data/test_cases/demo.yaml")
})

test("a nested yaml keeps its subdirectory under the data root", () => {
  const [group] = createTestDataIndex({
    groups: [raw({ file: "login/demo.yaml" })],
    dataRoot: "test_data/test_cases",
    gitFiles: {},
  })
  assert.equal(group.path, "test_data/test_cases/login/demo.yaml")
})

test("without a data root the file name itself is the path", () => {
  const [group] = createTestDataIndex({ groups: [raw()], gitFiles: {} })
  assert.equal(group.path, "demo.yaml")
})

test("git state is looked up by project-relative path", () => {
  const [group] = createTestDataIndex({
    groups: [raw()],
    dataRoot: "test_data/test_cases",
    gitFiles: { "test_data/test_cases/demo.yaml": gitFile("test_data/test_cases/demo.yaml") },
  })
  assert.equal(group.git?.lifecycle, "modified")
})

test("an unchanged group keeps its object identity across git rebuilds", () => {
  const item = raw()
  const gitFiles = {
    "test_data/test_cases/demo.yaml": gitFile("test_data/test_cases/demo.yaml"),
  }
  const first = createTestDataIndex({ groups: [item], dataRoot: "test_data/test_cases", gitFiles })[0]
  // The git projection recreates its state objects on every rebuild; content is
  // the same, so the page must not rebuild every group.
  const rebuilt = { ...gitFiles }
  const second = createTestDataIndex({ groups: [item], dataRoot: "test_data/test_cases", gitFiles: rebuilt })[0]
  assert.equal(first, second)
})

test("a git state change creates a new group object", () => {
  const item = raw()
  const first = createTestDataIndex({
    groups: [item],
    dataRoot: "test_data/test_cases",
    gitFiles: {},
  })[0]
  const changed = gitFile("test_data/test_cases/demo.yaml")
  const second = createTestDataIndex({
    groups: [item],
    dataRoot: "test_data/test_cases",
    gitFiles: { "test_data/test_cases/demo.yaml": changed },
  })[0]
  assert.notEqual(first, second)
  assert.equal(second.git?.lifecycle, "modified")
})

test("a data change creates a new group object", () => {
  const first = createTestDataIndex({ groups: [raw()], gitFiles: {} })[0]
  const second = createTestDataIndex({
    groups: [raw({ rowCount: 2, labels: ["a", "b"] })],
    gitFiles: {},
  })[0]
  assert.notEqual(first, second)
  assert.equal(second.rowCount, 2)
})
