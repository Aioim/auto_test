/**
 * Workspace store 的纯逻辑：不依赖 React / Tauri，可直接在 Node 里单测。
 */

import type { CaseDataBinding, CaseIndexMeta, CaseRow, CaseRun } from "../cases/types"
import type { RawDataGroup } from "../catalog/types"
import type {
  BuildInfo,
  CasesProjection,
  DataFileSlice,
  DataPayload,
  DataProjection,
  GitProjection,
  ProjectionKind,
  RunsProjection,
  WorkspaceDelta,
  WorkspaceFailure,
  WorkspaceState,
  WorkspaceVersions,
} from "./types"

export function emptyCaseMeta(): CaseIndexMeta {
  return {
    fileCount: 0,
    caseCount: 0,
  }
}

export function initialWorkspaceState(): WorkspaceState {
  return {
    phase: "idle",
    source: "none",
    workspaceId: null,
    workspaceVersion: null,
    versions: {},
    available: null,
    engine: null,
    roots: [],
    builds: {},
    cases: null,
    data: null,
    git: null,
    runs: null,
    error: null,
    casesError: null,
    gitError: null,
    runsError: null,
    lastEventAt: 0,
    loadedAt: 0,
    refreshing: false,
    eventCount: 0,
    runsRequested: false,
  }
}

/**
 * 是否需要（重新）打开工作区。
 *
 * 同一个根、工作区已就绪时不必重复打开（「最近项目」刷新会反复触发它）。
 * 但「重新打开同一个项目」必须例外（`force`）：保存项目配置或用「打开项目」
 * 重开之后，sidecar 里已经是按新配置建的工作区，前端若继续用旧投影，就会停在
 * 旧的空列表上——看起来像“配置了却加载不出来”。
 */
export function shouldBootstrapWorkspace(input: {
  root: string | null
  activeRoot: string | null
  workspaceId: string | null
  phase: WorkspaceState["phase"]
  force?: boolean
}): boolean {
  if (input.force) return true
  if (input.root === null) return true
  if (input.root !== input.activeRoot) return true
  if (input.workspaceId === null) return true
  return !["ready", "building", "connecting"].includes(input.phase)
}

export function failureState(
  failure: WorkspaceFailure,
  phase: WorkspaceState["phase"] = "error"
): WorkspaceState {
  return { ...initialWorkspaceState(), phase, error: failure }
}

/**
 * Shell phase for a failure.
 *
 * `E_NO_PROVIDER` means there is no channel at all (browser preview, sidecar
 * down); `E_PROJECT_NOT_FOUND` means the channel answered but nothing is open.
 * Those two used to collapse into one "数据通道不可用" page, which sent users
 * looking for a channel problem when they only had to open a project.
 */
export function phaseForFailure(
  code: WorkspaceFailure["code"]
): WorkspaceState["phase"] {
  if (code === "E_NO_PROVIDER") return "unavailable"
  if (code === "E_PROJECT_NOT_FOUND") return "unconfigured"
  return "error"
}

/** Merge per-domain build state; a build update never implies data readiness. */
function mergeBuilds(
  current: Record<string, BuildInfo>,
  incoming: BuildInfo[] | undefined
): Record<string, BuildInfo> {
  if (!incoming || incoming.length === 0) return current
  const next = { ...current }
  for (const build of incoming) {
    if (build && typeof build.domain === "string") next[build.domain] = build
  }
  return next
}

