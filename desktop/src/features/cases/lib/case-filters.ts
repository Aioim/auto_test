/** 用例列表的过滤、计数、排序与树聚合。全部是纯函数，页面只管状态。 */

import { MARKER_LABEL, SKIP_KIND_LABEL, SUITE_LABEL } from "../data/case-labels"
import { matchesGitFilter } from "../../git/lib/git-assets"
import { SUITE_ORDER, definitionKey, isFailed, isNoMeta } from "./case-health"
import type {
  CaseCounts,
  CaseFilters,
  CaseItem,
  CaseQuick,
  SkipKind,
  SortKey,
  TreeDirNode,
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

  return sortCases(list, filters.sort)
}

function byOrder(a: CaseItem, b: CaseItem): number {
  return a.order - b.order
}

export function sortCases(list: CaseItem[], sort: SortKey): CaseItem[] {
  const next = [...list]
  if (sort === "title") {
    next.sort(
      (a, b) =>
        a.displayTitle.localeCompare(b.displayTitle, "zh-CN") || byOrder(a, b)
    )
  } else if (sort === "file") {
    next.sort(
      (a, b) => a.file.localeCompare(b.file, "en") || a.line - b.line
    )
  } else if (sort === "duration") {
    next.sort(
      (a, b) =>
        (b.lastRun?.durationMs ?? -1) - (a.lastRun?.durationMs ?? -1) ||
        byOrder(a, b)
    )
  } else if (sort === "commit") {
    const at = (item: CaseItem) => item.git?.head?.at ?? ""
    next.sort((a, b) => at(b).localeCompare(at(a)) || byOrder(a, b))
  } else {
    next.sort(byOrder)
  }
  return next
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

export function treeOf(items: CaseItem[]): TreeDirNode[] {
  const files = new Map<string, Map<string, number>>()
  const gitByFile = new Map<string, CaseItem["git"]>()
  for (const item of items) {
    const dir = item.file.split("/").slice(0, 2).join("/")
    const bucket = files.get(dir) ?? new Map<string, number>()
    bucket.set(item.file, (bucket.get(item.file) ?? 0) + 1)
    files.set(dir, bucket)
    if (!gitByFile.has(item.file)) gitByFile.set(item.file, item.git)
  }

  return SUITE_ORDER.filter((suite) => files.has(`tests/${suite}`)).map(
    (suite) => {
      const entries = [...(files.get(`tests/${suite}`) ?? new Map())].sort(
        ([left], [right]) => left.localeCompare(right, "en")
      )
      const fileNodes = entries.map(([path, count]) => ({
        path,
        label: path.split("/").pop() ?? path,
        count,
        git: gitByFile.get(path) ?? null,
      }))
      return {
        path: `tests/${suite}`,
        label: SUITE_LABEL[suite],
        count: fileNodes.reduce((sum, node) => sum + node.count, 0),
        files: fileNodes,
      }
    }
  )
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
