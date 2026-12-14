/**
 * Host error vocabulary and event bridge.
 *
 * Every Tauri command returns the same `{code, message, data}` failure shape.
 * Workspace notifications (`workspace.changed`, `run.log`, ...) arrive on the
 * `host:event` Tauri event channel, not as command results.
 */

import { invoke, isTauri } from "@tauri-apps/api/core"
import { listen, type UnlistenFn } from "@tauri-apps/api/event"

export interface HostFailure {
  code: string
  message: string
  data?: unknown
}

export class HostError extends Error {
  readonly code: string
  readonly data?: unknown

  constructor(failure: HostFailure) {
    super(failure.message)
    this.name = "HostError"
    this.code = failure.code
    this.data = failure.data
  }
}

/** A host `event` notification (`run.log`, `run.finished`, ...). */
export interface HostEvent {
  type: string
  ts: string
  [key: string]: unknown
}

/** 诊断包：环境 + 宿主状态 + 最近日志（已脱敏），用户可直接复制给支持人员。 */
export interface DiagnosticsBundle {
  /** 已落盘的诊断包路径。 */
  path: string
  bytes: number
  /** 完整 JSON 文本，已把用户名/AppData/临时目录换成占位符。 */
  text: string
  host: unknown
  /** 日志尾部里带 ERROR / WARN 的行，方便一眼看到最近失败。 */
  recentProblems: string[]
}

/**
 * 导出诊断包。打包后的客户端没有控制台，失败原因只存在于日志里；这个命令把
 * 环境和日志压成一份 JSON 落盘并返回文本，不依赖任何模型或网络。
 */
export async function exportDiagnostics(): Promise<DiagnosticsBundle> {
  if (!isTauri()) {
    throw new HostError({
      code: "E_NO_PROVIDER",
      message: "当前为浏览器预览，无法导出诊断包",
    })
  }
  try {
    return await invoke<DiagnosticsBundle>("export_diagnostics")
  } catch (raw) {
    throw new HostError(normalizeFailure(raw))
  }
}

export function onHostEvent(
  listener: (event: HostEvent) => void,
): Promise<UnlistenFn> {
  if (!isTauri()) return Promise.resolve(() => {})
  return listen<HostEvent>("host:event", (event) => listener(event.payload))
}

function normalizeFailure(raw: unknown): HostFailure {
  if (raw && typeof raw === "object" && "code" in raw && "message" in raw) {
    const failure = raw as HostFailure
    return {
      code: typeof failure.code === "string" ? failure.code : "E_UNKNOWN",
      message: typeof failure.message === "string" ? failure.message : "宿主调用失败",
      data: failure.data,
    }
  }
  return {
    code: "E_UNKNOWN",
    message: typeof raw === "string" ? raw : "宿主调用失败",
  }
}
