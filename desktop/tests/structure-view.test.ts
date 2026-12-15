/**
 * V5 structure page helpers: labels, nesting depth, scope ordering, and counts.
 */

import assert from "node:assert/strict"
import test from "node:test"

import {
  componentDepth,
  componentPathLabel,
  confidenceLabel,
  formatDuration,
  resultSourceLabel,
  roleLabel,
  runnerStateLabel,
  runnerLabel,
  sideLabel,
  sortComponents,
  sortScopes,
  workspaceCounts,
} from "../src/features/structure/lib/view.ts"
import type {
  Component,
  TestScope,
  Workspace,
} from "../src/features/structure/client.ts"

function scope(
  runner: string,
  root: string,
  supported = runner === "pytest"
): TestScope {
  return {
    id: `${runner}-${root}`,
    componentId: "cmp",
    status: "present",
    name: runner,
    runner,
    root,
    configFiles: [],
    testPaths: [],
    testFileCount: 0,
    supported,
    dataRoots: [],
    codeRoots: [],
    externalPaths: [],
    variants: [],
    allowCodeEdits: false,
    overrideSource: false,
  }
}

function component(
  path: string,
  overrides: Partial<Component> = {}
): Component {
  return {
    id: `cmp-${path}`,
    name: path,
    path,
    role: "business",
    sides: ["frontend"],
    languages: [],
    stacks: [],
    manifests: [],
    vcs: { root: ".", kind: "none" },
    testScopes: [],
    confidence: 0.8,
    evidence: [],
    status: "present",
    overrideSource: false,
    ...overrides,
  }
}

test("V5 labels cover roles, sides and runners", () => {
  assert.equal(roleLabel("test-project"), "测试项目")
  assert.equal(roleLabel("test-framework"), "测试框架")
  assert.equal(sideLabel("fullstack"), "全栈")
  assert.equal(runnerLabel("pytest"), "pytest")
  assert.equal(runnerLabel("playwright"), "Playwright")
  assert.equal(runnerLabel("go-test"), "Go test")
  assert.equal(componentPathLabel("."), "工作区根")
})

test("nesting depth counts real component boundaries, not path segments", () => {
  const components = [
    component(".", { role: "container" }),
    component("apps/web"),
    component("apps/web/packages/ui"),
    component("apps/api"),
  ]
  const web = components[1]
  const ui = components[2]
  assert.equal(componentDepth(web, components), 1)
  assert.equal(componentDepth(ui, components), 2)
  assert.equal(componentDepth(components[3], components), 1)
})

test("components and scopes are ordered deterministically", () => {
  const components = [component("apps/web"), component("."), component("apps/api")]
  assert.deepEqual(
    sortComponents(components).map((item) => item.path),
    [".", "apps/api", "apps/web"]
  )
  const scopes = [
    scope("vitest", "apps/web"),
    scope("pytest", "qa/e2e"),
    scope("playwright", "e2e"),
  ]
  assert.deepEqual(
    sortScopes(scopes).map((item) => item.runner),
    ["playwright", "pytest", "vitest"]
  )
})

test("workspace counts separate scopes, runnable scopes and missing components", () => {
  const workspace: Workspace = {
    schemaVersion: 1,
    id: "ws",
    name: "demo",
    root: "E:/demo",
    scanRoot: "E:/demo",
    gitKind: "none",
    addedAt: "a",
    scannedAt: "b",
    scannerVersion: "v5-scan-1",
    status: "present",
    stale: false,
    envRoot: ".",
    warnings: [],
    stats: { files: 0, dirs: 0, truncated: false, scanDurationMs: 0 },
    components: [
      component("qa/e2e", {
        role: "test-project",
        testScopes: [scope("pytest", "qa/e2e"), scope("playwright", "e2e", false)],
      }),
      component("old", { status: "missing" }),
    ],
  }
  assert.deepEqual(workspaceCounts(workspace), {
    components: 2,
    scopes: 2,
    runnable: 1,
    missing: 1,
  })
  assert.equal(confidenceLabel(0.94), "94%")
  assert.equal(confidenceLabel(Number.NaN), "—")
})

test("run states, result sources and durations have stable labels", () => {
  assert.equal(runnerStateLabel("running"), "运行中")
  assert.equal(runnerStateLabel("timed-out"), "超时")
  assert.equal(runnerStateLabel("no-tests"), "无测试")
  assert.equal(resultSourceLabel("events"), "事件流")
  assert.equal(resultSourceLabel("junit"), "JUnit 降级")
  assert.equal(formatDuration(500), "500 ms")
  assert.equal(formatDuration(1500), "1.5 s")
  assert.equal(formatDuration(65_000), "1m 5s")
  assert.equal(formatDuration(Number.NaN), "—")
})
