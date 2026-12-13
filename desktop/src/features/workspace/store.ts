/**
 * 运行时数据仓库。
 *
 * 启动不再读编译期快照：`bootstrapWorkspace` 打开项目、打开工作区（v2 清单），
 * 然后按域读取投影 —— 先 data（数据页是首屏），cases/Git/runs 后台补齐。
 *
 * 之后所有变更都来自 `workspace.changed` 推送。v2 delta 只说"哪些域变了"
 * （`changed`），载荷留在 `workspace.get` 里：store 收到推送后重新读该域的完整
 * 投影，所以推送和首屏只有一种投影形状，不存在两套合并逻辑。
 */

import * as React from "react"

import { onSidecarEvent, onSidecarStatus } from "@/lib/rpc"
import { setActiveCaseRows } from "../cases/lib/case-lookup"
import {
  markGitUnavailable,
  resetActiveGitIndex,
  setActiveDataRoot,
  setActiveGitIndex,
} from "../git/lib/git-assets"
import {
  hasWorkspaceChannel,
  openProject,
  openWorkspace,
  repairProjectToolchain,
  refreshWorkspace as requestRefresh,
  workspaceProjection,
  workspaceDelta,
  workspaceTrusted,
  toWorkspaceFailure,
} from "./client"
import type { SemanticKind, ToolchainRepair } from "./client"
import {
  applyBuild,
  applyWorkspaceDelta,
  changedKinds,
  failureState,
  initialWorkspaceState,
  markError,
  markRefreshing,
  markRunsRequested,
  phaseForFailure,
  reduceBootstrap,
  selectRows,
  shouldBootstrapWorkspace,
  versionsOf,
  withCases,
  withData,
  withGit,
  withRuns,
} from "./store-core"
import type {
  BuildInfo,
  CasesProjection,
  DataPayload,
  GitProjection,
  ProjectionKind,
  RunsProjection,
  WorkspaceDelta,
  WorkspaceFailure,
  WorkspaceState,
} from "./types"
import { resetFileSourceCache } from "./use-file-source"

const FOCUS_RESYNC_MS = 5_000
const RETRY_DELAYS = [300, 900, 2700]
/** 一次「重新扫描」默认重建的域；runs 由运行中心自己按需刷新。 */
const DEFAULT_REFRESH: ProjectionKind[] = ["cases", "data", "git"]
const UNKNOWN_REPO = {
  available: false,
  error: "Git 尚未读取",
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
} as const

let state: WorkspaceState = initialWorkspaceState()
const listeners = new Set<() => void>()
let inflightBootstrap: Promise<void> | null = null
let inflightKey: string | null = null
let bootstrapQueue: Promise<void> = Promise.resolve()
let bootstrapSeq = 0
let eventsInstalled = false
let statusEventsInstalled = false
let eventRetryTimer: number | null = null
let unlistenEvent: (() => void) | null = null
let unlistenStatus: (() => void) | null = null
let lastFocusSync = 0
let activeRoot: string | null = null
/** Per-domain in-flight state: a force read that arrives mid-flight re-runs once. */
interface DomainLoad {
  loading: boolean
  pendingForce: boolean
}
const domainLoad: Record<ProjectionKind, DomainLoad> = {
  cases: { loading: false, pendingForce: false },
  data: { loading: false, pendingForce: false },
  git: { loading: false, pendingForce: false },
  runs: { loading: false, pendingForce: false },
}
/** Which workspace epoch owns each domain's in-flight read. */
const domainEpoch: Record<ProjectionKind, number> = {
  cases: 0,
  data: 0,
  git: 0,
  runs: 0,
}
// Incremented whenever a valid workspace is opened or reset. A lazy cases/Git
// request from the previous project must not clear the loading flag of the new
// one.
let workspaceEpoch = 0
let derivedCases: CasesProjection | null | undefined
let derivedRuns: RunsProjection | null | undefined
let derivedGit: GitProjection | null | undefined
let derivedData: unknown

function emit(): void {
  for (const listener of listeners) listener()
}

