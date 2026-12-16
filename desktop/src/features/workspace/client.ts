/**
 * 运行时数据访问层的唯一 IPC 出口。
 *
 * 全部方法都走宿主的类型化命令（`host_*`）；纯浏览器预览没有宿主通道，这里
 * 抛 `E_NO_PROVIDER`，由 store 展示「不可用」，不伪造数据。
 */

import { invoke, isTauri } from "@tauri-apps/api/core"

import { HostError, type HostFailure } from "@/lib/host"
import type {
  CasesProjection,
  DataPayload,
  FileContent,
  GitProjection,
  ProjectionKind,
  RunsProjection,
  WorkspaceDelta,
  WorkspaceFailure,
  WorkspaceManifest,
} from "./types"
import {
  casesFromV2,
  dataFromV2,
  gitFromV2,
  type V2CaseUnit,
  type V2DataUnit,
  type V2GitStatus,
  type V2Projection,
} from "./v2"

export type SemanticKind = ProjectionKind

/**
 * Facts of the currently open workspace.
 *
 * `workspace.git` returns repo-relative paths while every other projection is
 * project-relative, so the Git mapping needs the project root; keeping the
 * manifest here is the single place that knows it.
 */
let openManifest: WorkspaceManifest | null = null

export function workspaceProjectRoot(): string | null {
  return openManifest?.projectRoot ?? null
}

export function workspacePython(): string | null {
  return openManifest?.python ?? null
}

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
  if (
    raw &&
    typeof raw === "object" &&
    !(raw instanceof HostError) &&
    typeof (raw as { code?: unknown }).code === "string" &&
    typeof (raw as { message?: unknown }).message === "string"
  ) {
    const plain = raw as HostFailure
    raw = new HostError(plain)
  }
  if (raw instanceof HostError) {
    const data = raw.data as
      | {
          code?: unknown
          stage?: unknown
          message?: unknown
          detail?: unknown
          hint?: unknown
          python?: unknown
          fix?: unknown
          kind?: unknown
        }
      | undefined
    const rawDetail = data?.detail
    const tools = Array.isArray(rawDetail)
      ? rawDetail
          .filter(
            (item): item is { name: string; ok?: unknown; message: string; detail?: unknown } =>
              typeof item === "object" &&
              item !== null &&
              typeof (item as { name?: unknown }).name === "string" &&
              typeof (item as { message?: unknown }).message === "string"
          )
          .map((item) => ({
            name: item.name,
            ok: item.ok === true,
            message: item.message,
            detail: typeof item.detail === "string" ? item.detail : null,
          }))
      : undefined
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
      detail:
        typeof rawDetail === "string"
          ? rawDetail
          : tools && tools.length > 0
            ? tools.map((item) => item.message).join("；")
            : Array.isArray(rawDetail)
              ? rawDetail
                  .filter((item): item is string => typeof item === "string")
                  .join("；") || null
              : null,
      hint: typeof data?.hint === "string" ? data.hint : null,
      python: typeof data?.python === "string" ? data.python : null,
      fix: typeof data?.fix === "string" ? data.fix : null,
      tools,
      kind: typeof data?.kind === "string" ? data.kind : null,
    }
  }
  return {
    code: "E_UNKNOWN",
    stage: "ipc",
    message: raw instanceof Error ? raw.message : "数据通道调用失败",
    detail: raw instanceof Error ? raw.name : String(raw),
  }
}

/** 调用宿主的类型化命令；浏览器预览没有宿主通道。 */
async function hostInvoke<T>(
  command: string,
  args: Record<string, unknown>
): Promise<T> {
  if (!isTauri()) {
    throw new WorkspaceError({
      code: "E_NO_PROVIDER",
      stage: "ipc",
      message: "当前为浏览器预览，没有宿主通道",
    })
  }
  try {
    return await invoke<T>(command, args)
  } catch (raw) {
    throw new WorkspaceError(failureOf(raw))
  }
}

/**
 * 调用允许以 `null` 表示「没有这条记录」的命令。
 *
 * 与 `hostInvoke` 分开：`null` 是宿主返回的业务结果，不能和「没有宿主通道」
 * 混为一谈，由调用方转成明确的业务错误。
 */
