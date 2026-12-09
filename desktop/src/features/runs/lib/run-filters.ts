/** 运行中心与用例列表的筛选、排序与分页（纯函数）。 */

import type { Run, RunCase, RunCaseStatus } from "../types"

export type RunTab = "all" | "passed" | "failed" | "running"
export type RunSort = "recent" | "duration" | "failures"

export type RunFilters = {
  tab: RunTab
  q: string
  sort: RunSort
}

export const INITIAL_RUN_FILTERS: RunFilters = {
  tab: "all",
  q: "",
  sort: "recent",
}

export const RUN_TABS: RunTab[] = ["all", "passed", "failed", "running"]

export const RUN_SORT_LABEL: Record<RunSort, string> = {
  recent: "最近优先",
  duration: "耗时最长",
  failures: "失败最多",
}

export function matchesRunTab(run: Run, tab: RunTab): boolean {
  if (tab === "all") return true
  if (tab === "passed") return run.status === "passed" && run.totals.failed === 0
  if (tab === "failed") return run.status === "failed" || run.totals.failed > 0
  return run.status === "running"
}

export function runTabCounts(runs: Run[]): Record<RunTab, number> {
  const counts: Record<RunTab, number> = { all: runs.length, passed: 0, failed: 0, running: 0 }
  for (const run of runs) {
    if (run.status === "running") counts.running += 1
    if (run.status === "failed" || run.totals.failed > 0) counts.failed += 1
    if (run.status === "passed" && run.totals.failed === 0) counts.passed += 1
  }
  return counts
}

export function runMatchesQuery(run: Run, query: string): boolean {
  const q = query.trim().toLowerCase()
  if (!q) return true
  return (
    run.label.toLowerCase().includes(q) ||
    run.id.toLowerCase().includes(q) ||
    (run.env ?? "").toLowerCase().includes(q) ||
    (run.git?.commit ?? "").toLowerCase().includes(q)
  )
}

export function filterRuns(runs: Run[], filters: RunFilters): Run[] {
  const visible = runs.filter(
    (run) => matchesRunTab(run, filters.tab) && runMatchesQuery(run, filters.q)
  )
  return sortRuns(visible, filters.sort)
}

export function sortRuns(runs: Run[], sort: RunSort): Run[] {
  const ordered = [...runs]
  if (sort === "duration") {
    ordered.sort((left, right) => right.durationMs - left.durationMs)
    return ordered
  }
  if (sort === "failures") {
    ordered.sort((left, right) => right.totals.failed - left.totals.failed)
    return ordered
  }
  ordered.sort((left, right) => right.startedAt.localeCompare(left.startedAt))
  return ordered
}

export type CaseTab = "all" | "passed" | "failed" | "skipped"
export type CaseSort = "default" | "slowest" | "name"

export type CaseFilters = {
  q: string
  tab: CaseTab
  suite: string | null
  sort: CaseSort
}

export const INITIAL_CASE_FILTERS: CaseFilters = {
  q: "",
  tab: "all",
  suite: null,
  sort: "default",
}

export const CASE_TABS: CaseTab[] = ["all", "passed", "failed", "skipped"]

export const CASE_TAB_LABEL: Record<CaseTab, string> = {
  all: "全部",
  passed: "通过",
  failed: "失败",
  skipped: "跳过",
}

export function matchesCaseTab(status: RunCaseStatus, tab: CaseTab): boolean {
  if (tab === "all") return true
  if (tab === "failed") return status === "failed" || status === "broken"
  return status === tab
}

export function caseTabCounts(cases: RunCase[]): Record<CaseTab, number> {
  const counts: Record<CaseTab, number> = { all: cases.length, passed: 0, failed: 0, skipped: 0 }
  for (const item of cases) {
    if (item.status === "passed") counts.passed += 1
    else if (item.status === "failed" || item.status === "broken") counts.failed += 1
    else if (item.status === "skipped") counts.skipped += 1
  }
  return counts
}

export function filterCases(cases: RunCase[], filters: CaseFilters): RunCase[] {
  const q = filters.q.trim().toLowerCase()
  const visible = cases.filter((item) => {
    if (!matchesCaseTab(item.status, filters.tab)) return false
    if (filters.suite && item.suite !== filters.suite) return false
    if (!q) return true
    return (
      item.name.toLowerCase().includes(q) ||
      item.id.toLowerCase().includes(q) ||
      item.file.toLowerCase().includes(q) ||
      item.suite.toLowerCase().includes(q) ||
      (item.feature ?? "").toLowerCase().includes(q) ||
      (item.story ?? "").toLowerCase().includes(q) ||
      item.tags.some((tag) => tag.toLowerCase().includes(q))
    )
  })

  if (filters.sort === "slowest") {
    visible.sort((left, right) => right.durationMs - left.durationMs)
  } else if (filters.sort === "name") {
    visible.sort((left, right) => left.name.localeCompare(right.name, "zh-CN"))
  }
  return visible
}

export const CASE_PAGE_SIZE = 40

export function pageSlice<T>(items: T[], page: number, size = CASE_PAGE_SIZE): T[] {
  const start = Math.max(0, page) * size
  return items.slice(start, start + size)
}

export function pageCount(total: number, size = CASE_PAGE_SIZE): number {
  return Math.max(1, Math.ceil(total / size))
}

export function rangeText(page: number, total: number, size = CASE_PAGE_SIZE): string {
  if (total === 0) return "0 / 0"
  const start = Math.min(page * size + 1, total)
  const end = Math.min((page + 1) * size, total)
  return `${start}–${end} / ${total}`
}
