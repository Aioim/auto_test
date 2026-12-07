/**
 * 快照状态机。
 *
 * 启动时**不阻塞**：页面先用编译进 bundle 的快照渲染，第一次手动刷新成功后才
 * 切到运行时快照。这样即使没有 Python 环境，应用也能正常打开看旧数据——只是
 * 「刷新」会明确失败，而不是假装成功。
 *
 * 用模块级 store + `useSyncExternalStore` 而不是 Context：快照是全局单例
 * （Git 状态、源码都被非组件模块直接读取），走 Context 反而要在十余个组件之间
 * 穿参。
 */

import * as React from "react"

import { setActiveCaseSources, resetActiveCaseSources } from "../cases/lib/case-source"
import {
  setActiveFileSources,
  resetActiveFileSources,
} from "../catalog/lib/active-file-sources"
import { setActiveGitIndex, resetActiveGitIndex } from "../git/lib/git-assets"
import { hasSnapshotChannel, requestSnapshot, SnapshotError } from "./provider"
import type { ReloadErrorCode, ReloadFailure, Snapshot } from "./types"

export type SnapshotStatus = "idle" | "refreshing" | "success" | "error"

export interface SnapshotUiState {
  status: SnapshotStatus
  /** 最近一次成功刷新的快照；null 表示仍在使用编译期快照。 */
  snapshot: Snapshot | null
  error: ReloadFailure | null
  /** 自动重试进行到第几次（1 起）；0 表示不在重试。 */
  attempt: number
  /** 最近一次成功刷新完成的时间戳（ms）；0 表示从未成功。 */
  loadedAt: number
}

export type ReloadResult =
  | { ok: true; snapshot: Snapshot }
  | { ok: false; failure: ReloadFailure }

/** 超过这个时长，页头把快照标成「可能过期」；只影响提示，不自动刷新。 */
export const SNAPSHOT_STALE_MS = 60_000

/** 自动重试的退避间隔；只对 E_IO / E_TIMEOUT 生效。 */
const RETRY_DELAYS = [300, 900, 2700]

/** 重试无意义：数据本身有问题，再跑一次只会得到同样的错。 */
const RETRYABLE: ReadonlySet<ReloadErrorCode> = new Set<ReloadErrorCode>([
  "E_IO",
  "E_TIMEOUT",
])

let state: SnapshotUiState = {
  status: "idle",
  snapshot: null,
  error: null,
  attempt: 0,
  loadedAt: 0,
}

const listeners = new Set<() => void>()

/** 自动刷新的节流：上一次发起刷新的时间，失败时也计入，避免反复扫全仓。 */
let lastAttemptAt = 0

/** 数据页存在未落盘草稿时不自动刷新，避免草稿与磁盘内容冲突。 */
let draftsPresent = false

function emit(): void {
  for (const listener of listeners) listener()
}

