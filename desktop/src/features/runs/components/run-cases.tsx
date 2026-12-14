/** 运行详情「用例」：搜索、状态 / 套件筛选、分页；展开行看完整用例详情。 */

import * as React from "react"
import {
  ArrowUpDownIcon,
  ChevronDownIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  ChevronsUpDownIcon,
  SearchIcon,
  XIcon,
} from "lucide-react"

import { OverlayScroll } from "@/components/overlay-scroll"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { cn } from "cn"
import {
  CASE_PAGE_SIZE,
  CASE_TABS,
  CASE_TAB_LABEL,
  caseTabCounts,
  filterCases,
  pageCount,
  pageSlice,
  rangeText,
  type CaseFilters,
  type CaseSort,
  type CaseTab,
} from "../lib/run-filters"
import { CASE_STATUS_LABEL, formatDuration } from "../lib/run-format"
import type { Run, RunCase } from "../types"
import { CaseDetail } from "./run-case-detail"
import { CaseStatusIcon } from "./run-status"

const SORT_LABEL: Record<CaseSort, string> = {
  default: "运行顺序",
  slowest: "最慢优先",
  name: "名称 A–Z",
}

const toolbarButton =
  "inline-flex h-[28px] shrink-0 items-center gap-1 rounded-md border border-border bg-background px-2 text-xs whitespace-nowrap text-foreground/80 shadow-xs transition-colors hover:border-muted-foreground/40 hover:bg-muted/60"

/** 只有带步骤、错误、输出或附件的用例才需要展开；纯通过的用例展开也是空的。 */
function hasDetail(item: RunCase): boolean {
  return (
    item.steps.length > 0 ||
    item.attachments.length > 0 ||
    Boolean(item.message) ||
    Boolean(item.trace) ||
    Boolean(item.stdout)
  )
}

export type RunCasesProps = {
  run: Run
  filters: CaseFilters
  onFiltersChange: (patch: Partial<CaseFilters>) => void
  onCopy: (text: string, message: string) => void
  searchRef: React.RefObject<HTMLInputElement | null>
}

