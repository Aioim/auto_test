/**
 * 运行时数据仓库。
 *
 * 启动不再读编译期快照：由 `bootstrapWorkspace` 打开项目、工作区，拉取
 * cases/data/git 基线；之后全部增量来自 `workspace.changed` 推送或手动
 * `workspace.refresh`。源码与 YAML 全文不在基线里，打开文件时再读。
 */

import * as React from "react"

import { onSidecarEvent, onSidecarStatus } from "@/lib/rpc"
import { setActiveCaseRows } from "../cases/lib/case-lookup"
import { markGitUnavailable, resetActiveGitIndex, setActiveGitIndex } from "../git/lib/git-assets"
import {
  closeWorkspace,
  hasWorkspaceChannel,
  openProject,
  openWorkspace,
  refreshWorkspace as requestRefresh,
  semantic,
  semanticDelta,
  toWorkspaceFailure,
} from "./client"
import {
  failureState,
  initialWorkspaceState,
  markError,
  markRefreshing,
  markRunsRequested,
  reduceBootstrap,
  reduceDelta,
  selectRows,
  versionsOf,
  withCases,
  withGit,
  withRuns,
} from "./store-core"
import type {
  CasesProjection,
  DataProjection,
  GitProjection,
  WorkspaceDelta,
  WorkspaceFailure,
  WorkspaceState,
} from "./types"

