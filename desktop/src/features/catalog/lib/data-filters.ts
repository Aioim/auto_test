import type {
  DataCounts,
  DataFileNode,
  DataFilters,
  DataGroup,
  DataSourceFilter,
  DataTreeEntry,
} from "../types"
import { matchesGitFilter } from "../../git/lib/git-assets"
import { issueLevelOf } from "./data-issues"

/** One collator instance: constructing it per comparison dominated the sort. */
const NAME_COLLATOR = new Intl.Collator("en")

/** 环境过滤：`all` 展示全部来源，具体环境只保留在该环境可取数的 group。 */
export function inSource(group: DataGroup, env: DataSourceFilter): boolean {
  return env === "all" || group.sources.includes(env)
}

export function isBound(group: DataGroup): boolean {
  return group.bindings.length > 0
}

export function hasIssue(group: DataGroup): boolean {
  return group.issuesReady && group.issues.length > 0
}

export function countsOf(groups: DataGroup[], env: DataSourceFilter): DataCounts {
  const scoped = groups.filter((group) => inSource(group, env))
  return {
    all: scoped.length,
    bound: scoped.filter(isBound).length,
    orphan: scoped.filter((group) => !isBound(group)).length,
    issue: scoped.filter(hasIssue).length,
  }
}

/** 文件 → group 聚合；按路径排序，给页头计数与新增对话框提供文件列表。 */
export function fileNodes(groups: DataGroup[]): DataFileNode[] {
  const byFile = new Map<string, DataGroup[]>()
  groups.forEach((group) => {
    if (!byFile.has(group.file)) byFile.set(group.file, [])
    byFile.get(group.file)?.push(group)
  })
  return [...byFile.keys()]
    .sort((a, b) => a.localeCompare(b))
    .map((file) => {
      const items = (byFile.get(file) ?? []).sort(
        (a, b) => a.position - b.position
      )
      return {
        file,
        path: items[0]?.path ?? file,
        groups: items,
        rows: items.reduce((sum, group) => sum + group.rowCount, 0),
      }
    })
}

export function groupsOfFile(groups: DataGroup[], file: string): DataGroup[] {
  return groups
    .filter((group) => group.file === file)
    .sort((a, b) => a.position - b.position)
}

type DataFileEntry = { kind: "file"; file: string; groups: DataGroup[] }
type DataDirEntry = { kind: "dir"; name: string; bucket: Bucket }

interface Bucket {
  /** Output order: a dir appears where its first file appears. */
  entries: (DataFileEntry | DataDirEntry)[]
  /**
   * Lookup maps. A flat directory with 10k YAML files made the previous
   * ``entries.find`` per file quadratic (~0.45s at 10k, ~1.8s at 20k).
   */
  dirs: Map<string, Bucket>
  files: Map<string, DataFileEntry>
}

function newBucket(): Bucket {
  return { entries: [], dirs: new Map(), files: new Map() }
}

function insertGroup(
  bucket: Bucket,
  segments: string[],
  file: string,
  group: DataGroup
) {
  if (segments.length === 1) {
    const existing = bucket.files.get(file)
    if (existing) {
      existing.groups.push(group)
      return
    }
    const entry: DataFileEntry = { kind: "file", file, groups: [group] }
    bucket.entries.push(entry)
    bucket.files.set(file, entry)
    return
  }

  const [head, ...rest] = segments
  let dirBucket = bucket.dirs.get(head)
  if (!dirBucket) {
    const created: DataDirEntry = { kind: "dir", name: head, bucket: newBucket() }
    bucket.entries.push(created)
    dirBucket = created.bucket
    bucket.dirs.set(head, dirBucket)
  }
  insertGroup(dirBucket, rest, file, group)
}

function summarize(children: DataTreeEntry[]) {
  return children.reduce(
    (total, child) => {
      const groups =
        child.kind === "file" ? child.groups.length : child.groups
      const rows = child.rows
      const files = child.kind === "file" ? 1 : child.files
      return {
        files: total.files + files,
        groups: total.groups + groups,
        rows: total.rows + rows,
      }
    },
    { files: 0, groups: 0, rows: 0 }
  )
}

function toEntries(bucket: Bucket, prefix: string, dataRoot: string): DataTreeEntry[] {
  return bucket.entries.map((entry) => {
    if (entry.kind === "file") {
      const groups = [...entry.groups].sort(
        (a, b) => a.position - b.position
      )
      return {
        kind: "file" as const,
        key: `file:${entry.file}`,
        file: entry.file,
        name: entry.file.split("/").pop() ?? entry.file,
        path: groups[0]?.path ?? (dataRoot ? `${dataRoot}/${entry.file}` : entry.file),
        groups,
        rows: groups.reduce((sum, group) => sum + group.rowCount, 0),
        git: groups[0]?.git ?? null,
      }
    }

    const dirPath = prefix ? `${prefix}/${entry.name}` : entry.name
    const children = toEntries(entry.bucket, dirPath, dataRoot)
    const totals = summarize(children)
    return {
      kind: "dir" as const,
      key: `dir:${dirPath}`,
      name: entry.name,
      path: dataRoot ? `${dataRoot}/${dirPath}` : dirPath,
      children,
      files: totals.files,
      groups: totals.groups,
      rows: totals.rows,
    }
  })
}

