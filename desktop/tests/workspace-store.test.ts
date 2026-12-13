/**
 * Workspace store 纯逻辑单测（不启动 React / Tauri）。
 *
 * 运行：`npm run test:workspace`。
 */

import assert from "node:assert/strict"
import test from "node:test"

import {
  applyWorkspaceDelta,
  changedKinds,
  emptyCaseMeta,
  failureState,
  initialWorkspaceState,
  phaseForFailure,
  reduceBootstrap,
  selectRows,
  shouldBootstrapWorkspace,
  versionsOf,
  withCases,
  withData,
  withGit,
  withRuns,
} from "../src/features/workspace/store-core.ts"
import type {
  CaseFileUnit,
  CasesProjection,
  DataFileSlice,
  DataPayload,
  DataProjection,
  GitProjection,
  RunsProjection,
  WorkspaceDelta,
  WorkspaceState,
} from "../src/features/workspace/types.ts"
import type { RawDataGroup } from "../src/features/catalog/types.ts"

function caseUnit(uri: string, version: string, ids: string[]): CaseFileUnit {
  return {
    uri,
    version,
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
  }
}

function dataGroup(file: string, name: string, position = 1): RawDataGroup {
  return {
    file,
    group: name,
    position,
    form: "list",
    desc: "",
    rowCount: 0,
    labels: [],
    secretPaths: [],
    issues: [],
    fields: [],
    bindings: [],
    bindingsKnown: false,
    sources: ["beta"],
  }
}

function dataPayload(
  version = "data-v1",
  files: Record<string, DataFileSlice> = {}
): DataPayload {
  return {
    version,
    generatedAt: "2026-01-01T00:00:00+08:00",
    meta: { fileCount: Object.keys(files).length, groupCount: 0, rowCount: 0 },
    fileOrder: Object.keys(files),
    files,
    warnings: [],
  }
}

