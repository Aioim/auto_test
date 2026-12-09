/**
 * Workspace store 的纯逻辑：不依赖 React / Tauri，可直接在 Node 里单测。
 */

import type { CaseIndexMeta, CaseRow } from "../cases/types"
import type {
  CaseFileUnit,
  CasesDelta,
  CasesProjection,
  DataProjection,
  GitProjection,
  RunsProjection,
  WorkspaceDelta,
  WorkspaceFailure,
  WorkspaceState,
  WorkspaceVersions,
} from "./types"

export function emptyCaseMeta(): CaseIndexMeta {
  return {
    generatedAt: "",
    env: "",
    fileCount: 0,
    caseCount: 0,
    pytest: "",
    command: "",
    hasRun: false,
  }
}

export function initialWorkspaceState(): WorkspaceState {
  return {
    phase: "idle",
    source: "none",
    workspaceId: null,
    workspaceVersion: null,
    versions: {},
    cases: null,
    data: null,
    git: null,
    runs: null,
    error: null,
    lastEventAt: 0,
    loadedAt: 0,
    refreshing: false,
    eventCount: 0,
    runsRequested: false,
  }
}

export function failureState(
  failure: WorkspaceFailure,
  phase: WorkspaceState["phase"] = "error"
): WorkspaceState {
  return { ...initialWorkspaceState(), phase, error: failure }
}

export function versionsOf(state: WorkspaceState): Record<string, string> {
  const result: Record<string, string> = {}
  for (const [key, value] of Object.entries(state.versions)) {
    if (typeof value === "string" && value) result[key] = value
  }
  return result
}

function mergeVersions(
  current: WorkspaceVersions,
  incoming: WorkspaceVersions | undefined
): WorkspaceVersions {
  if (!incoming) return current
  return { ...current, ...incoming }
}

function fileMapOf(projection: CasesProjection): Record<string, CaseFileUnit> {
  return { ...projection.files }
}

function applyCasesDelta(
  current: CasesProjection | null,
  delta: CasesDelta
): CasesProjection | null {
  if (!current || delta.full) {
    const files: Record<string, CaseFileUnit> = {}
    for (const [uri, unit] of Object.entries(delta.files)) {
      if (unit) files[uri] = unit
    }
    return {
      version: delta.version,
      generatedAt: delta.generatedAt,
      meta: delta.meta,
      fileOrder: [...delta.fileOrder],
      files,
      warnings: delta.warnings,
      full: true,
    }
  }
  const files = fileMapOf(current)
  for (const [uri, unit] of Object.entries(delta.files)) {
    if (unit === null) delete files[uri]
    else files[uri] = unit
  }
  return {
    version: delta.version,
    generatedAt: delta.generatedAt,
    meta: delta.meta,
    fileOrder: [...delta.fileOrder],
    files,
    warnings: delta.warnings,
  }
}

export interface BootstrapPayload {
  workspaceId: string
  workspaceVersion: string | null
  cases: CasesProjection
  data: DataProjection
  git: GitProjection
}

export function reduceBootstrap(
  state: WorkspaceState,
  payload: BootstrapPayload
): WorkspaceState {
  const now = Date.now()
  return {
    ...state,
    phase: "ready",
    source: "runtime",
    workspaceId: payload.workspaceId,
    workspaceVersion: payload.workspaceVersion,
    versions: {
      cases: payload.cases.version,
      data: payload.data.version,
      git: payload.git.version,
      ...(state.versions.runs ? { runs: state.versions.runs } : {}),
    },
    cases: payload.cases,
    data: payload.data,
    git: payload.git,
    error: null,
    loadedAt: now,
    lastEventAt: now,
    refreshing: false,
  }
}

export function reduceDelta(
  state: WorkspaceState,
  delta: WorkspaceDelta
): WorkspaceState {
  if (!state.workspaceId || delta.workspaceId !== state.workspaceId) {
    return state
  }
  const kinds = delta.kinds ?? {}
  const cases = kinds.cases ? applyCasesDelta(state.cases, kinds.cases) : state.cases
  const data: DataProjection | null = kinds.data ?? state.data
  const git: GitProjection | null = kinds.git ?? state.git
  const runs: RunsProjection | null = kinds.runs ?? state.runs
  const now = Date.now()
  return {
    ...state,
    phase: "ready",
    source: "runtime",
    workspaceVersion: delta.workspaceVersion || state.workspaceVersion,
    versions: mergeVersions(state.versions, delta.versions),
    cases,
    data,
    git,
    runs,
    // A successful delta proves the data source recovered; keeping the old
    // error banner made transient failures look permanent.
    error: null,
    lastEventAt: now,
    eventCount: state.eventCount + 1,
    refreshing: false,
  }
}

export function markRefreshing(state: WorkspaceState): WorkspaceState {
  return { ...state, refreshing: true, error: null }
}

export function markError(
  state: WorkspaceState,
  failure: WorkspaceFailure
): WorkspaceState {
  return { ...state, error: failure, refreshing: false }
}

export function markRunsRequested(state: WorkspaceState): WorkspaceState {
  return { ...state, runsRequested: true }
}

export function withRuns(
  state: WorkspaceState,
  runs: RunsProjection
): WorkspaceState {
  return {
    ...state,
    runs,
    runsRequested: true,
    versions: { ...state.versions, runs: runs.version },
  }
}

export function selectRows(state: WorkspaceState): CaseRow[] {
  const cases = state.cases
  if (!cases) return []
  const order =
    cases.fileOrder.length > 0
      ? cases.fileOrder
      : Object.keys(cases.files).sort()
  const rows: CaseRow[] = []
  for (const uri of order) {
    const unit = cases.files[uri]
    if (unit) rows.push(...unit.rows)
  }
  return rows
}

export function selectCaseMeta(state: WorkspaceState): CaseIndexMeta {
  return state.cases?.meta ?? emptyCaseMeta()
}

export function selectDataGroups(state: WorkspaceState) {
  return state.data?.groups ?? []
}

export function selectGitFiles(state: WorkspaceState) {
  return state.git?.files ?? {}
}
