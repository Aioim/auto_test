/**
 * 用例管理页的领域类型。
 *
 * 一行 = 一个 pytest nodeid。数据不是手写的演示值，而是
 * `engine/scripts/export_case_index.py` 从 `pytest --collect-only` 导出、并合并最近
 * 一次运行结果的只读快照（`data/case-index.ts`，生成文件）。
 *
 * Git 状态不写进 case-index：532 条用例共享 42 个文件，运行时按文件查
 * `features/git` 的快照即可，避免生成文件里重复 532 份 Git 对象。
 */

import type { GitFileState, GitFilter } from "../git/types"

export type CaseSuite = "api" | "e2e" | "unit"
export type CaseState = "passed" | "failed" | "skipped" | "error"

/** 跳过归因：静态条件与运行期 skip 走同一套分类，便于筛选与统计。 */
export type SkipKind =
  | "browser"
  | "api-env"
  | "network"
  | "db"
  | "visual"
  | "env"
  | "other"

/** 资产分类：业务标签 / 示例 / 框架自测。只按索引里能证明的字段推导。 */
export type CaseAsset = "business" | "sample" | "framework"
export type CaseTab = "all" | CaseAsset

/** 智能视图：与资产 tab 正交，计数可重叠。 */
export type CaseQuick =
  | "none"
  | "ready"
  | "skipped"
  | "unrun"
  | "failed"
  | "needsMeta"
  | "attention"

/** 可作为按钮/筛选展示的 quick，不含 none。 */
export type CaseQuickFilter = Exclude<CaseQuick, "none">

export type SortKey = "order" | "title" | "file" | "duration" | "commit"
export type DetailTab = "overview" | "source" | "data" | "run" | "history"
export type BoundFilter = "any" | "bound" | "unbound"

/** 行操作：全部落到剪贴板或详情页，没有"假执行"。 */
export type CaseAction =
  | "copy-command"
  | "copy-nodeid"
  | "copy-path"
  | "open-source"
  | "open-data"

export interface CaseSkip {
  reason: string
  source: "skipif" | "skip"
}

export interface CaseDataBinding {
  file: string
  group: string
  /** 由该 group 提供、测试函数实际声明的字段名。 */
  fields: string[]
}

export interface CaseRun {
  state: CaseState
  durationMs: number
  message: string | null
}

/** 生成文件的原始行；字段与 export_case_index.py 的输出一一对应。 */
export interface CaseRow {
  id: string
  /** 相对 `engine/` 的路径，例如 `tests/unit/test_cache_utils.py`。 */
  file: string
  /** `def` 所在行（1-based）。 */
  line: number
  /** `def` 块各行原文（多行签名会一直读到 `:` 结尾那行），源码片段用。 */
  defLine: string[]
  className: string | null
  func: string
  param: string | null
  /** allure 标题（已代入参数）→ docstring 首行 → 函数名。 */
  title: string
  doc: string | null
  markers: string[]
  feature: string | null
  story: string | null
  severity: string | null
  /** 仅静态可判定的跳过条件。 */
  skip: CaseSkip | null
  data: CaseDataBinding | null
  fixtures: string[]
  decorators: string[]
  signature: string
  lastRun: CaseRun | null
}

export interface CaseSkipInfo {
  kind: SkipKind
  reason: string
  /** static：收集期即可判定；run：上次运行真的跳过了。 */
  source: "static" | "run"
}

/** 页面使用的派生条目：原始行 + 便于筛选/渲染的结论。 */
export interface CaseItem extends CaseRow {
  suite: CaseSuite
  asset: CaseAsset
  /** docstring 首行且不与标题重复时作为列表第二行说明。 */
  description: string | null
  /** 同一 (file, class, func) 下的参数实例总数；非参数化为 1。 */
  paramTotal: number
  /** null 表示未发现跳过条件（不等于"一定能跑通"）。 */
  skipInfo: CaseSkipInfo | null
  /** title 退化成函数名时去掉 test_ 前缀，避免整列都是 test_xxx。 */
  displayTitle: string
  /** 所在文件的 Git 状态；null 表示 Git 快照未收录。 */
  git: GitFileState | null
  order: number
}

export interface CaseFilters {
  /** 资产分区：全部 / 业务标签 / 示例 / 框架自测。 */
  tab: CaseTab
  /** 智能视图：无跳过 / 跳过 / 未运行 / 失败 / 待完善 / 需关注。 */
  quick: CaseQuick
  q: string
  /** 目录（`tests/unit`）或文件（`tests/unit/test_x.py`）前缀。 */
  scope: string | null
  markers: string[]
  skipKinds: SkipKind[]
  bound: BoundFilter
  git: GitFilter[]
  sort: SortKey
}

export interface CaseCounts {
  all: number
  /** 唯一 (file, class, func) 数；539 个 nodeid 里只有 461 个定义。 */
  definitions: number
  business: number
  sample: number
  framework: number
  ready: number
  skipped: number
  unrun: number
  failed: number
  needsMeta: number
  attention: number
}

export interface TreeFileNode {
  path: string
  label: string
  count: number
  git: GitFileState | null
}

export interface TreeDirNode {
  path: string
  label: string
  count: number
  files: TreeFileNode[]
}

/** 索引元信息：页头的"来源"与生成命令都来自这里。 */
export interface CaseIndexMeta {
  generatedAt: string
  env: string
  fileCount: number
  caseCount: number
  pytest: string
  command: string
  hasRun: boolean
}

/** AI 消息中的行内富文本；避免 dangerouslySetInnerHTML。 */
export type AiInline = string | { strong: string } | { code: string }

export type AiParagraph = AiInline[]

export interface AiCaseRef {
  caseId: string
  name: string
  meta: string
}

export type AiActionId = "copy-command" | "open-source"

export interface AiAction {
  id: AiActionId
  label: string
  /** copy-command 要复制的原文。 */
  payload?: string
}

export interface AiMessage {
  id: number
  role: "me" | "ai"
  text?: string
  paragraphs?: AiParagraph[]
  refs?: AiCaseRef[]
  actions?: AiAction[]
  source?: string
  typing?: boolean
}