async function hostInvokeMaybe<T>(
  command: string,
  args: Record<string, unknown>
): Promise<T | null> {
  if (!isTauri()) {
    throw new WorkspaceError({
      code: "E_NO_PROVIDER",
      stage: "ipc",
      message: "当前为浏览器预览，没有宿主通道",
    })
  }
  try {
    return (await invoke<T | null>(command, args)) ?? null
  } catch (raw) {
    throw new WorkspaceError(failureOf(raw))
  }
}

function runMissing(message: string): WorkspaceError {
  return new WorkspaceError({ code: "E_RUN_NOT_FOUND", stage: "ipc", message })
}

/** 项目运行使用的完整引擎事实：`project.open` / `project.info` 的 `project.engine`。 */
export interface ProjectEngineSummary {
  id: string
  name: string
  version: string
  kind: string
  root: string
  profile: "readonly" | "runner" | "authoring" | "full"
  runnable: boolean
  editable: boolean
  capabilities: string[]
}

export interface ProjectRootSummary {
  id: string
  kind: string
  /** 根的绝对路径（`RootRule.path`），用于展示与外部打开。 */
  path: string
  /** 项目相对路径；根就是项目根时为空字符串。 */
  relative: string
  origin: "project" | "engine" | string
  writable: boolean
}

/** 旧 `.autotest/autotest.project.yaml`（仅兼容读取）里的一条根。 */
export interface ProjectFileRoot {
  id: string
  kind: string
  path: string
}

/** 磁盘上的旧版 v2 项目文件（仅兼容读取）；不存在时为 `null`。 */
export interface ProjectFileV2Summary {
  schemaVersion: number
  path: string
  roots: ProjectFileRoot[]
}

export interface ProjectSummary {
  id: string
  name: string
  root: string
  engine: ProjectEngineSummary | null
  /** `{python}` 解析到的解释器（项目配置优先，否则自动选择）。 */
  python?: string | null
  roots: ProjectRootSummary[]
  projectFileV2: ProjectFileV2Summary | null
  /** 打开时刻（ISO 8601），页面用来显示「什么时候读的这份配置」。 */
  openedAt?: string
}

export async function openProject(root: string): Promise<ProjectSummary> {
  const result = await hostInvoke<{ schemaVersion: number; project: ProjectSummary }>(
    "host_project_open",
    { path: root }
  )
  return result.project
}

export interface ProjectInfo {
  schemaVersion: number
  project: ProjectSummary | null
  /** 项目配置（根 + 解释器）；没有打开项目时为 null。 */
  config: ProjectConfig | null
  state: Record<string, unknown>
}

/**
 * 运行环境卡使用的引擎类型；与 `ProjectSummary.engine` 是同一份事实。
 * 页面直接用 `project.engine`，不再同时读取 `project.info.engine`。
 */
export type ProjectEngineInfo = ProjectEngineSummary

export type ProjectCheckStatus = "ok" | "warn" | "error"

/**
 * `project.validate` 的一条检查。
 *
 * 名字是稳定契约（`root` / `projectFile` / `engine` / `tool:<名>` / `root:<id>` /
 * `roots` / `git`），页面按名字前缀分组，不解析 message 文案。
 */
export interface ProjectValidationCheck {
  name: string
  status: ProjectCheckStatus
  message: string
  detail?: string | null
}

export interface ProjectValidation {
  valid: boolean
  root: string
  schemaVersion: number
  projectFileV2: ProjectFileV2Summary | null
  python: string | null
  checks: ProjectValidationCheck[]
  git: Record<string, unknown> | null
}

/**
 * 体检：引擎 / 解释器 / 工具链 / 每个根 / 旧项目文件（如有）/ Git。
 *
 * 会真实探测工具链（`python --version` 之类），所以只能由用户显式触发，
 * 不在打开页面时自动跑。`path` 省略时校验当前打开的项目。
 */
export function validateProject(path?: string | null): Promise<ProjectValidation> {
  return hostInvoke<ProjectValidation>(
    "host_project_validate",
    { path: path ?? null }
  )
}

/** 当前项目的完整事实（工作区、配置、引擎），「项目」页与只读降级用。 */
export function getProjectInfo(): Promise<ProjectInfo> {
  return hostInvoke<ProjectInfo>("host_project_info", {})
}

