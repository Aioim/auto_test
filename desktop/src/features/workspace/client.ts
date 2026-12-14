/**
 * 运行时数据访问层的唯一 IPC 出口。
 *
 * 全部方法都走 autotest-core 的 `rpc` 命令；纯浏览器预览没有 sidecar，这里
 * 抛 `E_NO_PROVIDER`，由 store 展示「不可用」，不伪造数据。
 */

import { invoke, isTauri } from "@tauri-apps/api/core"

import { rpc, SidecarError, type SidecarFailure } from "@/lib/rpc"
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

export const SCAN_TIMEOUT_MS = 120_000
export const READ_TIMEOUT_MS = 30_000
//: A refresh may wait for several domains server-side (~90s budget).
export const REFRESH_TIMEOUT_MS = 120_000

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

export function workspaceTrusted(): boolean {
  const trust = openManifest?.trust as { ok?: unknown } | null | undefined
  return Boolean(trust?.ok)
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
    !(raw instanceof SidecarError) &&
    typeof (raw as { code?: unknown }).code === "string" &&
    typeof (raw as { message?: unknown }).message === "string"
  ) {
    const plain = raw as SidecarFailure
    raw = new SidecarError(plain)
  }
  if (raw instanceof SidecarError) {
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

/**
 * 优先走宿主的类型化命令；宿主没打开项目/没实现该方法时回落到 legacy `rpc`。
 *
 * 真正的业务错误（`E_ENGINE_*`、`E_CONFLICT` 等）不会被吞掉：只有「宿主没有这条
 * 通道」类错误才回落，否则两个实现的行为差异会被掩盖。
 */
const HOST_FALLBACK_CODES = new Set([
  "E_NO_PROVIDER",
  "E_PROJECT_NOT_FOUND",
  "E_UNSUPPORTED",
  "E_INVALID_PARAMS",
  "E_UNKNOWN",
])

async function hostOrRpc<T>(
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
      const failure = failureOf(raw)
      if (!HOST_FALLBACK_CODES.has(failure.code)) {
        throw new WorkspaceError(failure)
      }
    }
  }
  return call<T>(method, params, timeoutMs)
}

/** Like `hostOrRpc`, but `null` from the host also falls back to legacy `rpc`. */
async function hostOrRpcMaybe<T>(
  command: string,
  args: Record<string, unknown>,
  method: string,
  params: Record<string, unknown>,
  timeoutMs: number
): Promise<T> {
  if (isTauri()) {
    try {
      const result = await invoke<T | null>(command, args)
      if (result !== null && result !== undefined) {
        return result
      }
    } catch (raw) {
      const failure = failureOf(raw)
      if (!HOST_FALLBACK_CODES.has(failure.code)) {
        throw new WorkspaceError(failure)
      }
    }
  }
  return call<T>(method, params, timeoutMs)
}

/** 项目绑定的引擎事实：`project.open` 里 `project.engine` 的形状。 */
export interface ProjectEngineSummary {
  id: string
  name: string
  version: string
  kind: string
  root: string
  trusted: boolean
  profile: "readonly" | "runner" | "authoring" | "full"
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

/** `.autotest/autotest.project.yaml` 里的一条根（生成物里的原始声明，未解析成绝对路径）。 */
export interface ProjectFileRoot {
  id: string
  kind: string
  path: string
}

/** 磁盘上由项目配置生成的 v2 项目文件；未生成时为 `null`。 */
export interface ProjectFileV2Summary {
  schemaVersion: number
  path: string
  engine: { id: string } | null
  roots: ProjectFileRoot[]
}

/** 注册表里的一条引擎（`project.info.registry.engines`）。 */
export interface RegistryEngineEntry {
  id: string
  root: string
  enabled: boolean
  registeredAt: string
}

export interface ProjectSummary {
  id: string
  name: string
  root: string
  engine: ProjectEngineSummary | null
  engineRoot: string | null
  /** `{python}` 解析到的解释器（项目配置优先，否则自动选择）。 */
  python?: string | null
  roots: ProjectRootSummary[]
  writableRoots: string[]
  healthy: boolean
  warnings: string[]
  projectFileV2: ProjectFileV2Summary | null
  /** 打开时刻（ISO 8601），页面用来显示「什么时候读的这份配置」。 */
  openedAt?: string
}

export async function openProject(
  root: string,
  engineId?: string | null
): Promise<ProjectSummary> {
  const result = await hostOrRpc<{ schemaVersion: number; project: ProjectSummary }>(
    "host_project_open",
    { path: root, engineId: engineId ?? null },
    "project.open",
    { path: root, save: true, engineId: engineId ?? null },
    SCAN_TIMEOUT_MS
  )
  return result.project
}

export interface ProjectInfo {
  schemaVersion: number
  project: ProjectSummary | null
  /** 项目配置（引擎 + 根）；没有打开项目时为 null。 */
  config: ProjectConfig | null
  engine: ProjectEngineInfo | null
  registry: { path: string; engines: RegistryEngineEntry[]; warning?: string }
  state: Record<string, unknown>
}

/**
 * `project.info.engine`：当前绑定引擎的完整事实。
 *
 * 比 `ProjectSummary.engine` 多出 `source` / `runnable` / `editable` /
 * `capabilities`：页面用它说明「这个引擎能做什么」，不需要再拉一次 `engine.list`。
 */
export interface ProjectEngineInfo {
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
}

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
  projectFile: ProjectFileV2Summary | null
  engine: Record<string, unknown> | null
  checks: ProjectValidationCheck[]
  warnings: string[]
  git: Record<string, unknown> | null
}