export function RunCases({
  run,
  filters,
  onFiltersChange,
  onCopy,
  searchRef,
}: RunCasesProps) {
  const [page, setPage] = React.useState(0)
  const [expanded, setExpanded] = React.useState<string | null>(null)
  const counts = React.useMemo(() => caseTabCounts(run.cases), [run.cases])
  const visible = React.useMemo(
    () => filterCases(run.cases, filters),
    [run.cases, filters]
  )
  const pages = pageCount(visible.length)
  const currentPage = Math.min(page, pages - 1)
  const rows = pageSlice(visible, currentPage)
  // 展开行被筛掉时不渲染详情；state 保留，清掉筛选后还能回到原来那一条。
  const openId =
    expanded && visible.some((item) => item.id === expanded) ? expanded : null

  const changeFilters = (patch: Partial<CaseFilters>) => {
    setPage(0)
    onFiltersChange(patch)
  }

  const suiteNames = React.useMemo(
    () => [...new Set(run.cases.map((item) => item.suite))].sort(),
    [run.cases]
  )

  const toggleRow = (id: string) => {
    setExpanded((current) => (current === id ? null : id))
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex flex-none flex-wrap items-center gap-1.5 border-b border-border px-3 py-2">
        <label className="run-case-search relative block">
          <SearchIcon
            className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground/70"
            aria-hidden="true"
          />
          <input
            ref={searchRef}
            type="search"
            value={filters.q}
            onChange={(event) => changeFilters({ q: event.target.value })}
            placeholder="搜索用例 / 文件 / 标签"
            autoComplete="off"
            aria-label="搜索本次运行的用例"
            className="h-[28px] w-full rounded-md border border-border bg-muted/40 pr-7 pl-8 text-xs text-foreground outline-none transition-colors placeholder:text-muted-foreground/60 hover:border-muted-foreground/40 hover:bg-background focus:border-muted-foreground/50 focus:bg-background focus:ring-3 focus:ring-ring/15"
          />
          {filters.q ? (
            <button
              type="button"
              aria-label="清除用例搜索"
              onClick={() => changeFilters({ q: "" })}
              className="absolute top-1/2 right-1.5 grid size-4 -translate-y-1/2 place-items-center rounded text-muted-foreground/60 hover:bg-muted hover:text-foreground"
            >
              <XIcon className="size-3" aria-hidden="true" />
            </button>
          ) : null}
        </label>

        <div
          role="tablist"
          aria-label="用例状态"
          className="inline-flex h-[28px] shrink-0 items-center gap-0.5 rounded-md border border-border bg-muted/40 p-0.5"
        >
          {CASE_TABS.map((tab: CaseTab) => {
            const active = filters.tab === tab
            return (
              <button
                key={tab}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => changeFilters({ tab })}
                className={cn(
                  "inline-flex h-[22px] items-center gap-1 rounded-[5px] px-1.5 text-[11px] whitespace-nowrap transition-colors",
                  active
                    ? "bg-background font-semibold text-foreground shadow-xs"
                    : "text-muted-foreground hover:text-foreground"
                )}
              >
                {CASE_TAB_LABEL[tab]}
                <span className="tabular-nums opacity-60">{counts[tab]}</span>
              </button>
            )
          })}
        </div>

        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button type="button" className={toolbarButton}>
              <ChevronsUpDownIcon
                className="size-3.5 text-muted-foreground"
                aria-hidden="true"
              />
              <span className="max-w-[96px] truncate">
                {filters.suite ?? "全部套件"}
              </span>
              <ChevronDownIcon
                className="size-3 text-muted-foreground/60"
                aria-hidden="true"
              />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent
            align="start"
            className="max-h-[320px] w-56 overflow-y-auto"
          >
            <DropdownMenuLabel>按套件筛选</DropdownMenuLabel>
            <DropdownMenuRadioGroup
              value={filters.suite ?? ""}
              onValueChange={(value) =>
                changeFilters({ suite: value || null })
              }
            >
              <DropdownMenuRadioItem value="" className="h-7 text-xs">
                全部套件
              </DropdownMenuRadioItem>
              {suiteNames.map((suite) => (
                <DropdownMenuRadioItem
                  key={suite}
                  value={suite}
                  className="h-7 text-xs"
                >
                  <span className="run-mono">{suite}</span>
                </DropdownMenuRadioItem>
              ))}
            </DropdownMenuRadioGroup>
          </DropdownMenuContent>
        </DropdownMenu>

        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button type="button" className={toolbarButton}>
              <ArrowUpDownIcon
                className="size-3.5 text-muted-foreground"
                aria-hidden="true"
              />
              <span className="max-w-[72px] truncate">
                {SORT_LABEL[filters.sort]}
              </span>
              <ChevronDownIcon
                className="size-3 text-muted-foreground/60"
                aria-hidden="true"
              />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-40">
            <DropdownMenuLabel>用例排序</DropdownMenuLabel>
            <DropdownMenuRadioGroup
              value={filters.sort}
              onValueChange={(value) =>
                changeFilters({ sort: value as CaseSort })
              }
            >
              {(Object.keys(SORT_LABEL) as CaseSort[]).map((sort) => (
                <DropdownMenuRadioItem
                  key={sort}
                  value={sort}
                  className="h-7 text-xs"
                >
                  {SORT_LABEL[sort]}
                </DropdownMenuRadioItem>
              ))}
            </DropdownMenuRadioGroup>
          </DropdownMenuContent>
        </DropdownMenu>

        {filters.suite || filters.q || filters.tab !== "all" || filters.sort !== "default" ? (
          <button
            type="button"
            onClick={() =>
              changeFilters({ q: "", tab: "all", suite: null, sort: "default" })
            }
            className="text-button inline-flex h-[28px] items-center gap-1 px-1 text-[11px] text-muted-foreground transition-colors hover:text-foreground"
          >
            <XIcon className="size-3" aria-hidden="true" />
            清除
          </button>
        ) : null}

        <span className="ml-auto shrink-0 text-[11px] tabular-nums text-muted-foreground/60">
          {visible.length === counts.all
            ? `${counts.all} 条`
            : `${visible.length} / ${counts.all} 条`}
        </span>
      </div>

      <OverlayScroll
        className="min-h-0 flex-1"
        scrollClassName="run-case-scroll"
      >
        <table className="run-case-table">
          <colgroup>
            <col className="run-col-status" />
            <col />
            <col className="run-col-suite" />
            <col className="run-col-duration" />
            <col className="run-col-expand" />
          </colgroup>
          <thead>
            <tr>
              <th>
                <span className="sr-only">状态</span>
              </th>
              <th>用例</th>
              <th>套件</th>
              <th className="text-right">耗时</th>
              <th>
                <span className="sr-only">展开</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 ? (
              <tr>
                <td colSpan={5} className="h-[240px]!">
                  <div className="flex flex-col items-center justify-center gap-1.5 text-xs whitespace-normal text-muted-foreground/70">
                    <SearchIcon className="size-5 text-muted-foreground/40" />
                    <strong className="text-xs font-medium text-foreground/80">
                      没有匹配的用例
                    </strong>
                    <span>试试清除搜索、状态或套件筛选</span>
                    <button
                      type="button"
                      onClick={() =>
                        changeFilters({
                          q: "",
                          tab: "all",
                          suite: null,
                          sort: "default",
                        })
                      }
                      className="text-button mt-1 text-xs text-foreground/70"
                    >
                      清除筛选
                    </button>
                  </div>
                </td>
              </tr>
            ) : (
              rows.map((item) => {
                const expandable = hasDetail(item)
                const open = expandable && openId === item.id
                return (
                  <React.Fragment key={item.id}>
                    <tr
                      data-case-id={item.id}
                      tabIndex={expandable ? 0 : undefined}
                      aria-expanded={expandable ? open : undefined}
                      onClick={expandable ? () => toggleRow(item.id) : undefined}
                      onKeyDown={
                        expandable
                          ? (event) => {
                              if (event.key === "Enter" || event.key === " ") {
                                event.preventDefault()
                                toggleRow(item.id)
                              }
                            }
                          : undefined
                      }
                      className={cn(
                        "run-case-row",
                        !expandable && "run-case-row--static",
                        open && "run-case-row--open"
                      )}
                    >
                      <td>
                        <span className="sr-only">
                          {CASE_STATUS_LABEL[item.status]}
                        </span>
                        <CaseStatusIcon status={item.status} />
                      </td>
                      <td className="min-w-0">
                        <span className="run-case-name" title={`${item.name}\n${item.id}`}>
                          {item.name}
                        </span>
                      </td>
                      <td>
                        <span className="run-mono run-case-suite" title={item.suite}>
                          {item.suite}
                        </span>
                      </td>
                      <td className="text-right tabular-nums">
                        {formatDuration(item.durationMs)}
                      </td>
                      <td>
                        {expandable ? (
                          <span
                            className="grid size-5 place-items-center rounded text-muted-foreground/50"
                            aria-hidden="true"
                          >
                            <ChevronRightIcon
                              className={cn(
                                "size-3.5 transition-transform",
                                open && "rotate-90"
                              )}
                            />
                          </span>
                        ) : null}
                      </td>
                    </tr>
                    {open ? (
                      <tr className="run-case-detail-row">
                        <td colSpan={5}>
                          <CaseDetail
                            item={item}
                            runId={run.id}
                            onCopy={onCopy}
                          />
                        </td>
                      </tr>
                    ) : null}
                  </React.Fragment>
                )
              })
            )}
          </tbody>
        </table>
      </OverlayScroll>

      <div className="flex h-8 flex-none items-center gap-2 border-t border-border bg-muted/20 px-3 text-[11px] text-muted-foreground/70">
        <span className="tabular-nums">{rangeText(currentPage, visible.length)}</span>
        <span className="text-muted-foreground/40">·</span>
        <span>每页 {CASE_PAGE_SIZE} 条</span>
        <div className="ml-auto flex items-center gap-1">
          <button
            type="button"
            aria-label="上一页"
            disabled={currentPage <= 0}
            onClick={() => setPage(currentPage - 1)}
            className="inline-flex size-6 items-center justify-center rounded border border-border bg-background text-muted-foreground transition-colors hover:bg-muted disabled:pointer-events-none disabled:opacity-40"
          >
            <ChevronLeftIcon className="size-3.5" aria-hidden="true" />
          </button>
          <span className="min-w-[52px] text-center tabular-nums">
            {currentPage + 1} / {pages}
          </span>
          <button
            type="button"
            aria-label="下一页"
            disabled={currentPage >= pages - 1}
            onClick={() => setPage(currentPage + 1)}
            className="inline-flex size-6 items-center justify-center rounded border border-border bg-background text-muted-foreground transition-colors hover:bg-muted disabled:pointer-events-none disabled:opacity-40"
          >
            <ChevronRightIcon className="size-3.5" aria-hidden="true" />
          </button>
        </div>
      </div>
    </div>
  )
}