export interface ProjectInitResult {
  schemaVersion: number
  path: string
  roots: ProjectRootSummary[]
}

/** 项目配置里的一条根（用户维护的事实，不是从引擎目录猜出来的）。 */
export interface ProjectConfigRoot {
  id: string
  kind: string
  path: string
}

/**
 * 项目配置：根 + 解释器。引擎是应用级能力，不作为项目配置保存。
 *
 * 这是「项目配置」页维护的唯一输入，保存在应用数据目录；`file` 仅描述旧
 * 项目文件的兼容读取状态。
 */
export interface ProjectConfig {
  root: string
  configured: boolean
  /** 已保存的解释器路径；null 表示自动选择。 */
  python: string | null
  roots: ProjectConfigRoot[]
  updatedAt: string | null
  file: { path: string; relative: string; exists: boolean }
  /** 根目录旧位置的项目文件：已不再读取，只用于提示。 */
  legacyFile: { path: string; exists: boolean }
  store: { path: string; count: number }
  warning?: string
}

export interface SaveProjectConfigResult {
  schemaVersion: number
  path: string
  relative: string
  python: string | null
  roots: ProjectConfigRoot[]
  updatedAt: string
  config: ProjectConfig
}

/**
 * 保存项目配置并重新打开项目。
 *
 * 根由用户在前端维护，后端只做与解析器同一套规则的校验（不会按
 * `tests/`、`test_data/` 这类目录名去发现根——引擎的目录结构不代表项目的测试结构）。
 *
 * `python` 省略表示保留已保存的解释器；传 `""`/`null` 表示恢复自动选择。
 */
export function saveProjectConfig(options: {
  roots: ProjectConfigRoot[]
  python?: string | null
  path?: string | null
}): Promise<SaveProjectConfigResult> {
  return hostInvoke<SaveProjectConfigResult>(
    "host_project_config_set",
    {
      roots: options.roots,
      pythonPresent: options.python !== undefined,
      python: options.python?.trim() || null,
      path: options.path ?? null,
    }
  )
}

/** `project.python.detect` 的一个候选解释器（探测会真实启动短进程）。 */
export interface ProjectPythonCandidate {
  path: string
  source: string
  ok: boolean
  version: string | null
  /** pytest 版本；null 表示该解释器没有装 pytest。 */
  pytest: string | null
  error: string | null
}

/**
 * 探测项目可用的 Python 解释器。
 *
 * 显式动作：后端会逐个启动解释器执行 `import pytest`，不在打开项目时自动跑。
 */
export function detectProjectPythons(path?: string | null): Promise<{
  schemaVersion: number
  root: string
  configured: string | null
  effective: string | null
  candidates: ProjectPythonCandidate[]
}> {
  return hostInvoke(
    "host_project_python_detect",
    { path: path ?? null }
  )
}

/** `project.python.repair` 的结果：修了什么、还剩什么、下一步能否自动装。 */
export interface ToolchainRepair {
  schemaVersion: number
  ok: boolean
  root: string
  previousPython: string | null
  python: string | null
  changed: boolean
  installed: boolean
  /** 失败项；成功时为空。 */
  checks: { name: string; ok: boolean; message: string; detail?: string | null }[]
  candidates: ProjectPythonCandidate[]
  message: string
  hint: string | null
  /** 只差 pytest 时，前端可再点「安装 pytest」。 */
  canInstall: boolean
}

/**
 * 修复项目运行环境：挑一个能启动、且带 pytest 的解释器写回项目配置。
 *
 * `install` 只在用户点「安装 pytest」时为 true；普通「修复」不联网、不改
 * 依赖，只修正解释器选择。
 */
export function repairProjectToolchain(
  install = false,
  path?: string | null
): Promise<ToolchainRepair> {
  return hostInvoke(
    "host_project_python_repair",
    { path: path ?? null, install }
  )
}

/** 项目的读写边界（含 `engine` 只读根）。 */
export function getProjectRoots(): Promise<{
  schemaVersion: number
  projectRoot: string
  roots: ProjectRootSummary[]
}> {
  return hostInvoke("host_project_roots", {})
}

/** 一条目录建议：路径（项目相对）+ 数量 + 为什么推荐它。 */
export interface RootSuggestion {
  path: string
  files: number
  reason: string
}