function setState(patch: Partial<WorkspaceState> | ((current: WorkspaceState) => WorkspaceState)): void {
  state = typeof patch === "function" ? patch(state) : { ...state, ...patch }
  syncDerived()
  emit()
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

function getState(): WorkspaceState {
  return state
}

export function useWorkspaceState(): WorkspaceState {
  return React.useSyncExternalStore(subscribe, getState, getState)
}

export function getWorkspaceState(): WorkspaceState {
  return state
}

function syncDerived(): void {
  // Rebuilding the flat case list / Git index on every state patch made each
  // status update O(cases). Only the projections matter here.
  const dataChanged = state.data !== derivedData
  if (state.cases !== derivedCases || state.runs !== derivedRuns || dataChanged) {
    derivedCases = state.cases
    derivedRuns = state.runs
    // Case rows merge each case's latest ledger result and its data binding, so
    // they depend on the runs and data projections too.
    setActiveCaseRows(selectRows(state))
  }
  if (state.git !== derivedGit) {
    derivedGit = state.git
    setActiveGitIndex({
      repo: state.git?.repo ?? UNKNOWN_REPO,
      files: state.git?.files ?? {},
    })
  }
  if (dataChanged) {
    derivedData = state.data
    // Paths are project-relative; the data root is the only prefix the UI needs
    // to turn a yaml_data file name into a project path.
    setActiveDataRoot(state.data?.meta.dataRoot ?? null)
  }
}

/** 只对临时性错误自动重试；语法/结构错误重试没有意义。 */
async function withRetries<T>(operation: () => Promise<T>): Promise<T> {
  for (let attempt = 0; ; attempt += 1) {
    try {
      return await operation()
    } catch (error) {
      const failure = toWorkspaceFailure(error)
      const retryable = failure.code === "E_IO" || failure.code === "E_TIMEOUT"
      if (!retryable || attempt >= RETRY_DELAYS.length) throw error
      await new Promise((resolve) => window.setTimeout(resolve, RETRY_DELAYS[attempt]))
    }
  }
}

function isStale(epoch: number, workspaceId: string | null): boolean {
  return state.workspaceId !== workspaceId || workspaceEpoch !== epoch
}

function closedFailure(): WorkspaceFailure {
  return {
    code: "E_WORKSPACE_CLOSED",
    stage: "workspace",
    message: "工作区已切换",
    detail: null,
  }
}

/**
 * Mark a domain as loading.
 *
 * Returns `false` when a read is already in flight; a `force` request then sets
 * `pendingForce` so the read is repeated once it finishes instead of being
 * silently dropped (the in-flight payload may predate the change).
 */
function beginLoad(kind: ProjectionKind, force: boolean): boolean {
  const slot = domainLoad[kind]
  if (slot.loading) {
    if (force) slot.pendingForce = true
    return false
  }
  slot.loading = true
  domainEpoch[kind] = workspaceEpoch
  return true
}

function finishLoad(kind: ProjectionKind, epoch: number, retry: () => void): void {
  const slot = domainLoad[kind]
  // A newer workspace already owns this slot; this response must not clear it.
  if (domainEpoch[kind] !== epoch) return
  slot.loading = false
  if (slot.pendingForce) {
    slot.pendingForce = false
    retry()
  }
}

/**
 * Reject a projection that was superseded while its request was in flight.
 *
 * `startedAt` is the version the store had when the request was issued: if the
 * version moved meanwhile and the payload is not that new version, writing it
 * back would roll the domain backwards.
 */
function isSuperseded(
  kind: ProjectionKind,
  incoming: string,
  startedAt: string | undefined
): boolean {
  const current = state.versions[kind]
  if (!current || current === incoming) return false
  return current !== startedAt
}

/**
 * Read one projection.
 *
 * `workspace.get` blocks until the analyzer has an answer, so a failure here is
 * a real failure: there is no "still building, poll again" contract.
 */
async function requestProjection<T>(
  kind: SemanticKind,
  since: string | null,
  epoch: number
): Promise<{ payload: T } | { failure: WorkspaceFailure }> {
  const workspaceId = state.workspaceId
  if (isStale(epoch, workspaceId)) {
    return { failure: closedFailure() }
  }
  try {
    return { payload: (await workspaceProjection(kind, since)) as T }
  } catch (error) {
    return { failure: toWorkspaceFailure(error) }
  }
}

function scheduleEventRetry(): void {
  if (eventRetryTimer !== null) return
  eventRetryTimer = window.setTimeout(() => {
    eventRetryTimer = null
    if (!eventsInstalled) installEvents()
  }, 1_000)
}

function installEvents(): void {
  if (!eventsInstalled) {
    eventsInstalled = true
    void onSidecarEvent((event) => {
      if (event.type === "workspace.changed") {
        const delta = event as unknown as WorkspaceDelta
        if (typeof delta.workspaceId !== "string") return
        const before = state
        setState((current) => applyWorkspaceDelta(current, delta))
        // A delta from another workspace is applied as a no-op; do not refetch
        // the new workspace because of it.
        if (state === before) return
        const kinds = changedKinds(delta)
        if (kinds.length > 0) void refreshKinds(kinds)
        return
      }
      if (event.type === "workspace.build") {
        const build = event as unknown as BuildInfo
        if (!build || typeof build.domain !== "string") return
        setState((current) => applyBuild(current, build))
        if (build.state === "error") {
          // The rebuild failed: no delta follows, so without this the user only
          // sees silently stale data.
          const failure: WorkspaceFailure = build.error ?? {
            code: "E_ENGINE_CRASH",
            stage: "analyze",
            message: "重建失败",
            detail: null,
          }
          setState((current) => markError(current, failure))
          return
        }
        if (build.state === "ok") {
          // A finished domain may be the one the first paint is waiting for.
          if (build.kinds.includes("data") && !state.data) void ensureData()
          if (build.kinds.includes("cases") && !state.cases) void ensureCases()
          if (build.kinds.includes("git") && !state.git) void ensureGit()
        }
        return
      }
      if (event.type === "run.finished") {
        void ensureRuns(true)
      }
    })
      .then((dispose) => {
        unlistenEvent = dispose
      })
      .catch((error: unknown) => {
        // A failed listener used to leave `eventsInstalled` true forever, so
        // the store silently stopped receiving deltas. Reset and retry.
        eventsInstalled = false
        console.warn("workspace events unavailable", error)
        scheduleEventRetry()
      })
  }
  if (!statusEventsInstalled) {
    statusEventsInstalled = true
    void onSidecarStatus((status) => {
      if (status.status !== "down") return
      if (
        state.phase === "ready" ||
        state.phase === "building" ||
        state.phase === "error" ||
        state.phase === "unconfigured"
      ) {
        setState((current) => ({
          ...markError(current, {
            code: "E_NO_PROVIDER",
            stage: "sidecar",
            message: "数据引擎已断开",
            detail: status.reason ?? null,
          }),
          phase: "unavailable",
          // The next sidecar process must be re-opened from scratch; keeping the
          // old workspaceId would make the retry call `workspace.refresh` on a
          // process that has no workspace.
          workspaceId: null,
        }))
      }
    })
      .then((dispose) => {
        unlistenStatus = dispose
      })
      .catch((error: unknown) => {
        statusEventsInstalled = false
        console.warn("sidecar status stream unavailable", error)
      })
  }
}

/**
 * 打开项目并加载基线。`root` 来自当前项目配置；切换项目时重复调用即可。
 *
 * `channelFailure` 是「读不到最近项目」的原因（浏览器预览 / sidecar 未起）。
 * 它和「没有项目」是两件事：前者通道不可用，后者只是还没选项目，空状态必须
 * 给用户正确的下一步，而不是一句数据通道不可用。
 *
 * `force` 用于「同一个项目被重新打开」：保存配置或用「打开项目」之后 sidecar
 * 已经是新工作区，必须重新 open + 重读投影，不能因为根没变就沿用旧投影。
 */
export function bootstrapWorkspace(
  root: string | null,
  channelFailure: WorkspaceFailure | null = null,
  force = false
): Promise<void> {
  // Already open on this root: nothing to reopen (a refresh of the recent
  // list fires this at least once). Failed states still fall through so the
  // same project can be retried.
  if (
    !shouldBootstrapWorkspace({
      root,
      activeRoot,
      workspaceId: state.workspaceId,
      phase: state.phase,
      force,
    })
  ) {
    return Promise.resolve()
  }
  // Same root and same channel verdict while a load is running: reuse it.
  // Different roots (or a forced reopen) are queued so sidecar `project.open`
  // calls cannot interleave and leave the sidecar on the older project while
  // the UI shows the newer one.
  const key = `${root ?? ""}\u0000${channelFailure?.code ?? ""}\u0000${force ? "force" : ""}`
  if (inflightBootstrap && inflightKey === key) return inflightBootstrap
  inflightKey = key
  const seq = ++bootstrapSeq
  const task = bootstrapQueue
    .catch(() => undefined)
    .then(() => runBootstrap(root, seq, channelFailure))
    .finally(() => {
      if (inflightBootstrap === task) {
        inflightBootstrap = null
        inflightKey = null
      }
    })
  bootstrapQueue = task.catch(() => undefined)
  inflightBootstrap = task
  return task
}

async function runBootstrap(
  root: string | null,
  seq: number,
  channelFailure: WorkspaceFailure | null
): Promise<void> {
  if (seq !== bootstrapSeq) return
  activeRoot = root
  // Channel first: without it nothing about a project can be trusted, and
  // the browser preview must say so instead of "尚未配置项目".
  if (!hasWorkspaceChannel()) {
    setState(
      failureState(
        {
          code: "E_NO_PROVIDER",
          stage: "resolve",
          message: "浏览器预览没有数据通道",
          detail: "请使用 Tauri 窗口；数据由 autotest-core 实时提供",
        },
        "unavailable"
      )
    )
    return
  }
  if (channelFailure) {
    setState(failureState(channelFailure, phaseForFailure(channelFailure.code)))
    return
  }
  if (!root) {
    setState(
      failureState(
        {
          code: "E_PROJECT_NOT_FOUND",
          stage: "resolve",
          message: "尚未打开项目",
          detail: "选择一个项目根目录后即可加载用例与测试数据",
        },
        "unconfigured"
      )
    )
    return
  }

  if (seq !== bootstrapSeq) return
  workspaceEpoch += 1
  for (const kind of Object.keys(domainLoad) as ProjectionKind[]) {
    const slot = domainLoad[kind]
    slot.loading = false
    slot.pendingForce = false
    domainEpoch[kind] = workspaceEpoch
  }
  resetActiveGitIndex()
  // 文件内容缓存按工作区隔离：切换项目时不能命中上一个项目的同路径文件。
  resetFileSourceCache()
  installEvents()
  setState({ ...initialWorkspaceState(), phase: "connecting" })
  try {
    await withRetries(() => openProject(root))
    if (seq !== bootstrapSeq) return
    // `workspace.open` publishes capabilities and the current versions; it does
    // not run the analyzer (design doc 7.2). The first projection read is what
    // makes the sidecar analyze, so the first paint is data-first.
    const manifest = await withRetries(() => openWorkspace())
    if (seq !== bootstrapSeq) return
    setState((current) => ({
      ...current,
      workspaceId: manifest.workspaceId,
      workspaceVersion: manifest.workspaceVersion,
      versions: manifest.version,
      available: manifest.available,
      engine: manifest.engine,
      roots: manifest.roots,
      phase: "building",
    }))
    // An untrusted engine still opens (facts are readable), but no analyzer is
    // started, so every projection would be empty without an explanation.
    if (manifest.engine && !workspaceTrusted()) {
      setState((current) =>
        markError(current, {
          code: "E_UNTRUSTED",
          stage: "trust",
          message: "引擎未受信任：确认引擎来源后才能分析、运行与编辑",
          detail: "内置引擎未受信任：重启应用后重新打开项目",
        })
      )
    }
    void ensureData()
  } catch (error) {
    if (seq !== bootstrapSeq) return
    const failure = toWorkspaceFailure(error)
    setState(failureState(failure, phaseForFailure(failure.code)))
  }
}

/**
 * Load the data baseline (or reload it after a push).
 *
 * Data is the first screen, so a failure here is a page failure — but only when
 * there is nothing on screen yet; a failed reload keeps the old projection.
 * Returns the failure it applied (or `null`) so a manual refresh can report it.
 */
async function ensureData(force = false): Promise<WorkspaceFailure | null> {
  const workspaceId = state.workspaceId
  if (!workspaceId) return null
  if (state.data && !force) return null
  if (!beginLoad("data", force)) return null
  const epoch = workspaceEpoch
  const startedAt = state.versions.data
  try {
    const result = await requestProjection<DataPayload>("data", null, epoch)
    if (isStale(epoch, workspaceId)) return null
    if ("failure" in result) {
      const failure = result.failure
      if (failure.code === "E_WORKSPACE_CLOSED") return null
      if (state.data) {
        setState((current) => markError(current, failure))
      } else {
        setState(failureState(failure, phaseForFailure(failure.code)))
      }
      return failure
    }
    if (isSuperseded("data", result.payload.version, startedAt)) {
      domainLoad.data.pendingForce = true
      return null
    }
    setState((current) =>
      current.data
        ? withData(current, result.payload)
        : reduceBootstrap(current, {
            workspaceId,
            workspaceVersion: current.workspaceVersion,
            data: result.payload,
          })
    )
    // Fill the remaining projections in the background.
    if (!state.cases) void ensureCases()
    if (!state.git) void ensureGit()
    return null
  } finally {
    finishLoad("data", epoch, () => void ensureData(true))
  }
}

/**
 * Load the case index after the data-first bootstrap. Safe to call repeatedly:
 * while one request is running, or when a projection is already present, it is
 * a no-op unless `force` is set (a forced read that lands mid-flight re-runs).
 */
export async function ensureCases(force = false): Promise<WorkspaceFailure | null> {
  if (!state.workspaceId || !state.data) return null
  if (state.cases && !force) return null
  if (!beginLoad("cases", force)) return null
  const workspaceId = state.workspaceId
  const epoch = workspaceEpoch
  const startedAt = state.versions.cases
  try {
    const result = await requestProjection<CasesProjection>("cases", null, epoch)
    if (isStale(epoch, workspaceId)) return null
    if ("failure" in result) {
      const failure = result.failure
      if (failure.code === "E_WORKSPACE_CLOSED") return null
      setState((current) => ({ ...markError(current, failure), casesError: failure }))
      return failure
    }
    if (isSuperseded("cases", result.payload.version, startedAt)) {
      domainLoad.cases.pendingForce = true
      return null
    }
    setState((current) => withCases(current, result.payload))
    return null
  } finally {
    finishLoad("cases", epoch, () => void ensureCases(true))
  }
}

/**
 * Load Git after the data-first bootstrap. Git is only used for badges and
 * history panels; a failure leaves the rest of the page usable.
 */
export async function ensureGit(force = false): Promise<WorkspaceFailure | null> {
  if (!state.workspaceId) return null
  if (state.git && !force) return null
  if (!beginLoad("git", force)) return null
  const workspaceId = state.workspaceId
  const epoch = workspaceEpoch
  const startedAt = state.versions.git
  try {
    const result = await requestProjection<GitProjection>("git", null, epoch)
    if (isStale(epoch, workspaceId)) return null
    if ("failure" in result) {
      const failure = result.failure
      if (failure.code === "E_WORKSPACE_CLOSED") return null
      if (!state.git) markGitUnavailable(failure.message)
      setState((current) => ({ ...markError(current, failure), gitError: failure }))
      return failure
    }
    if (isSuperseded("git", result.payload.version, startedAt)) {
      domainLoad.git.pendingForce = true
      return null
    }
    setState((current) => withGit(current, result.payload))
    return null
  } finally {
    finishLoad("git", epoch, () => void ensureGit(true))
  }
}

export async function ensureRuns(force = false): Promise<WorkspaceFailure | null> {
  if (!state.workspaceId) return null
  if (state.runsRequested && !force) return null
  if (!beginLoad("runs", force)) return null
  const workspaceId = state.workspaceId
  const epoch = workspaceEpoch
  const startedAt = state.versions.runs
  try {
    const since = force ? null : state.runs?.version ?? null
    const result = await requestProjection<RunsProjection>("runs", since, epoch)
    if (isStale(epoch, workspaceId)) return null
    if ("failure" in result) {
      const failure = result.failure
      if (failure.code === "E_WORKSPACE_CLOSED") return null
      // Do not mark `runsRequested` on failure: a later retry must be allowed.
      setState((current) => ({ ...markError(current, failure), runsError: failure }))
      return failure
    }
    const runs = result.payload
    if (runs.unchanged && state.runs) {
      setState(markRunsRequested)
      return null
    }
    if (isSuperseded("runs", runs.version, startedAt)) {
      domainLoad.runs.pendingForce = true
      return null
    }
    setState((current) => withRuns(current, runs))
    return null
  } finally {
    finishLoad("runs", epoch, () => void ensureRuns(true))
  }
}

/** 重新读取若干个域（推送/刷新之后唯一的入口）；返回第一个失败。 */
async function refreshKinds(
  kinds: readonly ProjectionKind[]
): Promise<WorkspaceFailure | null> {
  const results = await Promise.all(
    kinds.map((kind) => {
      if (kind === "cases") return ensureCases(true)
      if (kind === "data") return ensureData(true)
      if (kind === "git") return ensureGit(true)
      return ensureRuns(true)
    })
  )
  return results.find((failure) => failure !== null) ?? null
}

function normalizeKinds(kinds?: string[]): ProjectionKind[] {
  if (!kinds || kinds.length === 0) return [...DEFAULT_REFRESH]
  const all: ProjectionKind[] = ["cases", "data", "git", "runs"]
  return all.filter((kind) => kinds.includes(kind))
}

export interface RefreshResult {
  ok: boolean
  delta?: WorkspaceDelta
  failure?: WorkspaceFailure
}

export async function refreshWorkspace(kinds?: string[]): Promise<RefreshResult> {
  if (!state.workspaceId) {
    return {
      ok: false,
      failure: { code: "E_PROJECT_NOT_FOUND", stage: "resolve", message: "工作区尚未打开" },
    }
  }
  const workspaceId = state.workspaceId
  const wanted = normalizeKinds(kinds)
  // Git 与运行记录是宿主侧实时读取，sidecar 只需要重建分析域。
  const indexKinds = wanted.filter((kind) => kind === "cases" || kind === "data")
  setState(markRefreshing)
  try {
    let delta: WorkspaceDelta | undefined
    if (indexKinds.length > 0) {
      delta = await withRetries(() => requestRefresh(indexKinds))
      if (state.workspaceId !== workspaceId) {
        return { ok: false, failure: closedFailure() }
      }
      setState((current) => applyWorkspaceDelta(current, delta as WorkspaceDelta))
    }
    const failure = await refreshKinds(wanted)
    if (failure) return { ok: false, failure, delta }
    return { ok: true, delta }
  } catch (error) {
    const failure = toWorkspaceFailure(error)
    if (state.workspaceId === workspaceId) {
      setState((current) => markError(current, failure))
    }
    return { ok: false, failure }
  } finally {
    if (state.workspaceId === workspaceId && state.refreshing) {
      setState((current) => ({ ...current, refreshing: false }))
    }
  }
}

/**
 * 「修复运行环境」：让 sidecar 重新挑选解释器（可选安装 pytest），成功后强制
 * 重新打开工作区，让分析、体检与运行立刻用上新解释器。
 *
 * 失败时保留原错误卡，并把修复结果交给调用方展示下一步（例如只差 pytest）。
 */
export async function repairWorkspaceToolchain(
  install = false
): Promise<ToolchainRepair> {
  const root = activeRoot
  const result = await repairProjectToolchain(install, root)
  if (result.ok && root) {
    await bootstrapWorkspace(root, null, true)
  }
  return result
}

/** 窗口重新获得焦点时补漏：只发一次轻量 `workspace.delta`。 */
export function installWorkspaceFocusSync(): () => void {
  if (typeof window === "undefined") return () => {}
  if (!hasWorkspaceChannel()) return () => {}
  const onFocus = () => {
    if (state.phase !== "ready" || !state.workspaceId) return
    const now = Date.now()
    if (now - lastFocusSync < FOCUS_RESYNC_MS) return
    if (now - state.lastEventAt < FOCUS_RESYNC_MS) return
    lastFocusSync = now
    // Git is host-side and never appears in `delta.changed`: refresh it here so
    // "窗口重新聚焦时读取" is true and the badges do not go stale.
    if (state.git) void ensureGit(true)
    void workspaceDelta(versionsOf(state))
      .then((delta) => {
        const kinds = changedKinds(delta)
        if (kinds.length === 0) return
        setState((current) => applyWorkspaceDelta(current, delta))
        void refreshKinds(kinds)
      })
      .catch(() => {
        // Focus sync is best effort; the watcher or the next manual refresh wins.
      })
  }
  window.addEventListener("focus", onFocus)
  return () => window.removeEventListener("focus", onFocus)
}

export function dismissWorkspaceError(): void {
  if (!state.error) return
  setState((current) => ({ ...current, error: null }))
}

export function workspaceRoot(): string | null {
  return activeRoot
}

export function disposeWorkspaceEvents(): void {
  unlistenEvent?.()
  unlistenStatus?.()
  unlistenEvent = null
  unlistenStatus = null
  eventsInstalled = false
  statusEventsInstalled = false
  if (eventRetryTimer !== null) {
    window.clearTimeout(eventRetryTimer)
    eventRetryTimer = null
  }
}
