/**
 * 编辑子系统的 IPC 出口。
 *
 * 保存、校验、新建、撤销、草稿、差异各有一个方法，全部走 sidecar 的编辑
 * 契约（`docs/sidecar-protocol.md` §4.4/§4.7）。路径都是**项目相对路径**，
 * 由宿主的 PathPolicy 解析到具体根；前端不知道根 id。
 */

import { invoke, isTauri } from "@tauri-apps/api/core"

import { SidecarError, sidecarCaller } from "@/lib/rpc"
import { workspaceProjectRoot } from "@/features/workspace/client"

export interface EditDiagnostic {
  file?: string
  line?: number
  column?: number
  severity: "error" | "warning" | string
  code: string
  message: string
}

export interface WriteResult {
  path: string
  version: string
  size: number
  eol: "lf" | "crlf" | "cr"
  writtenAt: number
  rootId: string
  rootKind: string
  projectPath: string
  writable: boolean
}

/**
 * 写入被拒绝时 sidecar 给的结构化证据（`E_IO` 的 `data.evidence`）。
 *
 * Windows 的 ``os.replace`` 对只读文件、只读目录、被占用三种情况返回同一个
 * 错误码，文案是给用户看的，按钮要靠这份证据决定，不能去解析中文。
 */
export interface WriteEvidence {
  readOnly?: boolean
  parentWritable?: boolean
  occupied?: boolean
}

export interface ValidateResult {
  ok: boolean
  level?: string
  path?: string
  diagnostics: EditDiagnostic[]
  skipped?: boolean
  reason?: string
}

export interface CreateResult {
  rootId: string
  path: string
  version: string
  templateId: string
}

export interface CreateField {
  name: string
  type: string
  required: boolean
  default?: unknown
}

export interface CreateRoot {
  id: string
  path: string
  writable: boolean
}

/** 清单 `authoring.create[]`：新建表单完全由引擎声明，前端不写死字段。 */
export interface CreateTemplate {
  id: string
  name: string
  template: string
  target: string
  rootKind: string
  roots: CreateRoot[]
  fields: CreateField[]
}

export interface CreateTemplatesResult {
  create: boolean
  engineId?: string
  templates: CreateTemplate[]
}

export interface UndoResult {
  path: string
  restoredAt: string
  size: number
  version: string
}

export interface DraftRecord {
  path: string
  projectId?: string
  version?: string | null
  size?: number
  updatedAt?: string
  text?: string
}

export interface GitDiff {
  available: boolean
  root?: string
  path?: string | null
  patch: string
  tracked?: boolean
  truncated?: boolean
  reason?: string
}

const EDIT_TIMEOUT_MS = 30_000
const DRAFT_TIMEOUT_MS = 15_000

const call = sidecarCaller(EDIT_TIMEOUT_MS)

const HOST_FALLBACK_CODES = new Set([
  "E_NO_PROVIDER",
  "E_PROJECT_NOT_FOUND",
  "E_UNSUPPORTED",
  "E_INVALID_PARAMS",
  "E_UNKNOWN",
])

function hostFailure(raw: unknown): SidecarError {
  const record = raw as { code?: unknown; message?: unknown; data?: unknown } | null
  if (record && typeof record.code === "string") {
    return new SidecarError({
      code: record.code,
      message: typeof record.message === "string" ? record.message : "",
      data: record.data,
    })
  }
  return new SidecarError({
    code: "E_UNKNOWN",
    message: raw instanceof Error ? raw.message : String(raw),
  })
}

async function hostOrCall<T>(
  command: string,
  args: Record<string, unknown>,
  method: string,
  params: Record<string, unknown>,
  timeoutMs: number
): Promise<T> {
  if (isTauri()) {
    try {
      return await invoke<T>(command, args)
    } catch (raw) {
      const failure = hostFailure(raw)
      if (!HOST_FALLBACK_CODES.has(failure.code)) {
        throw failure
      }
    }
  }
  return call<T>(method, params, timeoutMs)
}

/** 保存文本；`expectedVersion` 不一致时 sidecar 返回 `E_CONFLICT`。 */
export function writeText(
  path: string,
  text: string,
  options: {
    expectedVersion?: string | null
    rootId?: string | null
    /** 只在用户确认「去掉只读并重试」时为 true：sidecar 会清掉只读属性再写一次。 */
    clearReadOnly?: boolean
  } = {}
): Promise<WriteResult> {
  return hostOrCall<WriteResult>(
    "host_fs_write_text",
    {
      path,
      text,
      expectedVersion: options.expectedVersion ?? null,
      rootId: options.rootId ?? null,
      clearReadOnly: options.clearReadOnly ?? false,
    },
    "fs.writeText",
    {
      path,
      text,
      expectedVersion: options.expectedVersion ?? null,
      rootId: options.rootId ?? null,
      clearReadOnly: options.clearReadOnly ?? false,
    },
    EDIT_TIMEOUT_MS
  )
}