/**
 * 体检：项目文件 / 引擎 / 工具链 / 每个根 / Git。
 *
 * 会真实探测工具链（`python --version` 之类），所以只能由用户显式触发，
 * 不在打开页面时自动跑。`path` 省略时校验当前打开的项目。
 */
export function validateProject(path?: string | null): Promise<ProjectValidation> {
  return hostOrRpc<ProjectValidation>(
    "host_project_validate",
    { path: path ?? null },
    "project.validate",
    { path: path ?? null },
    SCAN_TIMEOUT_MS
  )
}

/** 当前项目的绑定事实（引擎、根、警告），「项目」页与只读降级用。 */
export function getProjectInfo(): Promise<ProjectInfo> {
  return hostOrRpc<ProjectInfo>(
    "host_project_info",
    {},
    "project.info",
    {},
    READ_TIMEOUT_MS
  )
}

export interface ProjectInitResult {
  schemaVersion: number
  path: string
  engineId: string | null
  roots: ProjectRootSummary[]
}

/** 项目配置里的一条根（用户维护的事实，不是从引擎目录猜出来的）。 */
export interface ProjectConfigRoot {
  id: string
  kind: string
  path: string
}

/**
 * 项目配置：引擎 + 根。
 *
 * 这是「项目配置」页维护的唯一输入；项目里的
 * `.autotest/autotest.project.yaml` 由它生成（`file` 描述生成物的状态）。
 */
export interface ProjectConfig {
  root: string
  configured: boolean
  engineId: string | null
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
  engineId: string | null
  python: string | null
  roots: ProjectConfigRoot[]
  updatedAt: string
  config: ProjectConfig
}

/**
 * 保存项目配置并重新生成 `.autotest/autotest.project.yaml`。
 *
 * 根由用户在前端维护，后端只做与解析器同一套规则的校验（不会按
 * `tests/`、`test_data/` 这类目录名去发现根——引擎的目录结构不代表项目的测试结构）。
 *
 * `python` 省略表示保留已保存的解释器；传 `""`/`null` 表示恢复自动选择。
 */