export function applyBuild(state: WorkspaceState, build: BuildInfo): WorkspaceState {
  return { ...state, builds: mergeBuilds(state.builds, [build]) }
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

export interface BootstrapPayload {
  workspaceId: string
  workspaceVersion: string | null
  /** The only eager projection: the data page is the first screen. */
  data: DataPayload
}

/** Flatten the per-file slices into the single list the page renders. */
export function flattenDataGroups(
  fileOrder: string[],
  files: Record<string, DataFileSlice>
): RawDataGroup[] {
  const groups: RawDataGroup[] = []
  for (const relative of fileOrder) {
    const slice = files[relative]
    if (slice) groups.push(...slice.groups)
  }
  return groups
}

/** Turn a full `workspace.get(data)` payload into the state shape the page reads. */
export function normalizeDataProjection(payload: DataPayload): DataProjection {
  const files = payload.files ?? {}
  const fileOrder =
    payload.fileOrder && payload.fileOrder.length > 0
      ? [...payload.fileOrder]
      : Object.keys(files).sort()
  return {
    version: payload.version,
    generatedAt: payload.generatedAt,
    meta: payload.meta,
    fileOrder,
    files,
    groups: flattenDataGroups(fileOrder, files),
    warnings: payload.warnings ?? [],
  }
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
  const data = normalizeDataProjection(payload.data)
  return {
    ...state,
    phase: "ready",
    source: "runtime",
    workspaceId: payload.workspaceId,
    workspaceVersion: payload.workspaceVersion,
    versions: {
      data: data.version,
      ...(state.versions.runs ? { runs: state.versions.runs } : {}),
    },
    data,
    cases: null,
    git: null,
    runs: null,
    error: null,
    casesError: null,
    gitError: null,
    runsError: null,
    loadedAt: now,
    lastEventAt: now,
    refreshing: false,
  }
}

/**
 * Merge a data projection that arrived after the bootstrap (reload / push).
 *
 * The sidecar always ships a complete projection, so this replaces the domain
 * as a whole; only the objects of unchanged files are reused so the data page
 * keeps its selection, filters and scroll position.
 */
export function withData(
  state: WorkspaceState,
  payload: DataPayload
): WorkspaceState {
  const next = normalizeDataProjection(payload)
  const previous = state.data
  if (previous && previous.version === next.version) {
    next.files = previous.files
    next.groups = previous.groups
    next.fileOrder = previous.fileOrder
  }
  return {
    ...state,
    phase: "ready",
    source: "runtime",
    data: next,
    versions: { ...state.versions, data: next.version },
    // 一次成功的 data 投影证明数据源已恢复；cases/Git 的失败各自保留。
    error: clearDataError(state),
    loadedAt: state.loadedAt || Date.now(),
    lastEventAt: Date.now(),
  }
}

/** 清掉“属于数据域”的全局错误；其它域的后台错误不受影响。 */
function clearDataError(state: WorkspaceState): WorkspaceFailure | null {
  if (!state.error) return null
  const ownedByAnotherDomain =
    state.error === state.casesError ||
    state.error === state.gitError ||
    state.error === state.runsError
  return ownedByAnotherDomain ? state.error : null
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

/**
 * Apply a v2 delta: versions move, nothing is merged.
 *
 * `changed` only says *which* domains moved; the caller refetches those domains
 * through `workspace.get`. Keeping the delta this small means there is exactly
 * one projection shape in the protocol.
 */
export function applyWorkspaceDelta(
  state: WorkspaceState,
  delta: WorkspaceDelta
): WorkspaceState {
  if (!state.workspaceId || delta.workspaceId !== state.workspaceId) {
    return state
  }
  return {
    ...state,
    workspaceVersion: delta.workspaceVersion || state.workspaceVersion,
    versions: mergeVersions(state.versions, delta.versions),
    lastEventAt: Date.now(),
    eventCount: state.eventCount + 1,
  }
}

/** 本次 delta 里真正变化的域，按固定顺序去重。 */
export function changedKinds(delta: WorkspaceDelta): ProjectionKind[] {
  const order: ProjectionKind[] = ["cases", "data", "git", "runs"]
  return order.filter((kind) => delta.changed?.[kind] === true)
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
    error: clearDomainError(state, state.runsError),
    runsError: null,
  }
}

/**
 * 每个用例最近一次有结果的状态，来自运行账本的 `run.cases`。
 *
 * v2 的 case 投影没有 `lastRun`（协议里没有这个字段），运行记录是唯一的事实
 * 来源：从最新一次运行往前找，第一次出现该用例的那条就是「最近一次结果」。
 */
export function lastRunByCase(runs: RunsProjection | null): Map<string, CaseRun> {
  const result = new Map<string, CaseRun>()
  if (!runs) return result
  for (const run of runs.index.runs) {
    for (const item of run.cases) {
      if (result.has(item.id)) continue
      const state = item.status === "broken" ? "error" : item.status
      if (state === "unknown") continue
      result.set(item.id, {
        state,
        durationMs: item.durationMs,
        message: item.message,
      })
    }
  }
  return result
}

function bindingKey(testFile: string, className: string, testName: string): string {
  return `${testFile}\u0000${className}\u0000${testName}`
}

/** 用例行 → 数据绑定：`(file, class, function)` 与数据组引用一一对应。 */
function dataBindingsByCase(state: WorkspaceState): Map<string, CaseDataBinding> {
  const index = new Map<string, CaseDataBinding>()
  for (const group of state.data?.groups ?? []) {
    for (const binding of group.bindings) {
      const key = bindingKey(binding.testFile, binding.className, binding.testName)
      if (index.has(key)) continue
      index.set(key, {
        file: group.file,
        group: group.group,
        // 数据组提供、且测试函数声明的字段（fixture 不算绑定字段）。
        fields: binding.params,
      })
    }
  }
  return index
}

function caseBindingKey(row: CaseRow): string {
  const func = row.func.split("[")[0] ?? row.func
  return bindingKey(row.file, row.className ?? "", func)
}

export function selectRows(state: WorkspaceState): CaseRow[] {
  const cases = state.cases
  if (!cases) return []
  const order =
    cases.fileOrder.length > 0
      ? cases.fileOrder
      : Object.keys(cases.files).sort()
  const lastRuns = lastRunByCase(state.runs)
  const dataBindings = dataBindingsByCase(state)
  const rows: CaseRow[] = []
  for (const uri of order) {
    const unit = cases.files[uri]
    if (!unit) continue
    for (const row of unit.rows) {
      const lastRun = lastRuns.get(row.id) ?? row.lastRun
      const data = row.data ?? dataBindings.get(caseBindingKey(row)) ?? null
      rows.push(
        lastRun === row.lastRun && data === row.data
          ? row
          : { ...row, lastRun, data }
      )
    }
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