/** 只解析不执行的语法校验；`level` 缺省用引擎清单配置。 */
export function validateCase(
  path: string,
  text?: string,
  options: { level?: "syntax" | "collect" | "none" | null } = {}
): Promise<ValidateResult> {
  return hostOrCall<ValidateResult>(
    "host_case_validate",
    { path, text: text ?? null, level: options.level ?? null },
    "cases.validate",
    { path, text: text ?? null, level: options.level ?? null },
    EDIT_TIMEOUT_MS
  )
}

/** 新建入口的模板清单；没有引擎或引擎声明 `create` 能力时为空。 */
export function caseTemplates(): Promise<CreateTemplatesResult> {
  return hostOrCall<CreateTemplatesResult>(
    "host_case_templates",
    {},
    "cases.templates",
    {},
    EDIT_TIMEOUT_MS
  )
}

export function createCase(
  templateId: string,
  fields: Record<string, unknown>,
  options: { target?: string | null; rootId?: string | null } = {}
): Promise<CreateResult> {
  return hostOrCall<CreateResult>(
    "host_case_create",
    {
      templateId,
      fields,
      target: options.target ?? null,
      rootId: options.rootId ?? null,
    },
    "cases.create",
    {
      templateId,
      fields,
      target: options.target ?? null,
      rootId: options.rootId ?? null,
    },
    EDIT_TIMEOUT_MS
  )
}

export function undoEdit(path: string): Promise<UndoResult> {
  return hostOrCall<UndoResult>(
    "host_edit_undo",
    { path },
    "edit.undo",
    { path },
    EDIT_TIMEOUT_MS
  )
}

export function saveDraft(
  path: string,
  text: string,
  version?: string | null
): Promise<{ draft: DraftRecord }> {
  return hostOrCall(
    "host_draft_save",
    { path, text, version: version ?? null },
    "draft.save",
    { path, text, version: version ?? null },
    DRAFT_TIMEOUT_MS
  )
}

export function getDraft(path: string): Promise<{ draft: DraftRecord | null }> {
  return hostOrCall(
    "host_draft_get",
    { path },
    "draft.get",
    { path },
    DRAFT_TIMEOUT_MS
  )
}

export function clearDraft(path: string): Promise<{ cleared: boolean }> {
  return hostOrCall(
    "host_draft_clear",
    { path },
    "draft.clear",
    { path },
    DRAFT_TIMEOUT_MS
  )
}

export function gitDiff(
  path?: string | null,
  rootId?: string | null
): Promise<GitDiff> {
  return hostOrCall<GitDiff>(
    "host_git_diff",
    { path: path ?? null, rootId: rootId ?? null },
    "git.diff",
    { path: path ?? null, rootId: rootId ?? null },
    EDIT_TIMEOUT_MS
  )
}

/** `E_CONFLICT` 的载荷里带当前版本，供冲突对比使用。 */
export function conflictVersionOf(error: unknown): string | null {
  if (!(error instanceof SidecarError)) return null
  if (error.code !== "E_CONFLICT" && error.code !== "CONFLICT") return null
  const data = error.data as { detail?: unknown } | undefined
  return typeof data?.detail === "string" ? data.detail : null
}

/** `E_IO` 携带的写入证据；没有就返回 null（读失败、冲突等都不带）。 */
export function writeEvidenceOf(error: unknown): WriteEvidence | null {
  if (!(error instanceof SidecarError)) return null
  const data = error.data as { evidence?: WriteEvidence } | undefined
  return data?.evidence ?? null
}

/**
 * 用系统默认程序打开文件（只读引擎或不想用内置编辑器时的退路）。
 *
 * `path` 必须是宿主给的绝对路径（`fs.readText` 的 `absolutePath`）；Tauri 侧
 * 再校验一次「绝对、存在、且在项目根内」——`open_path` 是启动本地文件的
 * 原语，不能允许 WebView 指向项目外的可执行文件。
 */
export async function openExternally(path: string): Promise<void> {
  if (!isTauri()) {
    throw new Error("浏览器预览无法调用系统程序")
  }
  const projectRoot = workspaceProjectRoot()
  if (!projectRoot) {
    throw new Error("项目未打开，无法在外部打开文件")
  }
  await invoke("open_path", { path, projectRoot })
}
