/** 用例列表的过滤、计数与树聚合。全部是纯函数，页面只管状态。 */

import { MARKER_LABEL, SKIP_KIND_LABEL } from "../data/case-labels.ts"
import { matchesGitFilter } from "../../git/lib/git-assets.ts"
import { definitionKey, isFailed, isNoMeta } from "./case-health.ts"
import type {
  CaseCounts,
  CaseFilters,
  CaseItem,
  CaseQuick,
  CaseTreeEntry,
  SkipKind,
  TreeFileNode,
} from "../types"

export interface OptionCount {
  value: string
  label: string
  count: number
}

function searchText(item: CaseItem): string {
  return [
    item.id,
    item.file,
    item.func,
    item.className,
    item.title,
    item.doc,
    item.param,
    item.feature,
    item.story,
    item.markers.join(" "),
    item.data?.group,
    item.data?.file,
    item.git?.head?.author,
    item.git?.head?.subject,
  ]
    .filter((part): part is string => Boolean(part))
    .join(" ")
    .toLowerCase()
}

function inScope(item: CaseItem, scope: string): boolean {
  return item.file === scope || item.file.startsWith(`${scope}/`)
}

export function matchesTab(item: CaseItem, tab: CaseFilters["tab"]): boolean {
  if (tab === "all") return true
  return item.asset === tab
}

/** 智能视图与资产 tab 正交；`none` 表示不额外筛选。 */
export function matchesQuick(item: CaseItem, quick: CaseQuick): boolean {
  switch (quick) {
    case "ready":
      return item.skipInfo === null
    case "skipped":
      return item.skipInfo !== null
    case "unrun":
      return !item.lastRun
    case "failed":
      return isFailed(item)
    case "needsMeta":
      return isNoMeta(item)
    case "attention":
      return item.skipInfo !== null || isFailed(item) || !item.lastRun
    case "none":
      return true
  }
}

/** 同一维度取并集、不同维度取交集，与工具栏的 chips 语义一致。 */
export function applyCaseFilters(
  items: CaseItem[],
  filters: CaseFilters
): CaseItem[] {
  let list = items.filter(
    (item) =>
      matchesTab(item, filters.tab) && matchesQuick(item, filters.quick)
  )

  const scope = filters.scope
  if (scope) list = list.filter((item) => inScope(item, scope))
  if (filters.markers.length) {
    list = list.filter((item) =>
      filters.markers.some((marker) => item.markers.includes(marker))
    )
  }
  if (filters.skipKinds.length) {
    list = list.filter(
      (item) => item.skipInfo && filters.skipKinds.includes(item.skipInfo.kind)
    )
  }
  if (filters.bound === "bound") list = list.filter((item) => item.data !== null)
  else if (filters.bound === "unbound") {
    list = list.filter((item) => item.data === null)
  }
  if (filters.git.length) {
    list = list.filter((item) =>
      filters.git.some((filter) => matchesGitFilter(item.git, filter))
    )
  }

  const query = filters.q.trim().toLowerCase()
  if (query) list = list.filter((item) => searchText(item).includes(query))

  return [...list].sort((a, b) => a.order - b.order)
}

/** 每个 tab / 智能视图独立计数；计数重叠是有意为之。 */
export function countsOf(items: CaseItem[]): CaseCounts {
  let business = 0
  let sample = 0
  let framework = 0
  let ready = 0
  let skipped = 0
  let unrun = 0
  let failed = 0
  let needsMeta = 0
  let attention = 0
  const definitions = new Set<string>()

  for (const item of items) {
    definitions.add(definitionKey(item))
    if (item.asset === "business") business += 1
    else if (item.asset === "sample") sample += 1
    else framework += 1
    if (item.skipInfo) skipped += 1
    else ready += 1
    if (!item.lastRun) unrun += 1
    if (isFailed(item)) failed += 1
    if (isNoMeta(item)) needsMeta += 1
    if (item.skipInfo || isFailed(item) || !item.lastRun) attention += 1
  }

  return {
    all: items.length,
    definitions: definitions.size,
    business,
    sample,
    framework,
    ready,
    skipped,
    unrun,
    failed,
    needsMeta,
    attention,
  }
}

