/**
 * 运行时快照的类型。
 *
 * 与 `features/.../data/` 下的编译期生成文件同构：字段一一对应，只是数据来自
 * Tauri 命令而不是打包产物。派生层（`createCaseIndex` / `createTestDataIndex`）
 * 两种来源共用同一份类型，页面不需要知道数据是从哪来的。
 */

import type { CaseIndexMeta, CaseRow } from "../cases/types"
import type { DataSourceKey, GroupForm } from "../catalog/types"
import type { GitFileState, GitRepoMeta } from "../git/types"

/** 一个 YAML group 的原始事实；`issues` 由 TS 侧 `analyzeGroup()` 计算，不在这里。 */
export interface RawDataGroup {
  file: string
  group: string
  position: number
  form: GroupForm
  desc: string
  rows: Record<string, unknown>[]
  /** 组内首行的字段集；缺省时由派生层按首行推算。 */
  fields?: string[]
  bindings: RawBinding[]
  sources: DataSourceKey[]
}

/** 测试函数对某个 group 的引用（`@pytest.mark.yaml_data`）。 */
export interface RawBinding {
  testFile: string
  className: string
  testName: string
  markerLine: number
  params: string[]
  fixtures: string[]
}

/** 扫描期发现的问题：副本文件被跳过、YAML 语法错误、引用了不存在的 group。 */
export interface SnapshotWarning {
  code: string
  level: "error" | "warn"
  message: string
}

export interface Snapshot {
  /** 内容 hash（不含 generatedAt）；相同即「没有变化」。 */
  version: string
  generatedAt: string
  /** 命令层比对 `since` 的结果。 */
  unchanged: boolean
  cases: {
    meta: CaseIndexMeta
    rows: CaseRow[]
    /** 文件原文，键相对 `engine/`。 */
    sources: Record<string, string>
    /** `file::Class::func` → [起始行, 结束行]。 */
    ranges: Record<string, [number, number]>
  }
  data: {
    groups: RawDataGroup[]
    /** YAML 原文，键相对 `engine/test_data/test_cases/`。 */
    files: Record<string, string>
  }
  git: {
    repo: GitRepoMeta
    files: Record<string, GitFileState>
  }
  warnings: SnapshotWarning[]
}

/** 命令错误码；与 `src-tauri/src/snapshot.rs` 的 `ReloadError.code` 对齐。 */
export type ReloadErrorCode =
  | "E_NO_PROVIDER"
  | "E_IO"
  | "E_PARSE"
  | "E_SCHEMA"
  | "E_TIMEOUT"
  | "E_BUSY"
  /** 前端兜底：命令抛出的不是结构化错误（如字符串、运行时异常）。 */
  | "E_UNKNOWN"

export interface ReloadFailure {
  code: ReloadErrorCode
  stage: string
  message: string
  detail?: string | null
}