/** 按真实目录结构生成树：目录可嵌套，YAML 文件是最后层级；groups 只用于计数。 */
export function treeEntries(groups: DataGroup[], dataRoot = ""): DataTreeEntry[] {
  const bucket = newBucket()
  const sorted = [...groups].sort(
    (a, b) => a.file.localeCompare(b.file) || a.position - b.position
  )
  sorted.forEach((group) => {
    const segments = group.file.split("/")
    insertGroup(bucket, segments, group.file, group)
  })
  return toEntries(bucket, "", dataRoot)
}

/** 表格可见数据：状态 tab、文件/组、搜索、字段、凭据组合后排序。 */
export function visibleGroups(
  groups: DataGroup[],
  filters: DataFilters,
  env: DataSourceFilter
): DataGroup[] {
  let list = groups.filter((group) => inSource(group, env))

  if (filters.tab === "bound") list = list.filter(isBound)
  else if (filters.tab === "orphan") list = list.filter((group) => !isBound(group))
  else if (filters.tab === "issue") list = list.filter(hasIssue)

  if (filters.file) {
    list = list.filter((group) => group.file === filters.file)
  }

  const q = filters.q.trim().toLowerCase()
  if (q) {
    list = list.filter((group) =>
      [
        group.group,
        group.file,
        group.desc,
        group.fields.join(" "),
        group.bindings.map((binding) => binding.testName).join(" "),
        ...group.labels,
      ]
        .join(" ")
        .toLowerCase()
        .includes(q)
    )
  }

  if (filters.fields.length) {
    list = list.filter((group) =>
      filters.fields.every((field) => group.fields.includes(field))
    )
  }

  if (filters.secretsOnly) {
    list = list.filter((group) =>
      group.issues.some((issue) => issue.code === "plaintext-secret")
    )
  }

  if (filters.git.length) {
    list = list.filter((group) =>
      filters.git.some((filter) => matchesGitFilter(group.git, filter))
    )
  }

  const sorted = [...list]
  if (filters.sort === "name") {
    sorted.sort((a, b) => NAME_COLLATOR.compare(a.group, b.group))
  } else if (filters.sort === "rows") {
    sorted.sort(
      (a, b) =>
        b.rowCount - a.rowCount || NAME_COLLATOR.compare(a.group, b.group)
    )
  } else if (filters.sort === "issues") {
    sorted.sort(
      (a, b) =>
        b.issues.length - a.issues.length || NAME_COLLATOR.compare(a.group, b.group)
    )
  } else if (filters.sort === "updated") {
    const at = (group: DataGroup) => group.git?.head?.at ?? ""
    sorted.sort((a, b) => at(b).localeCompare(at(a)) || NAME_COLLATOR.compare(a.group, b.group))
  } else {
    sorted.sort(
      (a, b) =>
        a.file.localeCompare(b.file) || a.position - b.position
    )
  }
  return sorted
}

export function fieldOptions(
  groups: DataGroup[],
  env: DataSourceFilter
): { field: string; count: number }[] {
  const map = new Map<string, number>()
  groups
    .filter((group) => inSource(group, env))
    .forEach((group) => {
      group.fields.forEach((field) => {
        map.set(field, (map.get(field) ?? 0) + 1)
      })
    })
  return [...map.entries()]
    .map(([field, count]) => ({ field, count }))
    .sort((a, b) => b.count - a.count || a.field.localeCompare(b.field))
}

export function isFiltered(filters: DataFilters): boolean {
  return (
    filters.tab !== "all" ||
    Boolean(filters.file) ||
    Boolean(filters.q.trim()) ||
    filters.fields.length > 0 ||
    filters.secretsOnly ||
    filters.git.length > 0
  )
}

/** 校验等级统计：给页脚与 AI 面板提供「几个 error / 几个 warn」。 */
export function issueTotals(groups: DataGroup[], env: DataSourceFilter) {
  const scoped = groups.filter((group) => inSource(group, env))
  let errors = 0
  let warns = 0
  scoped.forEach((group) => {
    group.issues.forEach((issue) => {
      if (issue.level === "error") errors += 1
      else warns += 1
    })
  })
  return { errors, warns }
}

export function rowsOf(groups: DataGroup[]): number {
  return groups.reduce((sum, group) => sum + group.rowCount, 0)
}

/** 状态徽章文案：校验中 / 通过 / N 个告警 / N 个错误。 */
export function checkLabel(group: DataGroup): string {
  if (!group.issuesReady) return "校验中"
  const level = issueLevelOf(group)
  if (!level) return "通过"
  const count = group.issues.length
  return `${count} 个${level === "error" ? "错误" : "告警"}`
}
