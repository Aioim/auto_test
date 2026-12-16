/**
 * 后端 v2 载荷 → 页面形状的展示映射。
 *
 * `workspace.get` 返回瘦投影：case 不带 resultKeys/runTarget；data 不带 rows、
 * 写侧元数据（id/source）和默认值。data 的字段/绑定同样省略空值和默认值，
 * 完整对象仍可通过 `workspace.unit` 读取。
 * 文件级去重后还有两条约定：完整 key = `unit.keyPrefix + case.key`；`title` 缺省
 * 表示与 key 末段同名。这里按同样规则还原，页面因此看不到 dedupe 的存在。
 *
 * `workspace.git` 返回宿主 `git status` 的原始事实（porcelain=v2 的 index/worktree
 * 两列），生命周期标签在这里推导 —— 宿主不再产出 UI 结构。
 */

import type { CaseRow } from "../cases/types"
import type { RawDataGroup } from "../catalog/types"
import type { GitFileState, GitLifecycle, GitRepoMeta } from "../git/types"
import type {
  CaseFileUnit,
  CasesProjection,
  DataFileSlice,
  DataPayload,
  DataProjection,
  GitProjection,
} from "./types"

export interface V2CasePayload {
  /** 局部 key；完整 key = `unit.keyPrefix + key`（契约见 workspace/index.py）。 */
  key: string
  /** 缺省表示与 key 末段同名，读取方按叶子名回填。 */
  title?: string
  /** 定义首行（含装饰器）；旧宿主缺省时按 0 处理。 */
  line?: number
  /** 定义末行（函数体最后一行）；只有比 line 大时才下发。 */
  endLine?: number
  /** 仅非空时出现；对应引擎 traits.tags。 */
  tags?: string[]
  /** 引擎的 `run.start` 目标；缺省时 key 本身就是目标。 */
  runTarget?: string
  feature?: string
  story?: string
  severity?: string
  doc?: string
  skip?: NonNullable<CaseRow["skip"]>
  fixtures?: string[]
}

export interface V2CaseUnit {
  uri: string
  /** 文件级去重：同一 unit 内所有 key 的公共前缀。 */
  keyPrefix?: string
  version?: string
  payload: { cases?: V2CasePayload[] }
}

export interface V2Binding {
  testFile: string
  className?: string
  testName: string
  markerLine?: number
  /** 测试函数声明、且由该 group 提供的字段。 */
  params?: string[]
  /** 测试函数声明的其它参数（fixture）。 */
  fixtures?: string[]
}

export interface V2Group {
  /** 完整 unit 有；瘦投影不下发（页面只按 name 展示/检索）。 */
  id?: string
  name: string
  /** 完整 unit 有；瘦投影不下发，文件的展示路径由 unit.uri + dataRoot 得到。 */
  source?: { uri?: string; format?: string }
  /** type 仅在非 `string` 时出现；secret 仅在为 true 时出现。 */
  columns?: { name?: string; type?: string; secret?: boolean }[]
  /** 缺省为 0。 */
  rowCount?: number
  /** 缺省为空；目前只提供环境标签（`env`）。 */
  labels?: Record<string, string>
  /** 缺省为没有校验结果。 */
  issues?: { code?: string; level?: string; message?: string }[]
  /** 展示用描述与形态；引擎可选提供。 */
  desc?: string
  /** 缺省为 `mapping`；只有 `list` 等非默认形态才下发。 */
  form?: string
  /** `yaml_data` 引用；引擎不提供时整个字段缺失。 */
  bindings?: V2Binding[]
}

export interface V2DataUnit {
  uri: string
  version: string
  payload: { groups?: V2Group[] }
}

export interface V2Projection<T> {
  version: string
  available: boolean
  unchanged?: boolean
  /** 数据根（项目相对）；仅 `workspace.get("data")` 携带。 */
  dataRoot?: string
  units: T[]
}

export function casesFromV2(raw: V2Projection<V2CaseUnit>): CasesProjection {
  const files: Record<string, CaseFileUnit> = {}
  const fileOrder: string[] = []
  let caseCount = 0
  const generatedAt = new Date().toISOString()
  for (const unit of raw.units) {
    const uri = uriPath(unit.uri)
    const prefix = unit.keyPrefix ?? ""
    const rows = (unit.payload.cases ?? []).map((item, index) =>
      caseRow(uri, item, index, prefix)
    )
    const ranges: Record<string, [number, number]> = {}
    rows.forEach((row, index) => {
      const endLine = unit.payload.cases?.[index]?.endLine
      if (endLine === undefined || endLine <= 0 || endLine <= row.line) return
      ranges[`${uri}::${row.className ?? ""}::${row.func}`] = [row.line, endLine]
    })
    files[uri] = {
      uri,
      version: unit.version || raw.version,
      rows,
      ranges,
    }
    fileOrder.push(uri)
    caseCount += rows.length
  }
  return {
    version: raw.version,
    generatedAt,
    meta: {
      fileCount: fileOrder.length,
      caseCount,
    },
    fileOrder,
    files,
    warnings: [],
  }
}

