/**
 * autotest-core sidecar client.
 *
 * The Rust `rpc` command owns the long-lived Python process; the WebView only
 * sends `{method, params}` and receives `result`. Sidecar notifications arrive
 * on the `rpc:event` Tauri event channel, not as command results.
 */

import { invoke, isTauri } from "@tauri-apps/api/core"
import { listen, type UnlistenFn } from "@tauri-apps/api/event"

export interface SidecarFailure {
  code: string
  message: string
  data?: unknown
}

export class SidecarError extends Error {
  readonly code: string
  readonly data?: unknown

  constructor(failure: SidecarFailure) {
    super(failure.message)
    this.name = "SidecarError"
    this.code = failure.code
    this.data = failure.data
  }
}

/** A sidecar `event` notification (`run.log`, `run.finished`, ...). */
export interface SidecarEvent {
  type: string
  ts: string
  [key: string]: unknown
}

export interface SidecarStatus {
  status: "idle" | "ready" | "down"
  pid?: number
  reason?: string
}

/** `ping` 的返回；只声明设置页需要的字段。 */
export interface SidecarPing {
  app: string
  appVersion: string
  protocolVersion: number
  pid: number
  python: string
  platform: string
  project: {
    id: string | null
    name: string | null
    root: string
    engineRoot: string | null
  } | null
  engineRoot: string | null
  /** 语义 worker 是否存在（旧字段 snapshotScript 已移除）。 */
  semanticWorker: boolean
  workspace: {
    workspaceId: string
    phase: string
    watching: boolean
  } | null
}

export function hasSidecarChannel(): boolean {
  return isTauri()
}

/**
 * Call one JSON-RPC method.
 *
 * `timeoutMs` must be larger than the server-side scan/run budget; the default
 * 30s matches the sidecar RPC timeout.
 */
export async function rpc<T>(
  method: string,
  params: Record<string, unknown> | unknown[] = {},
  timeoutMs?: number,
): Promise<T> {
  if (!isTauri()) {
    throw new SidecarError({
      code: "E_NO_PROVIDER",
      message: "当前为浏览器预览，没有 sidecar 通道",
    })
  }
  try {
    return await invoke<T>("rpc", { method, params, timeoutMs })
  } catch (raw) {
    throw new SidecarError(normalizeFailure(raw))
  }
}

export async function sidecarStatus(): Promise<SidecarStatus> {
  if (!isTauri()) {
    return { status: "down", reason: "browser preview" }
  }
  try {
    return await invoke<SidecarStatus>("sidecar_status")
  } catch (raw) {
    const failure = normalizeFailure(raw)
    return { status: "down", reason: failure.message }
  }
}

/** Stop the current child (if any); the next `rpc` call starts a fresh one. */
export async function restartSidecar(): Promise<SidecarStatus> {
  if (!isTauri()) {
    throw new SidecarError({
      code: "E_NO_PROVIDER",
      message: "当前为浏览器预览，无法重启 sidecar",
    })
  }
  try {
    return await invoke<SidecarStatus>("sidecar_restart")
  } catch (raw) {
    throw new SidecarError(normalizeFailure(raw))
  }
}

export function onSidecarEvent(
  listener: (event: SidecarEvent) => void,
): Promise<UnlistenFn> {
  if (!isTauri()) return Promise.resolve(() => {})
  return listen<SidecarEvent>("rpc:event", (event) => listener(event.payload))
}

export function onSidecarStatus(
  listener: (status: SidecarStatus) => void,
): Promise<UnlistenFn> {
  if (!isTauri()) return Promise.resolve(() => {})
  return listen<SidecarStatus>("sidecar:status", (event) => listener(event.payload))
}

function normalizeFailure(raw: unknown): SidecarFailure {
  if (raw && typeof raw === "object" && "code" in raw && "message" in raw) {
    const failure = raw as SidecarFailure
    return {
      code: typeof failure.code === "string" ? failure.code : "E_UNKNOWN",
      message: typeof failure.message === "string" ? failure.message : "sidecar 调用失败",
      data: failure.data,
    }
  }
  return {
    code: "E_UNKNOWN",
    message: typeof raw === "string" ? raw : "sidecar 调用失败",
  }
}
