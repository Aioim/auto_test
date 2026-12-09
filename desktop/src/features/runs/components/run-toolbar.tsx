/** 运行中心工具栏：状态 tabs、搜索、排序；刷新按钮由页面作为 trailing 传入。 */

import * as React from "react"
import {
  ArrowUpDownIcon,
  ChevronDownIcon,
  SearchIcon,
  XIcon,
} from "lucide-react"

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
  RUN_SORT_LABEL,
  RUN_TABS,
  type RunFilters,
  type RunSort,
  type RunTab,
} from "../lib/run-filters"

const TAB_LABEL: Record<RunTab, string> = {
  all: "全部",
  passed: "通过",
  failed: "失败",
  running: "进行中",
}

const toolbarButton =
  "inline-flex h-[30px] shrink-0 items-center gap-1.5 rounded-md border border-border bg-background px-2 text-xs whitespace-nowrap text-foreground/80 shadow-xs transition-colors hover:border-muted-foreground/40 hover:bg-muted/60"

export type RunToolbarProps = {
  filters: RunFilters
  counts: Record<RunTab, number>
  searchRef: React.RefObject<HTMLInputElement | null>
  onTabChange: (tab: RunTab) => void
  onSearchChange: (q: string) => void
  onSortChange: (sort: RunSort) => void
  onClearFacets: () => void
  trailing?: React.ReactNode
}

export function RunToolbar({
  filters,
  counts,
  searchRef,
  onTabChange,
  onSearchChange,
  onSortChange,
  onClearFacets,
  trailing,
}: RunToolbarProps) {
  const dirty = filters.q.trim() !== "" || filters.tab !== "all" || filters.sort !== "recent"

  return (
    <div className="flex min-w-0 flex-1 flex-wrap items-center justify-end gap-1.5">
      <div
        role="tablist"
        aria-label="运行状态"
        className="run-tabs inline-flex h-[30px] shrink-0 items-center gap-0.5 rounded-md border border-border bg-muted/40 p-0.5"
      >
        {RUN_TABS.map((tab) => {
          const active = filters.tab === tab
          return (
            <button
              key={tab}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => onTabChange(tab)}
              className={cn(
                "inline-flex h-[24px] items-center gap-1 rounded-[5px] px-2 text-xs whitespace-nowrap transition-colors",
                active
                  ? "bg-background font-semibold text-foreground shadow-xs"
                  : "text-muted-foreground hover:text-foreground"
              )}
            >
              {TAB_LABEL[tab]}
              <span
                className={cn(
                  "tabular-nums",
                  active ? "text-foreground/60" : "text-muted-foreground/60"
                )}
              >
                {counts[tab]}
              </span>
            </button>
          )
        })}
      </div>

      <label className="run-search relative block">
        <SearchIcon
          className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground/70"
          aria-hidden="true"
        />
        <input
          ref={searchRef}
          type="search"
          value={filters.q}
          onChange={(event) => onSearchChange(event.target.value)}
          placeholder="搜索运行 / 目录 / 提交"
          autoComplete="off"
          aria-label="搜索运行"
          className="h-[30px] w-full rounded-md border border-border bg-muted/40 pr-7 pl-8 text-xs text-foreground outline-none transition-colors placeholder:text-muted-foreground/60 hover:border-muted-foreground/40 hover:bg-background focus:border-muted-foreground/50 focus:bg-background focus:ring-3 focus:ring-ring/15"
        />
        {filters.q ? (
          <button
            type="button"
            aria-label="清除搜索"
            onClick={() => onSearchChange("")}
            className="absolute top-1/2 right-1.5 grid size-4 -translate-y-1/2 place-items-center rounded text-muted-foreground/60 transition-colors hover:bg-muted hover:text-foreground"
          >
            <XIcon className="size-3" aria-hidden="true" />
          </button>
        ) : null}
      </label>

      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button type="button" className={toolbarButton}>
            <ArrowUpDownIcon
              className="size-3.5 text-muted-foreground"
              aria-hidden="true"
            />
            <span className="max-w-[72px] truncate">
              {RUN_SORT_LABEL[filters.sort]}
            </span>
            <ChevronDownIcon
              className="size-3 text-muted-foreground/60"
              aria-hidden="true"
            />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-44">
          <DropdownMenuLabel>排序方式</DropdownMenuLabel>
          <DropdownMenuRadioGroup
            value={filters.sort}
            onValueChange={(value) => onSortChange(value as RunSort)}
          >
            {(Object.keys(RUN_SORT_LABEL) as RunSort[]).map((sort) => (
              <DropdownMenuRadioItem
                key={sort}
                value={sort}
                className="h-7 text-xs"
              >
                {RUN_SORT_LABEL[sort]}
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
        </DropdownMenuContent>
      </DropdownMenu>

      {dirty ? (
        <button
          type="button"
          onClick={onClearFacets}
          className="text-button inline-flex h-[30px] shrink-0 items-center gap-1 px-1.5 text-xs text-muted-foreground transition-colors hover:text-foreground"
        >
          <XIcon className="size-3" aria-hidden="true" />
          清除
        </button>
      ) : null}

      {trailing}
    </div>
  )
}