function caseRow(
  uri: string,
  item: V2CasePayload,
  index: number,
  prefix: string
): CaseRow {
  const key = item.key ? `${prefix}${item.key}` : `${uri}#${index}`
  const parts = key.split("::")
  const qualname = parts.length > 1 ? parts.slice(1).join("::") : key
  // pytest nodeids put the class in a separate ``::`` segment; other engines use
  // ``module.Class.func``. Split the leaf last so both shapes resolve.
  const segments = qualname.split("::")
  let leaf = segments[segments.length - 1]
  let classPart = segments.length > 1 ? segments.slice(0, -1).join(".") : ""
  if (!classPart && leaf.includes(".")) {
    const cut = leaf.lastIndexOf(".")
    classPart = leaf.slice(0, cut)
    leaf = leaf.slice(cut + 1)
  }
  if (classPart.includes("/") || classPart.includes("\\")) classPart = ""
  const className = classPart ? (classPart.split(".").pop() ?? null) : null
  // Parametrized instances share one definition: keep the ``[id]`` suffix out of
  // ``func`` so class/func grouping (and data bindings) still match.
  const parameter = /^(.*?)\[(.*)\]$/.exec(leaf)
  const func = parameter ? parameter[1] : leaf
  const param = parameter ? parameter[2] : null
  return {
    id: key,
    file: uri,
    line: item.line ?? 0,
    defLine: [],
    className,
    func,
    param,
    title: item.title || func,
    doc: item.doc ?? null,
    markers: item.tags ?? [],
    feature: item.feature ?? null,
    story: item.story ?? null,
    severity: item.severity ?? null,
    skip: item.skip ?? null,
    runTarget: item.runTarget ?? null,
    data: null,
    fixtures: item.fixtures ?? [],
    decorators: [],
    signature: "",
    lastRun: null,
  }
}

export function dataFromV2(raw: V2Projection<V2DataUnit>): DataPayload {
  const files: Record<string, DataFileSlice> = {}
  const fileOrder: string[] = []
  const groups: RawDataGroup[] = []
  const dataRoot = (raw.dataRoot ?? "").replace(/\/+$/, "")
  let rowCount = 0
  const generatedAt = new Date().toISOString()
  for (const unit of raw.units) {
    const uri = uriPath(unit.uri)
    // `file` is data-root-relative (the pages key groups by it); the unit uri
    // stays the key of the per-file slice.
    const relative = dataRoot && uri.startsWith(`${dataRoot}/`)
      ? uri.slice(dataRoot.length + 1)
      : uri
    const sliced = (unit.payload.groups ?? []).map((group, index) =>
      rawGroup(relative, group, index + 1)
    )
    files[uri] = {
      version: unit.version || raw.version,
      groups: sliced,
    }
    fileOrder.push(uri)
    groups.push(...sliced)
    rowCount += sliced.reduce((total, group) => total + group.rowCount, 0)
  }
  return {
    version: raw.version,
    generatedAt,
    meta: {
      fileCount: fileOrder.length,
      groupCount: groups.length,
      rowCount,
      dataRoot,
    },
    fileOrder,
    files,
    groups,
    warnings: [],
  } as DataProjection
}

function rawGroup(file: string, group: V2Group, position: number): RawDataGroup {
  const labels = Object.entries(group.labels ?? {}).map(
    ([key, value]) => `${key}:${value}`
  )
  const env = group.labels?.env
  return {
    file,
    group: group.name || group.id || `group_${position}`,
    position,
    form: group.form === "list" ? "list" : "mapping",
    desc: group.desc ?? "",
    rowCount: group.rowCount ?? 0,
    labels,
    secretPaths: (group.columns ?? [])
      .filter((column) => column.secret)
      .map((column) => column.name ?? "")
      .filter(Boolean),
    issues: (group.issues ?? []).map((issue) => ({
      code: (issue.code ?? "unknown-group") as RawDataGroup["issues"][number]["code"],
      level: issue.level === "error" ? "error" : "warn",
      message: issue.message ?? "",
    })),
    fields: (group.columns ?? []).map((column) => column.name ?? "").filter(Boolean),
    // `bindings` 缺失 = 引擎不提供引用关系；空数组 = 提供了、确实没有测试引用。
    bindings: (group.bindings ?? []).map((binding) => ({
      testFile: binding.testFile,
      className: binding.className ?? "",
      testName: binding.testName,
      markerLine: binding.markerLine ?? 0,
      params: binding.params ?? [],
      fixtures: binding.fixtures ?? [],
    })),
    bindingsKnown: Array.isArray(group.bindings),
    sources:
      env === "beta" || env === "alpha" || env === "prod" ? [env] : [],
  }
}

/** 宿主的 `git status --porcelain=v2` 事实，一个文件一条。 */
export interface V2GitFile {
  path: string
  /** porcelain v2 的 index 列（`.` 表示未变化）。 */
  index?: string
  /** porcelain v2 的 worktree 列。 */
  worktree?: string
  /** 宿主归一后的标签：untracked / ignored / conflicted / staged / modified。 */
  status?: string
}

