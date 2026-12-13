/**
 * 运行时数据访问层的类型。
 *
 * 数据来自 autotest-core 的 v2 工作区：`workspace.get` 每个文件一条 unit，
 * `workspace.delta` 只报告哪些域变了（读方重新拉取该域的完整投影）。展示形状
 * 由前端自己维护（见 `v2.ts`），sidecar 不再产出 UI 结构。
 */

import type { CaseIndexMeta, CaseRow } from "../cases/types"
import type { RawDataGroup } from "../catalog/types"
import type { GitFileState, GitRepoMeta } from "../git/types"
import type { RunIndex } from "../runs/types"

export type WorkspacePhase =
  | "idle"
  | "connecting"
  | "building"
  | "ready"
  | "error"
  /** 通道在，但没有当前项目：空状态，不是失败。 */
  | "unconfigured"
  | "unavailable"

export type WorkspaceSource = "runtime" | "none"

/** 可以独立读取/刷新的投影域。 */
export type ProjectionKind = "cases" | "data" | "git" | "runs"

/** 一个构建域（data / cases / junit / git / runs）的状态机。 */
export interface BuildInfo {
  domain: string
  kinds: string[]
  state: "idle" | "queued" | "running" | "ok" | "error"
  attempt: number
  reason: string
  queuedAt: string | null
  startedAt: string | null
  finishedAt: string | null
  elapsedMs: number
  error: WorkspaceFailure | null
}

export interface WorkspaceWarning {
  code: string
  level: "error" | "warn"
  message: string
}

/** 一次文件级语义单元：行与定义区间（内容版本由 `fs.readText` 提供）。 */
export interface CaseFileUnit {
  uri: string
  version: string
  rows: CaseRow[]
  ranges: Record<string, [number, number]>
}

export interface CasesProjection {
  version: string
  generatedAt: string
  meta: CaseIndexMeta
  fileOrder: string[]
  files: Record<string, CaseFileUnit>
  warnings: WorkspaceWarning[]
  unchanged?: boolean
}

/** Counts of the data projection; the page shows them without walking groups. */
export interface DataMeta {
  fileCount: number
  groupCount: number
  rowCount: number
  /** 项目相对的数据根（`test_data/test_cases`）；拼接文件路径用。 */
  dataRoot?: string
}

/** One YAML file's groups; also the unit of a data projection. */
export interface DataFileSlice {
  version: string
  groups: RawDataGroup[]
}

export interface DataProjection {
  version: string
  generatedAt: string
  meta: DataMeta
  fileOrder: string[]
  /** YAML 文件相对 `test_data/test_cases/` 的路径 → 该文件的切片。 */
  files: Record<string, DataFileSlice>
  /** 由 `files` 展平（store 维护），页面只读这一份。 */
  groups: RawDataGroup[]
  warnings: WorkspaceWarning[]
  unchanged?: boolean
}

/** Wire shape of `workspace.get(data)` / full refresh: no flattened `groups` yet. */
export type DataPayload = Omit<DataProjection, "groups">

export interface GitProjection {
  version: string
  generatedAt: string
  repo: GitRepoMeta
  files: Record<string, GitFileState>
  /** 变更文件超过宿主上限被截断；页面必须明示，不能当成完整快照。 */
  truncated?: boolean
  warnings: WorkspaceWarning[]
  unchanged?: boolean
}

export interface RunsProjection {
  version: string
  generatedAt: string
  index: RunIndex
  warnings: WorkspaceWarning[]
  unchanged?: boolean
  full?: boolean
}

export interface WorkspaceVersions {
  cases?: string
  data?: string
  git?: string
  runs?: string
}

/**
 * v2 delta：只说“哪些域变了”。
 *
 * 载荷留在 sidecar 里，读方按 `changed` 重新拉取对应域的完整投影 —— 这样只有
 * 一份投影形状（`workspace.get`），推送和首屏不会各说一套。
 */
export interface WorkspaceDelta {
  workspaceId: string
  workspaceVersion: string
  ts: string
  reason: "watch" | "refresh" | "sync" | "run"
  versions: WorkspaceVersions
  changed: Partial<Record<ProjectionKind, boolean>>
}

export interface WorkspaceFailure {
  code: WorkspaceErrorCode
  stage: string
  message: string
  detail?: string | null
  /** 后端给的下一步（`E_TOOLCHAIN`/`E_UNTRUSTED` 的可操作提示）。 */
  hint?: string | null
  /** 失败涉及的解释器；错误卡直接显示，不再只给工具名。 */
  python?: string | null
  /** 稳定动作 id（如 `project.python.repair`），前端据此提供「修复」。 */
  fix?: string | null
  /** `E_TOOLCHAIN` 的逐项工具结果。 */
  tools?: WorkspaceToolCheck[]
  /** 失败/构建中的 provider kind（来自 sidecar 的 `kind` 字段）。 */
  kind?: string | null
}

export interface WorkspaceToolCheck {
  name: string
  ok: boolean
  message: string
  detail?: string | null
}