/**
 * 扫描一个目录，给出用例 / 数据 / 代码根的建议（`project.scan`）。
 *
 * 只读、不写配置：建议来自目录里的真实文件，是否采用由用户在弹窗里决定。
 * 扫描不解析或绑定引擎包，也不返回引擎身份。
 */
export interface ProjectScanResult {
  schemaVersion: number
  path: string
  scanned: number
  truncated: boolean
  suggestions: {
    testCase: RootSuggestion[]
    testData: RootSuggestion[]
    /** 测试路径下的 Page Object 目录（page / pages），保存时作为 code 根。 */
    pages: RootSuggestion[]
    code: RootSuggestion[]
  }
  /**
   * 是否看起来是 pytest 项目。只支持 pytest，打开时据此自动使用内置引擎；
   * 这里是给弹窗解释用的证据，不参与运行时判断。
   */
  pytest?: {
    detected: boolean
    confidence: "none" | "medium" | "high"
    evidence: string[]
    testFiles: number
    testDirs: string[]
  }
}

export function scanProject(options: {
  path: string
}): Promise<ProjectScanResult> {
  return hostInvoke<ProjectScanResult>(
    "host_project_scan",
    { path: options.path }
  )
}

/** `project.paths` 的一条结果。 */
export interface ProjectPathCheck {
  path: string
  exists: boolean
  isDir: boolean
  error?: string | null
}

/** 批量检查项目相对路径是否存在（弹窗里当场提示写错的路径）。 */
export function checkProjectPaths(options: {
  path: string
  paths: string[]
}): Promise<{
  schemaVersion: number
  root: string
  results: ProjectPathCheck[]
}> {
  return hostInvoke(
    "host_project_paths",
    { path: options.path, paths: options.paths }
  )
}

/** 打开当前项目的工作区：v2 清单（能力、根、引擎、各域版本）。 */
export async function openWorkspace(): Promise<WorkspaceManifest> {
  const manifest = await hostInvoke<WorkspaceManifest>(
    "host_workspace_open",
    {}
  )
  openManifest = manifest
  return manifest
}

export function workspaceProjection(
  kind: "cases",
  since?: string | null
): Promise<CasesProjection>
export function workspaceProjection(
  kind: "data",
  since?: string | null
): Promise<DataPayload>
export function workspaceProjection(
  kind: "git",
  since?: string | null
): Promise<GitProjection>
export function workspaceProjection(
  kind: "runs",
  since?: string | null
): Promise<RunsProjection>
export function workspaceProjection(
  kind: SemanticKind,
  since?: string | null
): Promise<CasesProjection | DataPayload | GitProjection | RunsProjection>
export function workspaceProjection(
  kind: SemanticKind,
  since?: string | null
): Promise<CasesProjection | DataPayload | GitProjection | RunsProjection> {
  if (kind === "cases") {
    return hostInvoke<V2Projection<V2CaseUnit>>(
      "host_workspace_get",
      { kind, since: since ?? null }
    ).then(casesFromV2)
  }
  if (kind === "data") {
    return hostInvoke<V2Projection<V2DataUnit>>(
      "host_workspace_get",
      { kind, since: since ?? null }
    ).then(dataFromV2)
  }
  if (kind === "git") {
    return hostInvoke<V2GitStatus>(
      "host_workspace_git",
      {}
    ).then((raw) => gitFromV2(raw, workspaceProjectRoot()))
  }
  return hostInvoke<RunsProjection>(
    "host_workspace_runs",
    { limit: 50, since: since ?? null }
  )
}

export function workspaceDelta(
  since: Record<string, string | undefined>
): Promise<WorkspaceDelta> {
  return hostInvoke<WorkspaceDelta>(
    "host_workspace_delta",
    { since }
  )
}

export interface GroupRowsPayload {
  version: string
  groups: Record<string, Record<string, unknown>[]>
}

/** Lazy parameter rows for the data page; the projection no longer ships them. */
export function dataRows(ids: string[]): Promise<GroupRowsPayload> {
  return hostInvoke<GroupRowsPayload>(
    "host_workspace_data_rows",
    { ids }
  )
}

export function refreshWorkspace(kinds?: string[]): Promise<WorkspaceDelta> {
  return hostInvoke<WorkspaceDelta>(
    "host_workspace_refresh",
    { kinds: kinds ?? null }
  )
}