export interface V2GitStatus {
  available: boolean
  root?: string | null
  /** 仅不可用时出现。 */
  reason?: string
  branch?: string
  head?: string
  headShort?: string
  upstream?: string | null
  ahead?: number
  behind?: number
  dirty?: boolean
  truncated?: boolean
  files?: V2GitFile[]
  generatedAt?: string
}

const GIT_LIFECYCLES: Record<string, GitLifecycle> = {
  untracked: "untracked",
  ignored: "ignored",
  conflicted: "conflict",
  staged: "staged",
  modified: "modified",
}

/** `workspace.git` → GitProjection：repo 头 + 每文件生命周期。
 *
 * `git status` 的路径是**仓库相对**（repo root 可能高于项目根）。用例与数据
 * 的 key 是项目相对路径，所以这里统一把前缀剥掉；项目根之外的条目（仓库根的
 * `.gitignore` 等）不属于本项目，直接丢弃。
 */
export function gitFromV2(raw: V2GitStatus, projectRoot?: string | null): GitProjection {
  const generatedAt = new Date().toISOString()
  if (!raw.available) {
    return {
      version: "git-unavailable",
      generatedAt,
      repo: emptyRepo(raw.reason || "不是 Git 仓库", generatedAt),
      files: {},
      warnings: [],
    }
  }
  const prefix = projectPrefix(raw.root, projectRoot)
  const entries = (raw.files ?? []).flatMap((entry) => {
    if (!entry || !entry.path) return []
    const path = projectPath(entry.path, prefix)
    return path ? [{ ...entry, path }] : []
  })
  const files: Record<string, GitFileState> = {}
  for (const entry of entries) files[entry.path] = gitFile(entry)
  const branch = raw.branch ?? ""
  const head = raw.head ?? ""
  return {
    version: `git-${entries.length}-${branch}-${head.slice(0, 7)}`,
    generatedAt,
    repo: {
      available: true,
      error: null,
      name: repoName(raw.root),
      url: null,
      branch,
      detached: branch === "HEAD",
      head: head
        ? { sha: head, short: head.slice(0, 7), author: "", at: "", subject: "" }
        : null,
      upstream: raw.upstream ?? null,
      ahead: raw.ahead ?? 0,
      behind: raw.behind ?? 0,
      remoteRef: null,
      remoteBranch: null,
      headMerged: false,
      dirty: Boolean(raw.dirty),
      truncated: Boolean(raw.truncated),
      generatedAt,
      gitVersion: null,
    },
    files,
    truncated: Boolean(raw.truncated),
    warnings: raw.truncated
      ? [
          {
            code: "git-truncated",
            level: "warn",
            message: `变更文件超过宿主上限（${entries.length}），已截断；Git 筛选可能不完整`,
          },
        ]
      : [],
  }
}

/** 项目根相对仓库根的 POSIX 前缀；项目根不可解析或等于仓库根时为空串。 */
function projectPrefix(
  repoRoot: string | null | undefined,
  projectRoot: string | null | undefined
): string {
  if (!repoRoot || !projectRoot) return ""
  const repo = repoRoot.replace(/\\/g, "/").replace(/\/+$/, "")
  const project = projectRoot.replace(/\\/g, "/").replace(/\/+$/, "")
  if (!project.startsWith(`${repo}/`)) return ""
  return project.slice(repo.length + 1)
}

/** 仓库相对路径 → 项目相对路径；不在项目根内返回 null。 */
function projectPath(path: string, prefix: string): string | null {
  const normalized = path.replace(/\\/g, "/").replace(/^\.?\//, "")
  if (!prefix) return normalized
  return normalized.startsWith(`${prefix}/`)
    ? normalized.slice(prefix.length + 1)
    : null
}

function gitFile(entry: V2GitFile): GitFileState {
  const label = entry.status || "modified"
  const code = `${entry.index || "."}${entry.worktree || "."}`
  const known = GIT_LIFECYCLES[label]
  // 删除只体现在行列里（`D`），宿主不会单独给一个 deleted 标签。
  const deleted = code.includes("D") && label !== "untracked" && label !== "ignored"
  return {
    path: entry.path,
    lifecycle: deleted ? "deleted" : (known ?? "modified"),
    tracked: label !== "untracked" && label !== "ignored",
    merged: false,
    dirty: true,
    staged: code[0] !== "." && code[0] !== " ",
    status: code,
    head: null,
    remote: null,
    history: [],
  }
}

function emptyRepo(reason: string, generatedAt: string): GitRepoMeta {
  return {
    available: false,
    error: reason,
    name: "",
    url: null,
    branch: "",
    detached: false,
    head: null,
    upstream: null,
    ahead: 0,
    behind: 0,
    remoteRef: null,
    remoteBranch: null,
    headMerged: false,
    dirty: false,
    generatedAt,
    gitVersion: null,
  }
}

function repoName(root: string | null | undefined): string {
  if (!root) return ""
  const parts = root.split(/[\\/]/).filter(Boolean)
  return parts[parts.length - 1] ?? ""
}

function uriPath(uri: string): string {
  return uri.startsWith("file:") ? uri.slice("file:".length) : uri
}