function setState(patch: Partial<SnapshotUiState>): void {
  state = { ...state, ...patch }
  emit()
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

function getState(): SnapshotUiState {
  return state
}

export function useSnapshotState(): SnapshotUiState {
  return React.useSyncExternalStore(subscribe, getState, getState)
}

/** 快照是否可能已过期（仅用于提示）。 */
export function isSnapshotStale(current: SnapshotUiState, now = Date.now()): boolean {
  if (!current.loadedAt) return false
  return now - current.loadedAt > SNAPSHOT_STALE_MS
}

/** 数据页创建草稿时调用；草稿存在期间自动刷新会被跳过。 */
export function setDraftsPresent(value: boolean): void {
  draftsPresent = value
}

let inflight: Promise<ReloadResult> | null = null

/**
 * 重新加载整包快照。
 *
 * 并发调用复用同一个 Promise：连点刷新不会产生第二次扫描（命令层还有
 * `E_BUSY` 兜底，但让前端先合并更省一次 IPC）。
 */
export function reload(): Promise<ReloadResult> {
  if (inflight) return inflight
  let task: Promise<ReloadResult>
  task = run().finally(() => {
    if (inflight === task) inflight = null
  })
  inflight = task
  return task
}

async function run(): Promise<ReloadResult> {
  lastAttemptAt = Date.now()
  setState({ status: "refreshing", error: null, attempt: 0 })

  for (let attempt = 0; ; attempt += 1) {
    try {
      const snapshot = await requestSnapshot(state.snapshot?.version ?? null)
      commit(snapshot)
      return { ok: true, snapshot }
    } catch (error) {
      const failure = toFailure(error)
      if (!RETRYABLE.has(failure.code) || attempt >= RETRY_DELAYS.length) {
        setState({ status: "error", error: failure, attempt: 0 })
        return { ok: false, failure }
      }
      setState({ attempt: attempt + 1 })
      await sleep(RETRY_DELAYS[attempt])
    }
  }
}

/** 提交新快照：先换掉全局派生层读的数据，再通知页面重渲染。 */
function commit(snapshot: Snapshot): void {
  // 三步替换之间没有回滚：一旦某一步读到缺失字段抛错，Git 已换新而源码还是旧的，
  // 且 state 没更新、不会 emit，界面会永久错位。所以先整体校验再动手。
  assertShape(snapshot)
  setActiveGitIndex({ repo: snapshot.git.repo, files: snapshot.git.files })
  setActiveCaseSources(snapshot.cases.sources, snapshot.cases.ranges)
  setActiveFileSources(snapshot.data.files)
  state = {
    status: "success",
    snapshot,
    error: null,
    attempt: 0,
    loadedAt: Date.now(),
  }
  emit()
}

/**
 * 提交前的最小结构校验。
 *
 * Rust 侧已校验过 version / cases.rows / data.groups / git.files，但 IPC 返回的是
 * `serde_json::Value`，字段名与前端类型没有编译期约束；这里再挡一次，把「结构不符」
 * 变成一次可读的失败，而不是提交到一半的脏状态。
 */
function assertShape(snapshot: Snapshot): void {
  const missing =
    !snapshot ||
    typeof snapshot.version !== "string" ||
    !Array.isArray(snapshot.cases?.rows) ||
    typeof snapshot.cases?.sources !== "object" ||
    typeof snapshot.cases?.ranges !== "object" ||
    !Array.isArray(snapshot.data?.groups) ||
    typeof snapshot.data?.files !== "object" ||
    typeof snapshot.git?.files !== "object" ||
    !snapshot.git?.repo
  if (missing) {
    throw new SnapshotError({
      code: "E_SCHEMA",
      stage: "commit",
      message: "快照结构与页面不兼容，已保留旧数据",
      detail: "请同步更新 engine/scripts/export_snapshot.py 与前端类型",
    })
  }
}

/** 用户关掉错误条：保留旧数据，状态回到 idle。 */
export function dismissError(): void {
  if (!state.error) return
  setState({ status: state.snapshot ? "success" : "idle", error: null, attempt: 0 })
}

function toFailure(error: unknown): ReloadFailure {
  if (error instanceof SnapshotError) return error.failure
  // 不是结构化错误：不要把运行时异常伪装成 E_IO（那条提示会把人引向 venv），
  // 单独用 E_UNKNOWN，并把原始信息留在 detail 里。
  return {
    code: "E_UNKNOWN",
    stage: "invoke",
    message: error instanceof Error ? error.message : "刷新失败",
    detail: error instanceof Error ? error.name : String(error),
  }
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms))
}

/**
 * 窗口重新获得焦点时静默刷新。
 *
 * 三个条件同时满足才执行：没有草稿、没有正在进行的刷新、距上次尝试超过
 * `SNAPSHOT_STALE_MS`。开发者改完用例切回来就能看到新数据，又不会每次切窗口
 * 都扫一遍全仓。
 */
export function installAutoRefresh(): () => void {
  if (typeof window === "undefined") return () => {}
  // 纯浏览器预览没有命令通道：自动刷新只会每 60s 弹一次「无法重新加载」。
  if (!hasSnapshotChannel()) return () => {}

  const onFocus = () => {
    if (draftsPresent) return
    if (state.status === "refreshing") return
    if (Date.now() - lastAttemptAt < SNAPSHOT_STALE_MS) return
    void reload()
  }

  window.addEventListener("focus", onFocus)
  return () => window.removeEventListener("focus", onFocus)
}

/** 供测试与「重置」入口使用：丢弃运行时快照，回到编译期数据。 */
export function resetSnapshot(): void {
  resetActiveGitIndex()
  resetActiveCaseSources()
  resetActiveFileSources()
  state = { status: "idle", snapshot: null, error: null, attempt: 0, loadedAt: 0 }
  emit()
}
