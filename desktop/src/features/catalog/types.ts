/**
 * 测试数据页的领域类型。
 *
 * 一行 = 一个 YAML group（pytest 参数化的最小单位），不是数据库数据集。
 * 环境保留为「数据来源环境」：同一份 YAML 可能只在测试库、预发或生产库取数，
 * 因此 group 上记录 sources，页面按环境过滤/标注，而不是伪造每个环境的版本与基线。
 *
 * Git 状态按文件粒度从 `features/git` 的运行时注册表挂到 group 上；同一文件里的多个 group
 * 共享同一状态。不在前端手工记录"是否提交/是否合入"。
 */

import type { GitFileState, GitFilter } from "../git/types"

/** 数据来源环境：与 engine/environments/*.yaml 对齐，不含共享的基础配置 base。 */
export type DataSourceKey = "beta" | "alpha" | "prod"
/** 环境筛选：`all` 是只读聚合视图，按每个 group 自己的来源展示。 */
export type DataSourceFilter = DataSourceKey | "all"
export type GroupForm = "list" | "mapping"
export type BindingState = "bound" | "orphan"
export type IssueLevel = "error" | "warn"
export type IssueCode =
  | "yaml-syntax"
  | "duplicate-key"
  | "empty-group"
  | "field-mismatch"
  | "param-mismatch"
  | "plaintext-secret"
  | "missing-identity"
  | "unknown-group"

/** 测试函数对某个 group 的引用（`@pytest.mark.yaml_data`）。 */
export interface RawBinding {
  testFile: string
  className: string
  testName: string
  markerLine: number
  params: string[]
  fixtures: string[]
}

/** 一个 YAML group 的原始事实；`issues` 由 TS 侧 `analyzeGroup()` 增量计算。 */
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

/** 一条可定位的校验结果；error 会阻断收集/运行，warn 只提示数据质量问题。 */
export interface DataIssue {
  code: IssueCode
  level: IssueLevel
  message: string
  /** 出错的行（从 0 开始）；字段级问题时为空。 */
  row?: number
}

/** 测试函数对某个 group 的引用（`@pytest.mark.yaml_data`）。 */
export interface TestBinding {
  testFile: string
  className: string
  testName: string
  markerLine: number
  /** 测试函数里由 YAML 提供的参数名（不含 fixture）。 */
  params: string[]
  /** 测试函数里由 fixture 提供的参数名。 */
  fixtures: string[]
  /** YAML 字段里测试函数没有声明的（会导致该字段被静默忽略）。 */
  unusedFields: string[]
}

/** 参数行：一条 pytest 参数化实例。 */
export interface ParamRow {
  id: string
  index: number
  /** 人类可读标签：desc / id / group_序号。 */
  label: string
  values: Record<string, unknown>
}

export interface DataGroup {
  /** `api_user_cases.yaml#create_user`，全局唯一。 */
  id: string
  file: string
  /** 相对仓库根目录的完整路径。 */
  path: string
  group: string
  /** 文件内序号，从 1 开始。 */
  position: number
  form: GroupForm
  desc: string
  rows: ParamRow[]
  fields: string[]
  bindings: TestBinding[]
  issues: DataIssue[]
  /** `false` 表示静态校验还在后台排队；此时 issues 为空不代表“通过”。 */
  issuesReady: boolean
  sources: DataSourceKey[]
  /** 所在 YAML 文件的 Git 状态；null 表示未收录或本地草稿。 */
  git: GitFileState | null
  /** 新建的本地草稿：未落盘，不参与 Git 历史。 */
  draft?: boolean
}

/** 左侧树里的一个 YAML 文件节点。 */
export interface DataFileNode {
  file: string
  path: string
  groups: DataGroup[]
  rows: number
}

/** 左侧树节点：目录可以嵌套；文件是最后层级，groups 只用于计数与过滤。 */
export type DataTreeEntry =
  | {
      kind: "file"
      key: string
      file: string
      name: string
      path: string
      groups: DataGroup[]
      rows: number
      git: GitFileState | null
    }
  | {
      kind: "dir"
      key: string
      name: string
      path: string
      children: DataTreeEntry[]
      files: number
      groups: number
      rows: number
    }

export type DataTab = "all" | BindingState | "issue"
export type DataSort = "file" | "name" | "rows" | "issues" | "updated"
/** 源码常驻在左侧 YAML 面板，参数值也在源码里；详情页签只留引用与 Git。
 * （原「概览」「参数行」两个页签已删除，概览里的说明/字段契约/来源/校验一并移除。） */
export type DetailTab = "bindings" | "history"

export interface DataFilters {
  tab: DataTab
  q: string
  /** 文件节点过滤（树）。 */
  file: string | null
  /** 字段筛选：只要 group 的字段集合包含这些字段。 */
  fields: string[]
  /** 只看含明文凭据的 group。 */
  secretsOnly: boolean
  /** Git 状态筛选（多选，OR）。 */
  git: GitFilter[]
  sort: DataSort
}

export interface DataCounts {
  all: number
  bound: number
  orphan: number
  issue: number
}

export interface DraftGroupInput {
  file: string
  group: string
  desc: string
  fields: string[]
  rows: number
  sources: DataSourceKey[]
}

export type AiInline = string | { strong: string } | { code: string }
export type AiParagraph = AiInline[]

export interface DataAiRef {
  name: string
  meta: string
}

export type DataAiActionId = "copy-fix" | "open-bindings" | "copy-yaml"

export interface DataAiAction {
  id: DataAiActionId
  label: string
}

export interface DataAiMessage {
  id: number
  role: "me" | "ai"
  text?: string
  paragraphs?: AiParagraph[]
  /** 引用卡片之后的段落。 */
  tail?: AiParagraph[]
  refs?: DataAiRef[]
  actions?: DataAiAction[]
  source?: string
  typing?: boolean
}