export function saveProjectConfig(options: {
  /** 兼容旧调用；引擎选择已从产品界面移除，省略即不绑定。 */
  engineId?: string | null
  roots: ProjectConfigRoot[]
  python?: string | null
  path?: string | null
}): Promise<SaveProjectConfigResult> {
  return hostOrRpc<SaveProjectConfigResult>(
    "host_project_config_set",
    {
      engineId: options.engineId?.trim() ? options.engineId.trim() : null,
      roots: options.roots,
      pythonPresent: options.python !== undefined,
      python: options.python?.trim() || null,
      path: options.path ?? null,
    },
    "project.config.set",
    {
      engineId: options.engineId?.trim() ? options.engineId.trim() : null,
      roots: options.roots,
      path: options.path ?? null,
      ...(options.python === undefined
        ? {}
        : { python: options.python?.trim() || null }),
    },
    SCAN_TIMEOUT_MS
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
  return hostOrRpc(
    "host_project_python_detect",
    { path: path ?? null },
    "project.python.detect",
    { path: path ?? null },
    SCAN_TIMEOUT_MS
  )
}

/** `project.python.repair` 的结果：修了什么、还剩什么、下一步能否自动装。 */
export interface ToolchainRepair {
  schemaVersion: number
  ok: boolean
  root: string
  engineId: string | null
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

//: `pip install` 走的是显式按钮；给它比普通探测更长的上限。
export const REPAIR_TIMEOUT_MS = 240_000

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
  return hostOrRpc(
    "host_project_python_repair",
    { path: path ?? null, install },
    "project.python.repair",
    { path: path ?? null, install },
    REPAIR_TIMEOUT_MS
  )
}

/** 项目的读写边界（含 `engine` 只读根）。 */
export function getProjectRoots(): Promise<{
  schemaVersion: number
  projectRoot: string
  roots: ProjectRootSummary[]
}> {
  return hostOrRpc(
    "host_project_roots",
    {},
    "project.roots",
    {},
    READ_TIMEOUT_MS
  )
}

/** 一条目录建议：路径（项目相对）+ 数量 + 为什么推荐它。 */
export interface RootSuggestion {
  path: string
  files: number
  reason: string
}

/** 项目目录里发现的引擎包（扫描时识别，未注册也可以直接绑定）。 */
export interface ProjectEngineRef {
  /** 项目相对路径；"." 表示项目根本身就是引擎包。 */
  path: string
  id: string | null
  name?: string | null
  version?: string | null
  kind?: string | null
  /** 清单读不出来时为 null，并在 error 里说明。 */
  error?: string | null
  trusted?: boolean | null
}

/**
 * 扫描一个目录，给出用例 / 数据 / 代码根的建议（`project.scan`）。
 *
 * 只读、不写配置：建议来自目录里的真实文件（引擎的 testPatterns / 通用多语言
 * 模式），是否采用由用户在弹窗里决定。项目里自带的引擎目录不会被当成候选项，
 * 而是单独列在 `engines` 里，供弹窗作为可绑定引擎。
 */
export interface ProjectScanResult {
  schemaVersion: number
  path: string
  engineId: string | null
  scanned: number
  truncated: boolean
  suggestions: {
    testCase: RootSuggestion[]
    testData: RootSuggestion[]
    code: RootSuggestion[]
  }
  /** 项目目录里发现的引擎包（含项目根自身）。 */
  engines?: ProjectEngineRef[]
  /**
   * 是否看起来是 pytest 项目。只支持 pytest，所以打开时据此自动绑定内置
   * 引擎；这里是给弹窗解释用的证据，不参与运行时判断。
   */
  pytest?: {
    detected: boolean
    confidence: "none" | "medium" | "high"
    evidence: string[]
    testFiles: number
    testDirs: string[]
  }
  /** 引擎没解析到等非致命问题，给弹窗解释用。 */
  warnings?: string[]
}

export function scanProject(options: {
  path: string
  engineId?: string | null
}): Promise<ProjectScanResult> {
  return hostOrRpc<ProjectScanResult>(
    "host_project_scan",
    {
      path: options.path,
      engineId: options.engineId?.trim() ? options.engineId.trim() : null,
    },
    "project.scan",
    {
      path: options.path,
      engineId: options.engineId?.trim() ? options.engineId.trim() : null,
    },
    SCAN_TIMEOUT_MS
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
  return hostOrRpc(
    "host_project_paths",
    { path: options.path, paths: options.paths },
    "project.paths",
    { path: options.path, paths: options.paths },
    READ_TIMEOUT_MS
  )
}

/** 打开当前项目的工作区：v2 清单（能力、根、引擎、各域版本）。 */
export async function openWorkspace(): Promise<WorkspaceManifest> {
  const manifest = await hostOrRpc<WorkspaceManifest>(
    "host_workspace_open",
    {},
    "workspace.open",
    {},
    SCAN_TIMEOUT_MS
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
    return hostOrRpc<V2Projection<V2CaseUnit>>(
      "host_workspace_get",
      { kind, since: since ?? null },
      "workspace.get",
      { kind, since: since ?? null },
      SCAN_TIMEOUT_MS
    ).then(casesFromV2)
  }
  if (kind === "data") {
    return hostOrRpc<V2Projection<V2DataUnit>>(
      "host_workspace_get",
      { kind, since: since ?? null },
      "workspace.get",
      { kind, since: since ?? null },
      SCAN_TIMEOUT_MS
    ).then(dataFromV2)
  }
  if (kind === "git") {
    return hostOrRpc<V2GitStatus>(
      "host_workspace_git",
      {},
      "workspace.git",
      {},
      READ_TIMEOUT_MS
    ).then((raw) => gitFromV2(raw, workspaceProjectRoot()))
  }
  return hostOrRpc<RunsProjection>(
    "host_workspace_runs",
    { limit: 50, since: since ?? null },
    "workspace.runs",
    { since: since ?? null },
    READ_TIMEOUT_MS
  )
}

export function workspaceDelta(
  since: Record<string, string | undefined>
): Promise<WorkspaceDelta> {
  return hostOrRpc<WorkspaceDelta>(
    "host_workspace_delta",
    { since },
    "workspace.delta",
    { since },
    READ_TIMEOUT_MS
  )
}

export interface GroupRowsPayload {
  version: string
  groups: Record<string, Record<string, unknown>[]>
}

/** Lazy parameter rows for the data page; the projection no longer ships them. */
export function dataRows(ids: string[]): Promise<GroupRowsPayload> {
  return hostOrRpc<GroupRowsPayload>(
    "host_workspace_data_rows",
    { ids },
    "workspace.data.rows",
    { ids },
    READ_TIMEOUT_MS
  )
}

export function refreshWorkspace(kinds?: string[]): Promise<WorkspaceDelta> {
  return hostOrRpc<WorkspaceDelta>(
    "host_workspace_refresh",
    { kinds: kinds ?? null },
    "workspace.refresh",
    { kinds: kinds ?? null },
    REFRESH_TIMEOUT_MS
  )
}

/**
 * 读取文本文件。
 *
 * `rootId` 省略时按「项目相对路径」在声明根里唯一解析（doc DC4）——用例与数据
 * 的 `locator.file` / `group.file` 都是项目相对路径，不需要前端知道根 id。
 */
export function readText(path: string, rootId?: string | null): Promise<FileContent> {
  return call<FileContent>(
    "fs.readText",
    { rootId: rootId ?? null, path },
    READ_TIMEOUT_MS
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
  return hostOrRpc<WatchStatus>(
    "host_workspace_watch_status",
    {},
    "watch.status",
    {},
    READ_TIMEOUT_MS
  )
}

/** 取消一次 v2 运行（command 走本地终止，adapter 转发给 Executor）。 */
export function cancelRun(runId: string): Promise<{ runId: string; state: string }> {
  return hostOrRpcMaybe<{ runId: string; state: string }>(
    "host_run_cancel",
    { runId },
    "run.cancel",
    { runId },
    READ_TIMEOUT_MS
  )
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
  logTail?: string[]
  logLines?: number
  counts?: Record<string, number>
  message?: string | null
}

/**
 * 启动一次运行；立即返回 `runId`，进度靠 `run.status` 轮询。
 *
 * `targets` 是引擎目标（`CaseRow.runTarget`，缺省用用例 key）；`run.start`
 * 自带 `E_RUN_BUSY`（同一时刻只允许一个运行）与信任/工具链门禁。
 */
export function startRun(
  targets: string[],
  options: { label?: string | null; timeoutSec?: number | null } = {}
): Promise<StartedRun> {
  return hostOrRpc<StartedRun>(
    "host_run_start",
    {
      targets,
      filters: null,
      env: null,
      label: options.label ?? null,
      timeoutSec: options.timeoutSec ?? null,
    },
    "run.start",
    {
      targets,
      label: options.label ?? null,
      timeoutSec: options.timeoutSec ?? null,
    },
    READ_TIMEOUT_MS
  )
}

export function runStatus(runId: string): Promise<RunStatusPayload> {
  return hostOrRpcMaybe<RunStatusPayload>(
    "host_run_status",
    { runId },
    "run.status",
    { runId },
    READ_TIMEOUT_MS
  )
}

export interface RunLogPayload {
  runId: string
  text: string
  path?: string | null
  lines?: number
  chars?: number
}

/** 读取一次运行的持久化日志（账本 artifacts/run.log）。 */
export function runLog(runId: string): Promise<RunLogPayload> {
  return hostOrRpcMaybe<RunLogPayload>(
    "host_run_log",
    { runId },
    "run.log",
    { runId },
    READ_TIMEOUT_MS
  )
}

export interface AttachmentData {
  mime: string
  base64: string
}

/** v2 运行附件：账本 artifacts 内的文件（`reference` 模式由 sidecar 内部回落）。 */
export function runAttachment(runId: string, path: string): Promise<AttachmentData> {
  return hostOrRpc<AttachmentData>(
    "host_run_attachment",
    { runId, path },
    "run.attachment",
    { runId, path },
    READ_TIMEOUT_MS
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

/** 最近打开的项目（sidecar 状态文件，不依赖 localStorage）。 */
export function recentProjects(): Promise<{
  recent: RecentProject[]
  current: string | null
}> {
  return hostOrRpc(
    "host_project_recent",
    {},
    "project.recent",
    {},
    READ_TIMEOUT_MS
  )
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
  return hostOrRpc<ImportedRun>(
    "host_run_import",
    { dir, format: format ?? null, label: label ?? null },
    "run.import",
    { dir, format: format ?? null, label: label ?? null },
    SCAN_TIMEOUT_MS
  )
}
