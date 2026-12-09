/**
 * 路径自动识别的 IPC 出口。
 *
 * 纯浏览器预览（`npm run dev` 不开 Tauri 壳）没有文件系统权限，这里明确报
 * `E_NO_PROVIDER`，页面降级为「仅桌面端可自动识别」；不伪造识别结果。
 */

import { invoke, isTauri } from "@tauri-apps/api/core"

import {
  isPathKind,
  normalizeInspection,
} from "./project-path-rules.ts"
import type { PathInspection, PathKind } from "./project-path-rules.ts"

export class InspectionError extends Error {
  readonly code: string
  readonly detail: string | null

  constructor(code: string, message: string, detail: string | null = null) {
    super(message)
    this.name = "InspectionError"
    this.code = code
    this.detail = detail
  }
}

/** 自动发现的一条候选路径。 */
export interface DiscoveredPath {
  kind: PathKind
  name: string
  path: string
  reason: string
  fileCount: number
}

export interface ProjectDiscovery {
  resolvedRoot: string
  scanRoot: string
  candidates: DiscoveredPath[]
  warnings: string[]
  truncated: boolean
}

/** 当前环境能否扫描本地目录。 */
export function hasInspectionChannel(): boolean {
  return isTauri()
}

/** 自动发现与自动识别共用同一个桌面端通道。 */
export function hasDiscoveryChannel(): boolean {
  return isTauri()
}

export type InspectPathInput = {
  rootPath: string
  /** 相对路径的解析基准；空字符串 / 省略表示项目根。 */
  basePath?: string
  path: string
  kind: PathKind
}

/**
 * 扫描一个路径并返回识别结果。
 *
 * 命令返回的缺失目录 / 文件不是异常，而是 `status: "error"` 的正常结果；
 * 只有 IPC 或结构不可用时才抛 `InspectionError`。
 */
export async function inspectProjectPath(
  input: InspectPathInput
): Promise<PathInspection> {
  if (!isTauri()) {
    throw new InspectionError(
      "E_NO_PROVIDER",
      "自动识别只在桌面端可用",
      "浏览器预览没有文件系统访问权限"
    )
  }

  let raw: unknown
  try {
    raw = await invoke<unknown>("inspect_project_path", {
      rootPath: input.rootPath,
      basePath: input.basePath ?? "",
      path: input.path,
      kind: input.kind,
    })
  } catch (error) {
    throw toInspectionError(error)
  }

  const inspection = normalizeInspection(raw)
  if (!inspection) {
    throw new InspectionError(
      "E_SCHEMA",
      "自动识别返回的结构无法识别",
      "命令返回的字段与前端约定不一致"
    )
  }
  return inspection
}

/**
 * 扫描项目根目录，返回可选的代码 / 测试数据 / 测试用例路径。
 *
 * 新克隆的项目没有历史配置，这个结果用于“一键填入”而不是直接落库；
 * 用户确认后才会变成项目路径。
 */
export async function discoverProjectPaths(
  rootPath: string,
  scanPath = ""
): Promise<ProjectDiscovery> {
  if (!isTauri()) {
    throw new InspectionError(
      "E_NO_PROVIDER",
      "自动发现只在桌面端可用",
      "浏览器预览没有文件系统访问权限"
    )
  }

  let raw: unknown
  try {
    raw = await invoke<unknown>("discover_project_paths", {
      rootPath,
      scanPath,
    })
  } catch (error) {
    throw toInspectionError(error)
  }

  if (!isRecord(raw)) {
    throw new InspectionError(
      "E_SCHEMA",
      "自动发现返回的结构无法识别",
      "命令返回的不是对象"
    )
  }

  const candidates: DiscoveredPath[] = []
  const seen = new Set<string>()
  const rawCandidates = Array.isArray(raw.candidates) ? raw.candidates : []
  for (const item of rawCandidates) {
    if (!isRecord(item) || !isPathKind(item.kind)) continue
    const path = asString(item.path).trim()
    const name = asString(item.name).trim()
    if (!path || !name) continue
    const key = `${item.kind}:${path.toLowerCase()}`
    if (seen.has(key) || candidates.length >= 12) continue
    seen.add(key)
    const fileCount = Number(item.fileCount)
    candidates.push({
      kind: item.kind,
      name: name.slice(0, 60),
      path,
      reason: asString(item.reason).trim().slice(0, 200),
      fileCount:
        Number.isFinite(fileCount) && fileCount >= 0
          ? Math.floor(fileCount)
          : 0,
    })
  }

  return {
    resolvedRoot: asString(raw.resolvedRoot),
    scanRoot: asString(raw.scanRoot),
    candidates,
    warnings: Array.isArray(raw.warnings)
      ? raw.warnings
          .map((warning) => asString(warning).trim())
          .filter(Boolean)
          .slice(0, 8)
      : [],
    truncated: raw.truncated === true,
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

function asString(value: unknown): string {
  return typeof value === "string" ? value : ""
}

function toInspectionError(raw: unknown): InspectionError {
  if (raw && typeof raw === "object") {
    const record = raw as Record<string, unknown>
    const code = typeof record.code === "string" ? record.code : "E_IO"
    const message =
      typeof record.message === "string" ? record.message : "自动识别失败"
    const detail = typeof record.detail === "string" ? record.detail : null
    return new InspectionError(code, message, detail)
  }
  return new InspectionError(
    "E_IO",
    typeof raw === "string" ? raw : "自动识别失败"
  )
}