export type WorkspaceErrorCode =
  | "E_NO_PROVIDER"
  | "E_IO"
  | "E_PARSE"
  | "E_SCHEMA"
  | "E_TIMEOUT"
  | "E_BUSY"
  | "E_NOT_FOUND"
  | "E_NOT_DIR"
  | "E_OUTSIDE_ROOT"
  | "E_TOO_LARGE"
  | "E_BINARY"
  | "E_INVALID_PATH"
  | "E_UNSUPPORTED"
  | "E_UNSUPPORTED_FILTER"
  | "E_RESULTS"
  | "E_WORKSPACE_CLOSED"
  | "E_PROJECT_NOT_FOUND"
  | "E_PROJECT_INVALID"
  | "E_ENGINE_NOT_FOUND"
  | "E_ENGINE_SCHEMA"
  | "E_ENGINE_PATH"
  | "E_ENGINE_PROTOCOL"
  | "E_ENGINE_UNAVAILABLE"
  | "E_ENGINE_TIMEOUT"
  | "E_ENGINE_CRASH"
  | "E_UNTRUSTED"
  | "E_TOOLCHAIN"
  | "E_READONLY"
  | "E_NOT_AUTHORABLE"
  | "E_CONFLICT"
  | "E_GIT_FAILED"
  | "E_RUN_NOT_FOUND"
  | "E_RUN_BUSY"
  | "E_CANCELED"
  | "E_STALE"
  | "E_UNKNOWN"

export interface WorkspaceState {
  phase: WorkspacePhase
  source: WorkspaceSource
  workspaceId: string | null
  workspaceVersion: string | null
  versions: WorkspaceVersions
  /** 引擎能力（`workspace.open.available`）；null = 尚未打开。 */
  available: WorkspaceCapabilities | null
  /**
   * 绑定的引擎（`workspace.open.engine`）；null = 没有可用引擎（项目没配引擎，
   * 或者清单读不出来）。空态要靠它区分「没引擎」和「引擎不提供 cases」。
   */
  engine: WorkspaceEngine | null
  /** 已声明的根（`workspace.open.roots`）；用来解释「没有用例根」这类空态。 */
  roots: WorkspaceRoot[]
  /** Per-domain build state; the UI shows progress instead of a fake error. */
  builds: Record<string, BuildInfo>
  cases: CasesProjection | null
  data: DataProjection | null
  git: GitProjection | null
  runs: RunsProjection | null
  error: WorkspaceFailure | null
  /** 后台 cases 加载失败；用于区分“还在收集”和“已失败”。 */
  casesError: WorkspaceFailure | null
  /** 后台 Git 加载失败；与 casesError 分开，避免两个后台任务互相清错。 */
  gitError: WorkspaceFailure | null
  /** 运行账本加载失败；与其它域分开，成功重读后自动清除。 */
  runsError: WorkspaceFailure | null
  /** 最近一次收到推送/提交的时间（ms）；0 表示还没有。 */
  lastEventAt: number
  /** 最近一次成功加载的时间（ms）。 */
  loadedAt: number
  /** 手动「重新扫描」进行中。 */
  refreshing: boolean
  /** 已应用的推送数量；页头变化徽标用。 */
  eventCount: number
  /** 是否已经请求过 runs（懒加载只发生一次）。 */
  runsRequested: boolean
}

export interface FileContent {
  path: string
  version: string
  size: number
  mtimeMs: number
  /** 磁盘文件的主导换行（信息性；线上文本恒为 LF）。 */
  eol: "lf" | "crlf" | "cr"
  /** 始终是 LF：换行与 BOM 由 sidecar 在写入时按原文件恢复。 */
  text: string
  /** 宿主机上的绝对路径（仅用于「在外部打开」）。 */
  absolutePath?: string
  rootId?: string
}

/** 工作区能力：某个域是否由当前引擎提供。 */
export interface WorkspaceCapabilities {
  cases: boolean
  data: boolean
  run: boolean
  edit: boolean
}

/** 引擎清单事实（不参与路径推断）。 */
export interface WorkspaceEngine {
  id: string
  version: string
  root: string
  /** 编辑门禁；由 sidecar 按信任与能力算出，前端不重算。 */
  profile: "readonly" | "runner" | "authoring" | "full"
}

/** 项目的读写边界：一个声明根。 */
export interface WorkspaceRoot {
  id: string
  kind: string
  /** 项目相对路径（`.` 表示项目根）。 */
  path: string
}

/** `workspace.open` 的 v2 载荷：能力、根、引擎与各域版本。 */
export interface WorkspaceManifest {
  schemaVersion: number
  workspaceId: string
  projectRoot: string
  engineRoot: string
  /** 引擎 `{python}` 解析到的解释器；用于「复制运行命令」。 */
  python: string | null
  engine: WorkspaceEngine | null
  roots: WorkspaceRoot[]
  available: WorkspaceCapabilities
  version: WorkspaceVersions
  workspaceVersion: string
  watching: boolean
  trust: Record<string, unknown> | null
}