export function treeOf(items: CaseItem[]): CaseTreeEntry[] {
  const byFile = new Map<string, { count: number; git: CaseItem["git"] }>()
  for (const item of items) {
    const existing = byFile.get(item.file)
    if (existing) existing.count += 1
    else byFile.set(item.file, { count: 1, git: item.git })
  }

  interface Bucket {
    files: TreeFileNode[]
    dirs: Map<string, Bucket>
  }
  const root: Bucket = { files: [], dirs: new Map() }

  for (const [path, info] of [...byFile].sort(([left], [right]) =>
    left.localeCompare(right, "en")
  )) {
    const segments = path.split("/")
    const label = segments.pop() ?? path
    let bucket = root
    for (const segment of segments) {
      let child = bucket.dirs.get(segment)
      if (!child) {
        child = { files: [], dirs: new Map() }
        bucket.dirs.set(segment, child)
      }
      bucket = child
    }
    bucket.files.push({
      kind: "file",
      path,
      label,
      count: info.count,
      git: info.git,
    })
  }

  const serialize = (bucket: Bucket, prefix: string): CaseTreeEntry[] => {
    const dirs: CaseTreeEntry[] = [...bucket.dirs]
      .sort(([left], [right]) => left.localeCompare(right, "en"))
      .map(([name, child]) => {
        const path = prefix ? `${prefix}/${name}` : name
        const children = serialize(child, path)
        return {
          kind: "dir",
          path,
          label: name,
          count: children.reduce((sum, entry) => sum + entry.count, 0),
          children,
        }
      })
    const files = [...bucket.files].sort((left, right) =>
      left.label.localeCompare(right.label, "en")
    )
    return [...dirs, ...files]
  }
  return serialize(root, "")
}

/** Label for the current scope, searching nested directory/file nodes. */
export function scopeLabelOf(entries: CaseTreeEntry[], scope: string): string {
  for (const entry of entries) {
    if (entry.path === scope) return entry.label
    if (entry.kind === "dir") {
      const nested = scopeLabelOf(entry.children, scope)
      if (nested !== scope) return nested
    }
  }
  return scope
}

export function markerOptions(items: CaseItem[]): OptionCount[] {
  const counts = new Map<string, number>()
  for (const item of items) {
    for (const marker of item.markers) {
      counts.set(marker, (counts.get(marker) ?? 0) + 1)
    }
  }
  return [...counts]
    .sort(([leftName, leftCount], [rightName, rightCount]) =>
      leftCount === rightCount
        ? leftName.localeCompare(rightName, "en")
        : rightCount - leftCount
    )
    .map(([value, count]) => ({
      value,
      label: MARKER_LABEL[value] ?? value,
      count,
    }))
}

export function skipKindOptions(items: CaseItem[]): OptionCount[] {
  const counts = new Map<SkipKind, number>()
  for (const item of items) {
    if (!item.skipInfo) continue
    counts.set(item.skipInfo.kind, (counts.get(item.skipInfo.kind) ?? 0) + 1)
  }
  return [...counts]
    .sort(([, left], [, right]) => right - left)
    .map(([kind, count]) => ({
      value: kind,
      label: SKIP_KIND_LABEL[kind],
      count,
    }))
}

/** 只统计"结果集筛选"，目录与 tab 属于范围切换，不算 chips。 */
export function hasFacetFilters(filters: CaseFilters): boolean {
  return Boolean(
    filters.q.trim() ||
      filters.quick !== "none" ||
      filters.markers.length ||
      filters.skipKinds.length ||
      filters.bound !== "any" ||
      filters.git.length
  )
}

export function isFiltered(filters: CaseFilters): boolean {
  return hasFacetFilters(filters) || filters.tab !== "all" || filters.scope !== null
}
