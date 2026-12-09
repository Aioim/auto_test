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
    casesError: null,
    gitError: null,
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
  // A file-level push delta is not a baseline. Applying it when cases have not
  // been loaded yet would expose one changed file as the complete case index;
  // the caller will fetch the full projection instead.
  if (!current && !delta.full) return null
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
    // A merge keeps the current baseline's completeness. It must not turn a
    // partial projection into a full one or vice versa.
    full: current.full,
  }
}

export interface BootstrapPayload {
  workspaceId: string
  workspaceVersion: string | null
  /** The only eager projection: the data page is the first screen. */
  data: DataProjection
}

/**
 * First usable state: the data list is ready, cases/Git are still loading.
 * Keeping the other projections null lets pages render a loading state instead
 * of pretending the workspace has zero cases or a clean Git tree.
 */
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
      data: payload.data.version,
      ...(state.versions.runs ? { runs: state.versions.runs } : {}),
    },
    data: payload.data,
    cases: null,
    git: null,
    error: null,
    casesError: null,
    gitError: null,
    loadedAt: now,
    lastEventAt: now,
    refreshing: false,
  }
}

function clearDomainError(
  state: WorkspaceState,
  domainError: WorkspaceFailure | null
): WorkspaceFailure | null {
  // Only clear the global banner if it belongs to this background task. A
  // successful cases load must not hide a Git failure (or vice versa).
  return domainError && state.error === domainError ? null : state.error
}

/** Merge a cases projection that arrived after the data-first bootstrap. */
export function withCases(
  state: WorkspaceState,
  cases: CasesProjection
): WorkspaceState {
  return {
    ...state,
    cases,
    versions: { ...state.versions, cases: cases.version },
    error: clearDomainError(state, state.casesError),
    casesError: null,
    loadedAt: state.loadedAt || Date.now(),
    lastEventAt: Date.now(),
  }
}

/** Merge the Git projection that arrived after the data-first bootstrap. */
export function withGit(
  state: WorkspaceState,
  git: GitProjection
): WorkspaceState {
  return {
    ...state,
    git,
    versions: { ...state.versions, git: git.version },
    error: clearDomainError(state, state.gitError),
    gitError: null,
    loadedAt: state.loadedAt || Date.now(),
    lastEventAt: Date.now(),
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
  const casesRecovered = Boolean(kinds.cases && cases)
  const gitRecovered = Boolean(kinds.git)
  const clearsGlobalError =
    (Boolean(kinds.data) &&
      state.error !== state.casesError &&
      state.error !== state.gitError) ||
    (casesRecovered && state.error === state.casesError) ||
    (gitRecovered && state.error === state.gitError)
  const now = Date.now()
  return {
    ...state,
    // A cases/Git delta can arrive while the data bootstrap is still in
    // flight. Do not mount the data page with a null projection; the first
    // successful data projection (response or delta) promotes the phase.
    phase: data ? "ready" : state.phase,
    source: "runtime",
    workspaceVersion: delta.workspaceVersion || state.workspaceVersion,
    versions: mergeVersions(state.versions, delta.versions),
    cases,
    data,
    git,
    runs,
    // A cases delta is the only proof that the lazy case index recovered. A
    // partial delta that was ignored (no baseline yet) must keep the error.
    casesError: casesRecovered ? null : state.casesError,
    gitError: gitRecovered ? null : state.gitError,
    // A data delta proves the data source recovered; a cases/Git delta only
    // clears the matching lazy error.
    error: clearsGlobalError ? null : state.error,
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