const FOCUS_RESYNC_MS = 5_000
const RETRY_DELAYS = [300, 900, 2700]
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
let inflightRoot: string | null | undefined
let bootstrapQueue: Promise<void> = Promise.resolve()
let bootstrapSeq = 0
let eventsInstalled = false
let statusEventsInstalled = false
let eventRetryTimer: number | null = null
let unlistenEvent: (() => void) | null = null
let unlistenStatus: (() => void) | null = null
let lastFocusSync = 0
let activeRoot: string | null = null
let runsLoading = false
let casesLoading = false
let gitLoading = false
// Incremented whenever a valid workspace is opened or reset. A lazy cases/Git
// request from the previous project must not clear the loading flag of the new
// one.
let workspaceEpoch = 0
let derivedCases: CasesProjection | null | undefined
let derivedGit: GitProjection | null | undefined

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
  // `fs.changed` or status update O(cases). Only the projections matter here.
  if (state.cases !== derivedCases) {
    derivedCases = state.cases
    setActiveCaseRows(selectRows(state))
  }
  if (state.git !== derivedGit) {
    derivedGit = state.git
    setActiveGitIndex({
      repo: state.git?.repo ?? UNKNOWN_REPO,
      files: state.git?.files ?? {},
    })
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
        setState((current) => reduceDelta(current, delta))
        // A file-level cases delta before the full baseline is ignored by the
        // reducer. Kick off the full read instead of leaving the case page empty.
        if (delta.kinds?.cases && !state.cases) void ensureCases()
        return
      }
      if (event.type === "workspace.error") {
        const failure: WorkspaceFailure = {
          code: (typeof event.code === "string"
            ? event.code
            : "E_UNKNOWN") as WorkspaceFailure["code"],
          stage: typeof event.stage === "string" ? event.stage : "semantic",
          message: typeof event.message === "string" ? event.message : "语义扫描失败",
          detail: typeof event.detail === "string" ? event.detail : null,
        }
        const rawKinds = (event as unknown as { kinds?: unknown }).kinds
        const kinds = Array.isArray(rawKinds)
          ? rawKinds.filter((kind): kind is string => typeof kind === "string")
          : []
        const casesOnly =
          kinds.length > 0 && kinds.every((kind) => kind === "cases")
        const gitOnly = kinds.length > 0 && kinds.every((kind) => kind === "git")
        // A failed refresh keeps the previous projection. Only clear the Git
        // index when there was nothing to keep; otherwise the chip would lie
        // about a repository the page still has data for.
        if (gitOnly && !state.git) markGitUnavailable(failure.message)
        setState((current) => {
          const next = markError(current, failure)
          if (casesOnly) return { ...next, casesError: failure }
          if (gitOnly) return { ...next, gitError: failure }
          return next
        })
        return
      }
      if (event.type === "workspace.closed") {
        setState(initialWorkspaceState())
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
      if (state.phase === "ready" || state.phase === "building" || state.phase === "error") {
        setState((current) => ({
          ...markError(current, {
            code: "E_NO_PROVIDER",
            stage: "sidecar",
            message: "数据引擎已断开",
            detail: status.reason ?? null,
          }),
          phase: "error",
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
 */
export function bootstrapWorkspace(root: string | null): Promise<void> {
  // Same root while a load is running: reuse it. Different roots are queued
  // so sidecar `project.open` calls cannot interleave and leave the sidecar on
  // the older project while the UI shows the newer one.
  if (inflightBootstrap && inflightRoot === root) return inflightBootstrap
  inflightRoot = root
  const seq = ++bootstrapSeq
  const task = bootstrapQueue
    .catch(() => undefined)
    .then(() => runBootstrap(root, seq))
    .finally(() => {
      if (inflightBootstrap === task) {
        inflightBootstrap = null
        inflightRoot = undefined
      }
    })
  bootstrapQueue = task.catch(() => undefined)
  inflightBootstrap = task
  return task
}

async function runBootstrap(root: string | null, seq: number): Promise<void> {
  if (seq !== bootstrapSeq) return
  activeRoot = root
  if (!root) {
    setState(
      failureState(
        {
          code: "E_NO_PROVIDER",
          stage: "resolve",
          message: "尚未配置项目",
          detail: "在项目配置里新增项目并选择路径",
        },
        "unavailable"
      )
    )
    return
  }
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

  if (seq !== bootstrapSeq) return
  workspaceEpoch += 1
  casesLoading = false
  gitLoading = false
  resetActiveGitIndex()
  installEvents()
  setState({ ...initialWorkspaceState(), phase: "connecting" })
  try {
    await withRetries(() => openProject(root))
    if (seq !== bootstrapSeq) return
    const manifest = await withRetries(() => openWorkspace())
    if (seq !== bootstrapSeq) return
    setState((current) => ({
      ...current,
      workspaceId: manifest.workspaceId,
      workspaceVersion: manifest.workspaceVersion,
      phase: "building",
    }))
    // The data list is the default screen. Wait only for data + dataMeta so a
    // slow pytest collection / Git scan cannot hold up the first useful paint.
    const data = await withRetries(() => semantic("data") as Promise<DataProjection>)
    if (seq !== bootstrapSeq) return
    setState((current) =>
      reduceBootstrap(current, {
        workspaceId: manifest.workspaceId,
        workspaceVersion: manifest.workspaceVersion,
        data,
      })
    )
    // Fill the remaining projections in the background. `ensureCases` also
    // asks the sidecar for junit (lastRun) without blocking the case list.
    void ensureCases()
    void ensureGit()
  } catch (error) {
    if (seq !== bootstrapSeq) return
    const failure = toWorkspaceFailure(error)
    setState(failureState(failure, failure.code === "E_NO_PROVIDER" ? "unavailable" : "error"))
  }
}

/**
 * Load the case index after the data-first bootstrap. Safe to call repeatedly:
 * while one request is running, or after a complete projection is present, it
 * is a no-op. The backend queues junit separately, so this request returns as
 * soon as the case list is ready.
 */
export async function ensureCases(force = false): Promise<void> {
  if (!state.workspaceId || casesLoading) return
  const current = state.cases
  // A projection without `full` came from a partial push delta and is not a
  // usable baseline. Keep requesting until a full response replaces it.
  if (current && current.full !== false && !force) return
  const workspaceId = state.workspaceId
  const epoch = workspaceEpoch
  const since = force || current?.full === false ? null : (current?.version ?? null)
  const startVersion = current?.version ?? null
  casesLoading = true
  try {
    const cases = await withRetries(() => semantic("cases", since))
    if (state.workspaceId !== workspaceId || workspaceEpoch !== epoch) return
    const currentVersion = state.cases?.version ?? null
    if (currentVersion !== startVersion && state.cases?.full !== false) {
      // A watcher push landed while the request was in flight. Its projection
      // is newer than this response unless we still only have a partial view.
      return
    }
    if (cases.unchanged && state.cases) {
      const existing = state.cases
      if (existing.full !== false) {
        // The projection is already current, but a successful retry still
        // clears the previous cases error.
        setState((current) => withCases(current, existing))
        return
      }
    }
    setState((current) => withCases(current, cases))
  } catch (error) {
    if (state.workspaceId !== workspaceId || workspaceEpoch !== epoch) return
    const currentVersion = state.cases?.version ?? null
    if (currentVersion !== startVersion && state.cases?.full !== false) return
    const failure = toWorkspaceFailure(error)
    setState((current) => ({ ...markError(current, failure), casesError: failure }))
  } finally {
    if (workspaceEpoch === epoch) casesLoading = false
  }
}

/**
 * Load Git after the data-first bootstrap. Git is only used for badges and
 * history panels; a failure leaves the rest of the page usable.
 */
export async function ensureGit(force = false): Promise<void> {
  if (!state.workspaceId || gitLoading) return
  if (state.git && !force) return
  const workspaceId = state.workspaceId
  const epoch = workspaceEpoch
  const startVersion = state.git?.version ?? null
  gitLoading = true
  try {
    const since = force ? null : startVersion
    const git = await withRetries(() => semantic("git", since))
    if (state.workspaceId !== workspaceId || workspaceEpoch !== epoch) return
    const currentVersion = state.git?.version ?? null
    if (currentVersion !== startVersion) return
    if (git.unchanged && state.git) {
      const existing = state.git
      setState((current) => withGit(current, existing))
      return
    }
    setState((current) => withGit(current, git))
  } catch (error) {
    if (state.workspaceId !== workspaceId || workspaceEpoch !== epoch) return
    const currentVersion = state.git?.version ?? null
    if (currentVersion !== startVersion) {
      // A Git push already produced a newer projection; an older failed
      // request must not wipe it.
      return
    }
    const failure = toWorkspaceFailure(error)
    if (!state.git) markGitUnavailable(failure.message)
    setState((current) => ({ ...markError(current, failure), gitError: failure }))
  } finally {
    if (workspaceEpoch === epoch) gitLoading = false
  }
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
      failure: { code: "E_NO_PROVIDER", stage: "resolve", message: "工作区尚未打开" },
    }
  }
  const workspaceId = state.workspaceId
  setState(markRefreshing)
  try {
    const delta = await withRetries(() => requestRefresh(kinds))
    if (state.workspaceId !== workspaceId) {
      return { ok: false, failure: { code: "E_NO_PROVIDER", stage: "resolve", message: "工作区已切换" } }
    }
    setState((current) => reduceDelta(current, delta))
    return { ok: true, delta }
  } catch (error) {
    const failure = toWorkspaceFailure(error)
    if (state.workspaceId === workspaceId) {
      setState((current) => markError(current, failure))
    }
    return { ok: false, failure }
  }
}

export async function ensureRuns(force = false): Promise<void> {
  if (!state.workspaceId || runsLoading) return
  if (state.runsRequested && !force) return
  const workspaceId = state.workspaceId
  runsLoading = true
  try {
    const since = force ? null : state.runs?.version ?? null
    const runs = await semantic("runs", since)
    if (state.workspaceId !== workspaceId) return
    if (runs.unchanged && state.runs) {
      setState(markRunsRequested)
      return
    }
    setState((current) => withRuns(current, runs))
  } catch (error) {
    // Do not mark `runsRequested` before the call: a first failure used to
    // suppress every later non-force retry for the rest of the session.
    if (state.workspaceId !== workspaceId) return
    setState((current) => markError(current, toWorkspaceFailure(error)))
  } finally {
    runsLoading = false
  }
}

/** 窗口重新获得焦点时补漏：只发一次轻量 `semantic.delta`。 */
export function installWorkspaceFocusSync(): () => void {
  if (typeof window === "undefined") return () => {}
  if (!hasWorkspaceChannel()) return () => {}
  const onFocus = () => {
    if (state.phase !== "ready" || !state.workspaceId) return
    const now = Date.now()
    if (now - lastFocusSync < FOCUS_RESYNC_MS) return
    if (now - state.lastEventAt < FOCUS_RESYNC_MS) return
    lastFocusSync = now
    void semanticDelta(versionsOf(state))
      .then((delta) => {
        if (delta.kinds && Object.keys(delta.kinds).length > 0) {
          setState((current) => reduceDelta(current, delta))
        }
      })
      .catch(() => {
        // Focus sync is best effort; the watcher or the next manual refresh wins.
      })
  }
  window.addEventListener("focus", onFocus)
  return () => window.removeEventListener("focus", onFocus)
}

export async function closeAndResetWorkspace(): Promise<void> {
  activeRoot = null
  // Invalidate any queued/running bootstrap before awaiting close; otherwise
  // its completion re-writes a ready workspace into the reset store.
  bootstrapSeq += 1
  inflightBootstrap = null
  inflightRoot = undefined
  runsLoading = false
  workspaceEpoch += 1
  casesLoading = false
  gitLoading = false
  if (hasWorkspaceChannel() && state.workspaceId) {
    try {
      await closeWorkspace()
    } catch {
      // Closing is best effort; local state is reset regardless.
    }
  }
  setState(initialWorkspaceState())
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