/**
 * 读取文本文件。
 *
 * `rootId` 省略时按「项目相对路径」在声明根里唯一解析（doc DC4）——用例与数据
 * 的 `locator.file` / `group.file` 都是项目相对路径，不需要前端知道根 id。
 */
export function readText(path: string, rootId?: string | null): Promise<FileContent> {
  return hostInvoke<FileContent>(
    "host_fs_read_text",
    { rootId: rootId ?? null, path }
  )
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
  return hostInvoke<WatchStatus>(
    "host_workspace_watch_status",
    {}
  )
}

/** 取消一次 v2 运行（command 走本地终止，adapter 转发给 Executor）。 */
export async function cancelRun(
  runId: string
): Promise<{ runId: string; state: string }> {
  const result = await hostInvokeMaybe<{ runId: string; state: string }>(
    "host_run_cancel",
    { runId }
  )
  if (result === null) {
    throw runMissing("该运行当前不在宿主中运行，无法取消")
  }
  return result
}

export interface StartedRun {
  runId: string
  state: string
  status: string
  startedAt: string
  label: string
}

export interface RunStatusPayload {
  runId: string
  state: string
  status: string
  startedAt?: string
  counts?: Record<string, number>
  message?: string | null
}

/**
 * 启动一次运行；立即返回 `runId`，进度靠 `run.status` 轮询。
 *
 * `targets` 是引擎目标（`CaseRow.runTarget`，缺省用用例 key）；`run.start`
 * 自带 `E_RUN_BUSY`（同一时刻只允许一个运行）与工具链门禁。
 */
export function startRun(
  targets: string[],
  options: { label?: string | null; timeoutSec?: number | null } = {}
): Promise<StartedRun> {
  return hostInvoke<StartedRun>(
    "host_run_start",
    {
      targets,
      filters: null,
      env: null,
      label: options.label ?? null,
      timeoutSec: options.timeoutSec ?? null,
    }
  )
}

/** 常规状态轮询：宿主默认不读日志，也不下发 `logTail` / `logLines`。 */
export async function runStatus(runId: string): Promise<RunStatusPayload> {
  const status = await hostInvokeMaybe<RunStatusPayload>(
    "host_run_status",
    { runId }
  )
  if (status === null) {
    throw runMissing("找不到该运行：它可能已结束或已从账本移除")
  }
  return status
}

export interface RunLogPayload {
  runId: string
  text: string
  path?: string | null
  lines?: number
}

/** 读取一次运行的持久化日志（账本 artifacts/run.log）。 */
export async function runLog(runId: string): Promise<RunLogPayload> {
  const payload = await hostInvokeMaybe<RunLogPayload>(
    "host_run_log",
    { runId }
  )
  if (payload === null) {
    throw runMissing("找不到该运行的日志")
  }
  return payload
}

export interface AttachmentData {
  mime: string
  base64: string
}

/** v2 运行附件：账本 artifacts 内的文件，`reference` 模式读取账本记录的目录。 */
export function runAttachment(runId: string, path: string): Promise<AttachmentData> {
  return hostInvoke<AttachmentData>(
    "host_run_attachment",
    { runId, path }
  )
}

/** Normalize any thrown value into the shared failure shape (also used by the store). */
export function toWorkspaceFailure(raw: unknown): WorkspaceFailure {
  return failureOf(raw)
}

export interface RecentProject {
  path: string
  name: string
  openedAt: string
}

/** 最近打开的项目（宿主会话状态文件，不依赖 localStorage）。 */
export function recentProjects(): Promise<{
  recent: RecentProject[]
  current: string | null
}> {
  return hostInvoke("host_project_recent", {})
}
export interface ImportedRun {
  id: string
  source: "import"
  counts: Record<string, number>
}

/**
 * 只读导入一个结果目录（CI 的 JUnit）。
 *
 * 只写宿主账本、不启动任何进程：导入的运行不能再次运行，也不会成为「当前运行」。
 */
export function importRun(
  dir: string,
  format?: "junit" | null,
  label?: string | null
): Promise<ImportedRun> {
  return hostInvoke<ImportedRun>(
    "host_run_import",
    { dir, format: format ?? null, label: label ?? null }
  )
}
