/**
 * 运行时数据访问层的类型。
 *
 * 数据来自 autotest-core 的语义 provider：每个文件一条 unit，store 只推进
 * 变化的文件/域。字段与 sidecar `semantic.*` 的返回一一对应。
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
  | "unavailable"

export type WorkspaceSource = "runtime" | "none"

export interface WorkspaceWarning {
  code: string
  level: "error" | "warn"
  message: string
}

/** 一次文件级语义单元：行、定义区间与源码内容版本。 */
export interface CaseFileUnit {
  uri: string
  version: string
  sourceHash: string | null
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
  /** 全量投影：前端需要整体替换而不是按文件合并。 */
  full?: boolean
}

export interface CasesDelta {
  version: string
  generatedAt: string
  meta: CaseIndexMeta
  fileOrder: string[]
  /** `null` 表示该文件已被删除。 */
  files: Record<string, CaseFileUnit | null>
  warnings: WorkspaceWarning[]
  unchanged?: boolean
  full?: boolean
}

export interface DataProjection {
  version: string
  generatedAt: string
  groups: RawDataGroup[]
  /** YAML 文件相对 `test_data/test_cases/` 的路径 → 内容版本。 */
  files: Record<string, string>
  warnings: WorkspaceWarning[]
  unchanged?: boolean
  full?: boolean
}

export interface GitProjection {
  version: string
  generatedAt: string
  repo: GitRepoMeta
  files: Record<string, GitFileState>
  warnings: WorkspaceWarning[]
  unchanged?: boolean
  full?: boolean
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

export interface WorkspaceDelta {
  workspaceId: string
  workspaceVersion: string
  ts: string
  reason: "watch" | "refresh" | "sync" | "run"
  versions: WorkspaceVersions
  kinds: {
    cases?: CasesDelta
    data?: DataProjection
    git?: GitProjection
    runs?: RunsProjection
  }
  warnings: WorkspaceWarning[]
  full?: boolean
}

export interface WorkspaceFailure {
  code: WorkspaceErrorCode
  stage: string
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
  | "E_WORKSPACE_CLOSED"
  | "E_PROJECT_NOT_FOUND"
  | "E_PROJECT_INVALID"
  | "E_ENGINE_NOT_FOUND"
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
  cases: CasesProjection | null
  data: DataProjection | null
  git: GitProjection | null
  runs: RunsProjection | null
  error: WorkspaceFailure | null
  /** 后台 cases 加载失败；用于区分“还在收集”和“已失败”。 */
  casesError: WorkspaceFailure | null
  /** 后台 Git 加载失败；与 casesError 分开，避免两个后台任务互相清错。 */
  gitError: WorkspaceFailure | null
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
  eol: "lf" | "crlf" | "cr"
  text: string
}

export interface WorkspaceManifest {
  workspaceId: string
  projectRoot: string
  engineRoot: string
  workspaceVersion: string
  providers: {
    kind: string
    granularity: "file" | "workspace"
    include: string[]
    globalInputs: string[]
    provides: string[]
    version: number
  }[]
  watching: boolean
  built: string[]
  complete?: string[]
  phase: WorkspacePhase
  generatedAt: string | null
}
