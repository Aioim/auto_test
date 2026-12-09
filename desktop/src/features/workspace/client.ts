/**
 * 运行时数据访问层的唯一 IPC 出口。
 *
 * 全部方法都走 autotest-core 的 `rpc` 命令；纯浏览器预览没有 sidecar，这里
 * 抛 `E_NO_PROVIDER`，由 store 展示「不可用」，不伪造数据。
 */

import { isTauri } from "@tauri-apps/api/core"

import { rpc, SidecarError } from "@/lib/rpc"
import type {
  CasesProjection,
  DataProjection,
  FileContent,
  GitProjection,
  RunsProjection,
  WorkspaceDelta,
  WorkspaceFailure,
  WorkspaceManifest,
} from "./types"

export const SCAN_TIMEOUT_MS = 120_000
export const READ_TIMEOUT_MS = 30_000

export type SemanticKind = "cases" | "data" | "git" | "runs"

export class WorkspaceError extends Error {
  readonly failure: WorkspaceFailure

  constructor(failure: WorkspaceFailure) {
    super(failure.message)
    this.name = "WorkspaceError"
    this.failure = failure
  }
}

export function hasWorkspaceChannel(): boolean {
  return isTauri()
}

function failureOf(raw: unknown): WorkspaceFailure {
  if (raw instanceof WorkspaceError) return raw.failure
  if (raw instanceof SidecarError) {
    const data = raw.data as
      | { code?: unknown; stage?: unknown; message?: unknown; detail?: unknown }
      | undefined
    return {
      code:
        typeof data?.code === "string"
          ? (data.code as WorkspaceFailure["code"])
          : (raw.code as WorkspaceFailure["code"]),
      stage: typeof data?.stage === "string" ? data.stage : "ipc",
      message:
        typeof data?.message === "string"
          ? data.message
          : raw.message || "数据通道调用失败",
      detail: typeof data?.detail === "string" ? data.detail : null,
    }
  }
  return {
    code: "E_UNKNOWN",
    stage: "ipc",
    message: raw instanceof Error ? raw.message : "数据通道调用失败",
    detail: raw instanceof Error ? raw.name : String(raw),
  }
}

async function call<T>(
  method: string,
  params: Record<string, unknown>,
  timeoutMs: number
): Promise<T> {
  try {
    return await rpc<T>(method, params, timeoutMs)
  } catch (raw) {
    throw new WorkspaceError(failureOf(raw))
  }
}

export async function openProject(root: string): Promise<void> {
  await call("project.open", { path: root, save: true }, SCAN_TIMEOUT_MS)
}

export function openWorkspace(): Promise<WorkspaceManifest> {
  return call<WorkspaceManifest>("workspace.open", {}, SCAN_TIMEOUT_MS)
}

export async function closeWorkspace(): Promise<void> {
  await call("workspace.close", {}, READ_TIMEOUT_MS)
}

export function semantic(
  kind: "cases",
  since?: string | null
): Promise<CasesProjection>
export function semantic(
  kind: "data",
  since?: string | null
): Promise<DataProjection>
export function semantic(
  kind: "git",
  since?: string | null
): Promise<GitProjection>
export function semantic(
  kind: "runs",
  since?: string | null
): Promise<RunsProjection>
export function semantic(
  kind: SemanticKind,
  since?: string | null
): Promise<CasesProjection | DataProjection | GitProjection | RunsProjection> {
  return call(`semantic.${kind}`, { since: since ?? null }, SCAN_TIMEOUT_MS)
}

export function semanticDelta(
  since: Record<string, string | undefined>
): Promise<WorkspaceDelta> {
  return call<WorkspaceDelta>("semantic.delta", { since }, READ_TIMEOUT_MS)
}

export function refreshWorkspace(kinds?: string[]): Promise<WorkspaceDelta> {
  return call<WorkspaceDelta>(
    "workspace.refresh",
    { kinds: kinds ?? null },
    SCAN_TIMEOUT_MS
  )
}

export function readText(root: "engine" | "project", path: string): Promise<FileContent> {
  return call<FileContent>("fs.readText", { root, path }, READ_TIMEOUT_MS)
}

export interface WatchStatus {
  watching: boolean
  intervalMs?: number
  debounceMs?: number
  seq?: number
  pending?: number
  truncated?: boolean
  lastEventAt?: number | null
  roots?: { name: string; root: string }[]
}

export function watchStatus(): Promise<WatchStatus> {
  return call<WatchStatus>("watch.status", {}, READ_TIMEOUT_MS)
}

export interface AttachmentData {
  mime: string
  base64: string
}

export function readAttachment(dir: string, source: string): Promise<AttachmentData> {
  return call<AttachmentData>("run.attachment", { dir, source }, READ_TIMEOUT_MS)
}

/** Normalize any thrown value into the shared failure shape (also used by the store). */
export function toWorkspaceFailure(raw: unknown): WorkspaceFailure {
  return failureOf(raw)
}
