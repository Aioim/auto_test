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
  withCases,
  withGit,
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
  const dataFirst = reduceBootstrap(initialWorkspaceState(), {
    workspaceId: "ws-1",
    workspaceVersion: "workspace-v1",
    data: dataProjection(),
  })
  const withCasesLoaded = withCases(
    dataFirst,
    casesProjection({
      "tests/a.py": caseUnit("tests/a.py", "a1", ["tests/a.py::test_a"]),
      "tests/b.py": caseUnit("tests/b.py", "b1", ["tests/b.py::test_b"]),
    })
  )
  return withGit(withCasesLoaded, gitProjection())
}

test("data-first bootstrap becomes ready before cases and Git", () => {
  const state = reduceBootstrap(initialWorkspaceState(), {
    workspaceId: "ws-1",
    workspaceVersion: "workspace-v1",
    data: dataProjection(),
  })
  assert.equal(state.phase, "ready")
  assert.equal(state.source, "runtime")
  assert.equal(state.workspaceId, "ws-1")
  assert.deepEqual(state.versions, { data: "data-v1" })
  assert.equal(state.cases, null)
  assert.equal(state.git, null)
  assert.deepEqual(versionsOf(state), { data: "data-v1" })
  assert.equal(selectRows(state).length, 0)
})

test("background cases/git merge without touching the data projection", () => {
  const dataFirst = reduceBootstrap(initialWorkspaceState(), {
    workspaceId: "ws-1",
    workspaceVersion: "workspace-v1",
    data: dataProjection(),
  })
  const cases = casesProjection({
    "tests/a.py": caseUnit("tests/a.py", "a1", ["tests/a.py::test_a"]),
  })
  const withCaseData = withCases(dataFirst, cases)
  const withGitData = withGit(withCaseData, gitProjection())
  assert.equal(withGitData.data?.version, "data-v1")
  assert.equal(withGitData.cases?.version, "cases-v1")
  assert.equal(withGitData.git?.version, "git-v1")
  assert.deepEqual(withGitData.versions, {
    data: "data-v1",
    cases: "cases-v1",
    git: "git-v1",
  })
  assert.equal(selectRows(withGitData).length, 1)
})

test("bootstrap fills versions and ready state", () => {
  const state = bootstrapState()
  assert.equal(state.phase, "ready")
  assert.equal(state.source, "runtime")
  assert.equal(state.workspaceId, "ws-1")
  assert.deepEqual(state.versions, { data: "data-v1", cases: "cases-v1", git: "git-v1" })
  assert.deepEqual(versionsOf(state), { data: "data-v1", cases: "cases-v1", git: "git-v1" })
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

test("cases delta before the data baseline does not mount an empty data page", () => {
  const connecting = {
    ...initialWorkspaceState(),
    phase: "building" as const,
    workspaceId: "ws-1",
  }
  const next = reduceDelta(connecting, {
    workspaceId: "ws-1",
    workspaceVersion: "workspace-v1",
    ts: "",
    reason: "watch",
    versions: { cases: "cases-v1" },
    kinds: {
      cases: casesProjection({
        "tests/a.py": caseUnit("tests/a.py", "a1", ["tests/a.py::test_a"]),
      }),
    },
    warnings: [],
  })
  assert.equal(next.phase, "building")
  assert.equal(next.data, null)
  assert.equal(next.cases?.version, "cases-v1")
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

test("a successful data delta clears a stale error", () => {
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
    versions: { data: "data-v2" },
    kinds: { data: dataProjection("data-v2") },
    warnings: [],
  })
  assert.equal(next.error, null)
})

test("a partial cases delta before the baseline is ignored", () => {
  const state = {
    ...initialWorkspaceState(),
    phase: "building" as const,
    workspaceId: "ws-1",
  }
  const partial = {
    ...casesProjection({
      "tests/a.py": caseUnit("tests/a.py", "a1", ["tests/a.py::test_a"]),
    }),
    full: false,
  }
  const next = reduceDelta(state, {
    workspaceId: "ws-1",
    workspaceVersion: "workspace-v1",
    ts: "",
    reason: "watch",
    versions: { cases: "cases-v1" },
    kinds: { cases: partial },
    warnings: [],
  })
  assert.equal(next.cases, null)

  const failure = {
    code: "E_IO" as const,
    stage: "semantic",
    message: "cases failed",
    detail: null,
  }
  const nextWithError = reduceDelta(
    { ...state, error: failure, casesError: failure },
    {
      workspaceId: "ws-1",
      workspaceVersion: "workspace-v1",
      ts: "",
      reason: "watch",
      versions: { cases: "cases-v1" },
      kinds: { cases: partial },
      warnings: [],
    }
  )
  assert.equal(nextWithError.cases, null)
  assert.equal(nextWithError.casesError, failure)
  assert.equal(nextWithError.error, failure)
})

test("background loads only clear their own global error", () => {
  const failure = {
    code: "E_IO" as const,
    stage: "semantic",
    message: "cases failed",
    detail: null,
  }
  const state = {
    ...bootstrapState(),
    error: failure,
    casesError: failure,
  }
  const gitLoaded = withGit(state, gitProjection("git-v2"))
  assert.equal(gitLoaded.error, failure)
  assert.equal(gitLoaded.casesError, failure)
  const casesLoaded = withCases(state, casesProjection({}, "cases-v2"))
  assert.equal(casesLoaded.error, null)
  assert.equal(casesLoaded.casesError, null)

  const gitFailure = { ...failure, message: "git failed" }
  const gitFailedState = {
    ...bootstrapState(),
    error: gitFailure,
    gitError: gitFailure,
  }
  const casesAfterGitFailure = withCases(
    gitFailedState,
    casesProjection({}, "cases-v2")
  )
  assert.equal(casesAfterGitFailure.error, gitFailure)
  assert.equal(casesAfterGitFailure.gitError, gitFailure)
  const gitLoadedAgain = withGit(gitFailedState, gitProjection("git-v2"))
  assert.equal(gitLoadedAgain.error, null)
  assert.equal(gitLoadedAgain.gitError, null)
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