function dataProjection(
  version = "data-v1",
  files: Record<string, DataFileSlice> = {}
): DataProjection {
  const payload = dataPayload(version, files)
  return {
    ...payload,
    groups: payload.fileOrder.flatMap((relative) => files[relative].groups),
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

function runsProjection(version = "runs-v1"): RunsProjection {
  return {
    version,
    generatedAt: "",
    index: {
      generatedAt: "",
      source: {
        kind: "ledger",
        dir: "",
        resultFiles: 0,
        containerFiles: 0,
        results: 0,
        runs: 0,
        gapSeconds: 600,
        maxRuns: 50,
      },
      repo: { branch: null, commit: null, generatedAt: null },
      runs: [],
      notes: [],
    },
    warnings: [],
  }
}

function delta(overrides: Partial<WorkspaceDelta> = {}): WorkspaceDelta {
  return {
    workspaceId: "ws-1",
    workspaceVersion: "cases:v2-data:v1",
    ts: "2026-01-01T00:00:01+08:00",
    reason: "watch",
    versions: { cases: "v2" },
    changed: { cases: true },
    ...overrides,
  }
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

test("failure phases separate a missing project from a missing channel", () => {
  // No project is an empty state, not a provider failure: the same panel used
  // to demand a project while claiming the data channel was down.
  assert.equal(phaseForFailure("E_PROJECT_NOT_FOUND"), "unconfigured")
  assert.equal(phaseForFailure("E_NO_PROVIDER"), "unavailable")
  assert.equal(phaseForFailure("E_PARSE"), "error")

  const state = failureState(
    { code: "E_PROJECT_NOT_FOUND", stage: "resolve", message: "尚未打开项目" },
    phaseForFailure("E_PROJECT_NOT_FOUND")
  )
  assert.equal(state.phase, "unconfigured")
  assert.equal(state.workspaceId, null)
  assert.equal(state.error?.code, "E_PROJECT_NOT_FOUND")
})

test("a data reload replaces the projection and keeps other domains", () => {
  const state = bootstrapState()
  const next = withData(
    state,
    dataPayload("data-v2", {
      "a.yaml": { version: "a2", groups: [dataGroup("a.yaml", "ga")] },
    })
  )
  assert.equal(next.data?.version, "data-v2")
  assert.deepEqual(next.data?.fileOrder, ["a.yaml"])
  assert.equal(next.data?.groups.length, 1)
  assert.equal(next.cases?.version, "cases-v1")
  assert.equal(next.git?.version, "git-v1")
  assert.equal(next.versions.data, "data-v2")
  assert.equal(next.phase, "ready")
})

test("a reload at the same version reuses the previous slices", () => {
  const state = reduceBootstrap(initialWorkspaceState(), {
    workspaceId: "ws-1",
    workspaceVersion: "workspace-v1",
    data: dataProjection("data-v1", {
      "a.yaml": { version: "a1", groups: [dataGroup("a.yaml", "ga")] },
    }),
  })
  const next = withData(state, dataPayload("data-v1", {}))
  // Same version means the sidecar had nothing new to say: the page keeps its
  // group objects (selection, filters and scroll position survive).
  assert.equal(next.data?.files, state.data?.files)
  assert.equal(next.data?.groups, state.data?.groups)
  assert.equal(next.data?.fileOrder, state.data?.fileOrder)
  assert.equal(next.data?.groups.length, 1)
})

test("a delta only moves versions and counts as one event", () => {
  const state = bootstrapState()
  const next = applyWorkspaceDelta(state, delta())
  assert.equal(next.versions.cases, "v2")
  assert.equal(next.versions.data, "data-v1")
  assert.equal(next.versions.git, "git-v1")
  assert.equal(next.workspaceVersion, "cases:v2-data:v1")
  assert.equal(next.eventCount, state.eventCount + 1)
  // The projection itself is untouched: the store refetches it.
  assert.equal(next.cases, state.cases)
  assert.equal(next.data, state.data)
})

test("changedKinds reports the named domains in page order", () => {
  assert.deepEqual(changedKinds(delta()), ["cases"])
  assert.deepEqual(
    changedKinds(delta({ changed: { data: true, cases: true, git: true } })),
    ["cases", "data", "git"]
  )
  assert.deepEqual(changedKinds(delta({ changed: {} })), [])
  assert.deepEqual(changedKinds(delta({ changed: { cases: false } })), [])
})

test("a delta from another workspace is ignored", () => {
  const state = bootstrapState()
  const next = applyWorkspaceDelta(state, delta({ workspaceId: "ws-other", changed: {} }))
  assert.equal(next, state)
})

test("a delta never clears the manual-refresh flag", () => {
  const state = { ...bootstrapState(), refreshing: true }
  const next = applyWorkspaceDelta(state, delta())
  assert.equal(next.refreshing, true)
})

test("a runs reload clears its own error but keeps a data-owned one", () => {
  const runsFailure = {
    code: "E_IO" as const,
    stage: "runs",
    message: "runs failed",
    detail: null,
  }
  const recovered = withRuns(
    { ...bootstrapState(), error: runsFailure, runsError: runsFailure },
    runsProjection()
  )
  assert.equal(recovered.error, null)
  assert.equal(recovered.runsError, null)
  assert.equal(recovered.runs?.version, "runs-v1")

  const dataFailure = {
    code: "E_PARSE" as const,
    stage: "data",
    message: "data failed",
    detail: null,
  }
  const stillBroken = withRuns(
    { ...bootstrapState(), error: dataFailure },
    runsProjection()
  )
  assert.equal(stillBroken.error, dataFailure)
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

test("a successful data reload clears a data-owned error but keeps a cases error", () => {
  const dataFailure = {
    code: "E_IO" as const,
    stage: "semantic",
    message: "data failed",
    detail: null,
  }
  const casesFailure = {
    code: "E_PARSE" as const,
    stage: "semantic",
    message: "cases failed",
    detail: null,
  }
  const recovered = withData({ ...bootstrapState(), error: dataFailure }, dataPayload("data-v2"))
  assert.equal(recovered.error, null)

  const stillBroken = withData(
    { ...bootstrapState(), error: casesFailure, casesError: casesFailure },
    dataPayload("data-v2")
  )
  assert.equal(stillBroken.error, casesFailure)
  assert.equal(stillBroken.casesError, casesFailure)
})

function runEntry(id: string, key: string, status: "passed" | "failed" | "skipped") {
  return {
    id,
    index: 1,
    label: "tests",
    status: "passed" as const,
    startedAt: "2026-01-01T00:00:00+08:00",
    finishedAt: "2026-01-01T00:00:01+08:00",
    durationMs: 1000,
    env: null,
    command: null,
    git: null,
    passRate: 100,
    counts: { total: 1, passed: 1, failed: 0, skipped: 0, unknown: 0 },
    suites: [],
    artifacts: { text: 0, image: 0, other: 0, bytes: 0 },
    source: { kind: "ledger", dir: "", resultFiles: 0 },
    cases: [
      {
        id: key,
        name: key,
        title: key,
        fullName: key,
        historyId: null,
        file: "tests/a.py",
        suite: "tests/a.py",
        parentSuite: null,
        subSuite: null,
        status,
        severity: null,
        owner: null,
        epic: null,
        description: null,
        durationMs: 20,
        startedAt: "",
        message: null,
        messageTruncated: false,
        trace: null,
        traceTruncated: false,
        stdout: null,
        stdoutTruncated: false,
        attachments: [],
        steps: [],
        fixtures: [],
        params: [],
        links: [],
        tags: [],
        feature: null,
        story: null,
        layer: null,
        thread: null,
        fileSource: "",
      },
    ],
  }
}

test("case rows take their data binding from the data projection", () => {
  const binding = {
    testFile: "tests/a.py",
    className: "",
    testName: "test_a",
    markerLine: 3,
    params: ["name"],
    fixtures: [],
  }
  const state: WorkspaceState = {
    ...bootstrapState(),
    data: dataProjection("data-v2", {
      "cases.yaml": {
        version: "c1",
        groups: [
          {
            ...dataGroup("cases.yaml", "api"),
            fields: ["name"],
            bindings: [binding],
            bindingsKnown: true,
          },
        ],
      },
    }),
  }
  const rows = selectRows(state)
  const caseA = rows.find((row) => row.id === "tests/a.py::test_a")
  const caseB = rows.find((row) => row.id === "tests/b.py::test_b")
  assert.equal(caseA?.data?.file, "cases.yaml")
  assert.equal(caseA?.data?.group, "api")
  assert.deepEqual(caseA?.data?.fields, ["name"])
  assert.equal(caseB?.data, null)
})

test("case rows merge the newest ledger result per case", () => {
  const state: WorkspaceState = {
    ...bootstrapState(),
    runs: {
      ...runsProjection("runs-v3"),
      index: {
        ...runsProjection().index,
        runs: [
          runEntry("run-2", "tests/a.py::test_a", "failed"),
          runEntry("run-1", "tests/a.py::test_a", "passed"),
          runEntry("run-1", "tests/b.py::test_b", "skipped"),
        ],
      },
    },
  }
  const rows = selectRows(state)
  const a = rows.find((row) => row.id === "tests/a.py::test_a")
  const b = rows.find((row) => row.id === "tests/b.py::test_b")
  assert.equal(a?.lastRun?.state, "failed")
  assert.equal(b?.lastRun?.state, "skipped")
  assert.equal(a?.lastRun?.durationMs, 20)
})

test("shouldBootstrapWorkspace keeps a ready workspace on the same root", () => {
  assert.equal(
    shouldBootstrapWorkspace({
      root: "E:/p",
      activeRoot: "E:/p",
      workspaceId: "w1",
      phase: "ready",
    }),
    false
  )
  assert.equal(
    shouldBootstrapWorkspace({
      root: "E:/p",
      activeRoot: "E:/p",
      workspaceId: "w1",
      phase: "building",
    }),
    false
  )
})

test("shouldBootstrapWorkspace reopens the same project when forced", () => {
  // 保存配置 / 手动重开同一个项目：根没变，但 sidecar 已是新工作区。
  assert.equal(
    shouldBootstrapWorkspace({
      root: "E:/p",
      activeRoot: "E:/p",
      workspaceId: "w1",
      phase: "ready",
      force: true,
    }),
    true
  )
})

test("shouldBootstrapWorkspace retries failed, unopened or different roots", () => {
  const base = {
    root: "E:/p",
    activeRoot: "E:/p",
    workspaceId: "w1",
    phase: "ready" as const,
  }
  assert.equal(shouldBootstrapWorkspace({ ...base, phase: "error" }), true)
  assert.equal(shouldBootstrapWorkspace({ ...base, workspaceId: null }), true)
  assert.equal(shouldBootstrapWorkspace({ ...base, root: "E:/q" }), true)
  assert.equal(shouldBootstrapWorkspace({ ...base, root: null }), true)
})
