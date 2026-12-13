/**
 * 运行中心的类型。
 *
 * 运行时由 sidecar 的 `workspace.runs` 提供：宿主账本（ledger）是唯一的聚合
 * 来源，`results/index.py` 把它投影成这份结构，页面只消费这一种形状。
 */

/** 一次运行的整体状态。当前产物只能判断 passed / failed；其余留给后续运行账本。 */
export type RunStatus = "passed" | "failed" | "running" | "canceled" | "unknown"

/** 单条用例的结果；broken 与 failed 分开保留，页面仍按「失败」计数。 */
export type RunCaseStatus = "passed" | "failed" | "broken" | "skipped" | "unknown"

/** 附件的展示方式；`image` / `binary` 不内联，由页面按需读取原文件。 */
export type RunAttachmentKind = "text" | "json" | "image" | "binary"

export interface RunAttachment {
  name: string
  type: string
  size: number
  /** Allure 结果目录下的文件名；图片预览靠它定位原文件。 */
  source: string
  kind: RunAttachmentKind
  /** 文本 / JSON 附件内容（已按上限截断）；图片与二进制为 null。 */
  text: string | null
  /** 内容超过单条上限，只保留前半段。 */
  truncated: boolean
  /** 整次运行的文本预算用尽，本条未内联。 */
  omitted: boolean
}

export interface RunParam {
  name: string
  value: string
}

/** Allure 的 step；可以嵌套，页面按层级缩进展示。 */
export interface RunStep {
  name: string
  status: RunCaseStatus
  startedAt: string
  durationMs: number
  message: string | null
  parameters: RunParam[]
  attachments: RunAttachment[]
  steps: RunStep[]
}

/** 前置 / 后置：来自 container.json 的 befores / afters。 */
export interface RunFixture {
  kind: "before" | "after"
  name: string
  status: RunCaseStatus
  startedAt: string
  durationMs: number
  message: string | null
  attachments: RunAttachment[]
  steps: RunStep[]
}

export interface RunLink {
  name: string
  url: string
  type: string | null
}

/** 一条用例在一次运行里的结果。 */
export interface RunCase {
  /** `file::Class::func[params]`，与用例页的 nodeid 同源。 */
  id: string
  name: string
  title: string
  /** Allure 的 fullName，排查时用来对照报告。 */
  fullName: string
  file: string
  suite: string
  /** Allure 的 parentSuite / subSuite 标签，报告里的套件层级。 */
  parentSuite: string | null
  subSuite: string | null
  status: RunCaseStatus
  /** Allure 的 severity 标签（默认 normal）。 */
  severity: string | null
  owner: string | null
  epic: string | null
  description: string | null
  durationMs: number
  startedAt: string
  message: string | null
  messageTruncated: boolean
  trace: string | null
  traceTruncated: boolean
  /** stdout 文本附件；聚合时只保留末尾 STDOUT_LIMIT 个字符。 */
  stdout: string | null
  stdoutTruncated: boolean
  attachments: RunAttachment[]
  /** Allure step 树（含每步参数与附件）。 */
  steps: RunStep[]
  /** setup / teardown 里的 fixture。 */
  fixtures: RunFixture[]
  params: RunParam[]
  links: RunLink[]
  tags: string[]
  feature: string | null
  story: string | null
  layer: string | null
}

export interface RunSuite {
  name: string
  total: number
  passed: number
  failed: number
  skipped: number
  /** 该套件内用例耗时之和（账本没有每条用例的开始时间）。 */
  durationMs: number
  startedAt: string
}

export interface RunTotals {
  total: number
  passed: number
  failed: number
  skipped: number
  unknown: number
}

export interface RunArtifacts {
  text: number
  image: number
  other: number
  bytes: number
}

export interface RunGitRef {
  commit: string | null
  branch: string | null
}

export interface RunSourceRef {
  kind: "allure" | "ledger" | string
  /** 结果来源目录（账本模式下是账本根）；只用于展示。 */
  dir: string
  resultFiles: number
}

/** 一次运行。 */
export interface Run {
  id: string
  /** 1 起的时间顺序（1 = 最早的一次），用于展示「第 N 次」。 */
  index: number
  /** 运行涉及的目录，例如 `tests/unit + tests/api`。 */
  label: string
  /** 执行方式：命令 / Executor / 仅导入。 */
  mode?: "command" | "adapter" | "none" | "import" | null
  status: RunStatus
  startedAt: string
  finishedAt: string
  durationMs: number
  /** Allure 的 environment.properties；多数运行没有，页面显示「未记录」。 */
  env: string | null
  /** 执行命令；导入或 Executor 模式的运行没有记录，为 null。 */
  command: string | null
  /** 运行时的 Git 引用；账本不记录，为 null。 */
  git: RunGitRef | null
  passRate: number
  /** 账本原生计数（total / passed / failed / skipped / broken）。 */
  counts: RunTotals
  suites: RunSuite[]
  cases: RunCase[]
  artifacts: RunArtifacts
  /** 账本 artifacts 的文件清单（最多 50 条，由 sidecar 截断）。 */
  artifactEntries?: { name: string; size: number }[]
  source: RunSourceRef
  /** 只读导入：来源目录与格式（`junit` / `allure` / `ctrf`）。 */
  importedFrom?: string | null
  importFormat?: string | null
}

export interface RunIndexSource {
  kind: "allure" | "ledger" | string
  dir: string
  resultFiles: number
  containerFiles: number
  /** 聚合前的 result.json 条数。 */
  results: number
  /** 聚合出的运行总数（可能大于 runs.length：只保留最近 N 次）。 */
  runs: number
  gapSeconds: number
  maxRuns: number
}

/** 读取时仓库 HEAD：只说明数据读取时的代码状态，不代表运行时的提交。 */
export interface RunRepoState {
  branch: string | null
  commit: string | null
  generatedAt: string | null
}

export interface RunIndex {
  generatedAt: string
  source: RunIndexSource
  repo: RunRepoState
  /** 最近的运行，按开始时间倒序。 */
  runs: Run[]
  /** 聚合规则与缺失字段的说明，页面原样展示。 */
  notes: string[]
}
