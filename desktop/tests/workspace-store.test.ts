/**
 * Workspace store 纯逻辑单测（不启动 React / Tauri）。
 *
 * 运行：`npm run test:workspace`。
 */

import assert from "node:assert/strict"
import test from "node:test"

import {
  emptyCaseMeta,
  initialWorkspaceState,
  reduceBootstrap,
  reduceDelta,
  selectRows,
  versionsOf,
} from "../src/features/workspace/store-core.ts"
import type {
  CaseFileUnit,
  CasesProjection,
  DataProjection,
  GitProjection,
  WorkspaceDelta,
} from "../src/features/workspace/types.ts"

function caseUnit(uri: string, version: string, ids: string[]): CaseFileUnit {
  return {
    uri,
    version,
    sourceHash: `hash-${version}`,
    rows: ids.map((id) => ({
      id,
      file: uri,
      line: 1,
      defLine: [],
      className: null,
      func: id.split("::").pop() ?? id,
      param: null,
      title: id,
      doc: null,
      markers: [],
      feature: null,
      story: null,
      severity: "normal",
      skip: null,
      data: null,
      fixtures: [],
      decorators: [],
      signature: "()",
      lastRun: null,
    })),
    ranges: {},
  }
}

function casesProjection(files: Record<string, CaseFileUnit>, version = "cases-v1"): CasesProjection {
  return {
    version,
    generatedAt: "2026-01-01T00:00:00+08:00",
    meta: { ...emptyCaseMeta(), caseCount: Object.keys(files).length, fileCount: Object.keys(files).length },
    fileOrder: Object.keys(files),
    files,
    warnings: [],
    full: true,
  }
}

function dataProjection(version = "data-v1"): DataProjection {
  return {
    version,
    generatedAt: "2026-01-01T00:00:00+08:00",
    groups: [],
    files: {},
    warnings: [],
    full: true,
  }
}

function gitProjection(version = "git-v1"): GitProjection {
  return {
    version,
    generatedAt: "2026-01-01T00:00:00+08:00",
    repo: {
      available: false,
      error: null,
      name: "",
      url: null,
      branch: "unknown",
      detached: false,
      head: null,
      upstream: null,
      ahead: 0,
      behind: 0,
      remoteRef: null,
      remoteBranch: null,
      headMerged: false,
      dirty: false,
      generatedAt: "",
      gitVersion: null,
    },
    files: {},
    warnings: [],
    full: true,
  }
}

function bootstrapState() {
  return reduceBootstrap(initialWorkspaceState(), {
    workspaceId: "ws-1",
    workspaceVersion: "workspace-v1",
    cases: casesProjection({
      "tests/a.py": caseUnit("tests/a.py", "a1", ["tests/a.py::test_a"]),
      "tests/b.py": caseUnit("tests/b.py", "b1", ["tests/b.py::test_b"]),
    }),
    data: dataProjection(),
    git: gitProjection(),
  })
}

test("bootstrap fills versions and ready state", () => {
  const state = bootstrapState()
  assert.equal(state.phase, "ready")
  assert.equal(state.source, "runtime")
  assert.equal(state.workspaceId, "ws-1")
  assert.deepEqual(state.versions, { cases: "cases-v1", data: "data-v1", git: "git-v1" })
  assert.deepEqual(versionsOf(state), { cases: "cases-v1", data: "data-v1", git: "git-v1" })
  assert.equal(selectRows(state).length, 2)
})

test("cases delta merges only changed files and keeps order", () => {
  const state = bootstrapState()
  const delta: WorkspaceDelta = {
    workspaceId: "ws-1",
    workspaceVersion: "workspace-v2",
    ts: "2026-01-01T00:00:01+08:00",
    reason: "watch",
    versions: { cases: "cases-v2" },
    kinds: {
      cases: {
        version: "cases-v2",
        generatedAt: "2026-01-01T00:00:01+08:00",
        meta: { ...emptyCaseMeta(), caseCount: 2, fileCount: 2 },
        fileOrder: ["tests/a.py", "tests/b.py"],
        files: { "tests/a.py": caseUnit("tests/a.py", "a2", ["tests/a.py::test_a", "tests/a.py::test_a2"]) },
        warnings: [],
      },
    },
  }
  const next = reduceDelta(state, delta)
  assert.equal(next.cases?.version, "cases-v2")
  assert.equal(next.cases?.files["tests/a.py"]?.rows.length, 2)
  assert.equal(next.cases?.files["tests/b.py"]?.version, "b1")
  assert.equal(selectRows(next).length, 3)
  assert.equal(next.workspaceVersion, "workspace-v2")
  assert.equal(next.eventCount, 1)
})

test("cases delta removes a file when the unit is null", () => {
  const state = bootstrapState()
  const delta: WorkspaceDelta = {
    workspaceId: "ws-1",
    workspaceVersion: "workspace-v2",
    ts: "",
    reason: "watch",
    versions: { cases: "cases-v2" },
    kinds: {
      cases: {
        version: "cases-v2",
        generatedAt: "",
        meta: { ...emptyCaseMeta(), caseCount: 1, fileCount: 1 },
        fileOrder: ["tests/a.py"],
        files: { "tests/b.py": null },
        warnings: [],
      },
    },
  }
  const next = reduceDelta(state, delta)
  assert.deepEqual(Object.keys(next.cases?.files ?? {}), ["tests/a.py"])
  assert.equal(selectRows(next).length, 1)
})

test("full cases delta replaces removed files instead of merging", () => {
  const state = bootstrapState()
  const delta: WorkspaceDelta = {
    workspaceId: "ws-1",
    workspaceVersion: "workspace-v2",
    ts: "",
    reason: "sync",
    versions: { cases: "cases-v2" },
    kinds: {
      cases: {
        ...casesProjection(
          { "tests/c.py": caseUnit("tests/c.py", "c1", ["tests/c.py::test_c"]) },
          "cases-v2"
        ),
      },
    },
  }
  const next = reduceDelta(state, delta)
  assert.deepEqual(Object.keys(next.cases?.files ?? {}), ["tests/c.py"])
})

test("delta from another workspace is ignored", () => {
  const state = bootstrapState()
  const next = reduceDelta(state, {
    workspaceId: "ws-other",
    workspaceVersion: "x",
    ts: "",
    reason: "watch",
    versions: { cases: "other" },
    kinds: {},
    warnings: [],
  })
  assert.equal(next, state)
})

test("a successful delta clears a stale error", () => {
  const state = {
    ...bootstrapState(),
    error: {
      code: "E_IO" as const,
      stage: "semantic",
      message: "transient",
      detail: null,
    },
  }
  const next = reduceDelta(state, {
    workspaceId: "ws-1",
    workspaceVersion: "workspace-v2",
    ts: "",
    reason: "watch",
    versions: {},
    kinds: {},
    warnings: [],
  })
  assert.equal(next.error, null)
})

test("data/git/runs deltas replace the whole domain", () => {
  const state = bootstrapState()
  const next = reduceDelta(state, {
    workspaceId: "ws-1",
    workspaceVersion: "workspace-v2",
    ts: "",
    reason: "watch",
    versions: { data: "data-v2", git: "git-v2" },
    kinds: { data: dataProjection("data-v2"), git: gitProjection("git-v2") },
    warnings: [],
  })
  assert.equal(next.data?.version, "data-v2")
  assert.equal(next.git?.version, "git-v2")
  assert.equal(next.cases?.version, "cases-v1")
})
