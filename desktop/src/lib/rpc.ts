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
  /** 注册表/信任/账本所在的应用数据目录。 */
  appData: string
  project: {
    id: string | null
    name: string | null
    root: string
    /** 项目文件里绑定的引擎 id（未绑定为 null）。 */
    engineId: string | null
    engineRoot: string | null
  } | null
  /** 当前绑定的引擎；未绑定或未注册时为 null。 */
  engine: {
    id: string
    name: string
    version: string
    kind: string
    source: string
    root: string
    trusted: boolean
    profile: "readonly" | "runner" | "authoring" | "full"
    runnable: boolean
    editable: boolean
    capabilities: string[]
  } | null
  /** `workspace.status()`：模式、能力、计数与版本（不是 `workspace.open`）。 */
  workspace: {
    mode: string
    opened: boolean
    available: Record<string, boolean>
    counts: Record<string, number>
    version: Record<string, string>
    engine: string | null
    trust: Record<string, unknown> | null
    executionMode: string | null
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

/**
 * A typed caller for one feature area with a default timeout.
 *
 * Every feature used to re-implement the same `rpc` + try/catch shell; one
 * factory keeps the error vocabulary identical across the three clients.
 */
export function sidecarCaller(defaultTimeoutMs: number) {
  return <T>(
    method: string,
    params: Record<string, unknown> = {},
    timeoutMs: number = defaultTimeoutMs,
  ): Promise<T> => rpc<T>(method, params, timeoutMs)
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

/** 诊断包：环境 + sidecar 状态 + 最近日志（已脱敏），用户可直接复制给支持人员。 */
export interface DiagnosticsBundle {
  /** 已落盘的诊断包路径。 */
  path: string
  bytes: number
  /** 完整 JSON 文本，已把用户名/AppData/临时目录换成占位符。 */
  text: string
  sidecar: unknown
  /** 日志尾部里带 ERROR / WARN 的行，方便一眼看到最近失败。 */
  recentProblems: string[]
}

/**
 * 导出诊断包。打包后的客户端没有控制台，失败原因只存在于日志里；这个命令把
 * 环境和日志压成一份 JSON 落盘并返回文本，不依赖任何模型或网络。
 */
export async function exportDiagnostics(): Promise<DiagnosticsBundle> {
  if (!isTauri()) {
    throw new SidecarError({
      code: "E_NO_PROVIDER",
      message: "当前为浏览器预览，无法导出诊断包",
    })
  }
  try {
    return await invoke<DiagnosticsBundle>("export_diagnostics")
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
