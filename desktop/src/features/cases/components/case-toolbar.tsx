/**
 * 用例工具栏：搜索、标记、跳过原因、数据绑定、排序。
 *
 * 资产 tab（全部 / 业务标签 / 示例 / 框架自测）已移除：它们的计数与用例总数在
 * 左侧导航和表格里都能看到，留在标题行只会挤掉搜索与筛选。
 *
 * 工具栏不再自己占一行：它被塞进页头，与「用例管理」标题同排。
 * 已生效的筛选项单独由 `CaseFacetBar` 画在标题行下面，只有存在筛选时才占高度。
 */

import * as React from "react"
import { cn } from "cn"
import {
  ArrowUpDownIcon,
  ChevronDownIcon,
  FilterIcon,
  SearchIcon,
  TagIcon,
  XIcon,
} from "lucide-react"

import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"

import { BOUND_LABEL, QUICK_META, SORT_LABEL, SORT_ORDER } from "../data/case-labels"
import {
  GIT_FILTER_LABEL,
  GIT_FILTER_ORDER,
} from "../../git/lib/git-assets"
import type { GitFilter, GitFilterCounts } from "../../git/types"
import {
  hasFacetFilters,
  type OptionCount,
} from "../lib/case-filters"
import type {
  BoundFilter,
  CaseCounts,
  CaseFilters,
  CaseQuick,
  SkipKind,
  SortKey,
} from "../types"

const toolbarButton =
  "inline-flex h-[30px] shrink-0 items-center gap-1.5 rounded-md border border-border bg-background px-2 text-xs whitespace-nowrap text-foreground/80 shadow-xs transition-colors hover:border-muted-foreground/40 hover:bg-muted/60"

const BOUND_OPTIONS: BoundFilter[] = ["any", "bound", "unbound"]

function CountBadge({ value }: { value: number }) {
  return (
    <span className="inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-foreground px-1 text-xs font-semibold tabular-nums text-background">
      {value}
    </span>
  )
}

export type CaseToolbarProps = {
  filters: CaseFilters
  counts: CaseCounts
  gitCounts: GitFilterCounts
  markers: OptionCount[]
  skipKinds: OptionCount[]
  searchRef: React.RefObject<HTMLInputElement | null>
  onQuickChange: (quick: CaseQuick) => void
  onSearchChange: (q: string) => void
  onToggleMarker: (marker: string) => void
  onToggleSkipKind: (kind: SkipKind) => void
  onToggleGit: (filter: GitFilter) => void
  onBoundChange: (bound: BoundFilter) => void
  onClearFacets: () => void
  onSortChange: (sort: SortKey) => void
  /** 工具栏最右的额外入口（刷新按钮），与数据页保持同一位置。 */
  trailing?: React.ReactNode
}

export function CaseToolbar({
  filters,
  counts,
  gitCounts,
  markers,
  skipKinds,
  searchRef,
  onQuickChange,
  onSearchChange,
  onToggleMarker,
  onToggleSkipKind,
  onToggleGit,
  onBoundChange,
  onClearFacets,
  onSortChange,
  trailing,
}: CaseToolbarProps) {
  const [filterOpen, setFilterOpen] = React.useState(false)

  const facetCount =
    filters.markers.length +
    filters.skipKinds.length +
    filters.git.length +
    (filters.bound === "any" ? 0 : 1) +
    (filters.quick === "none" ? 0 : 1)

  return (
    <div className="flex min-w-0 flex-1 flex-wrap items-center justify-end gap-1.5">
      <label className="case-search relative block">
        <SearchIcon
          className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground/70"
          aria-hidden="true"
        />
        <input
          ref={searchRef}
          type="search"
          value={filters.q}
          onChange={(event) => onSearchChange(event.target.value)}
          placeholder="搜索用例 / 文件 / nodeid"
          autoComplete="off"
          aria-label="搜索用例"
          className="h-[30px] w-full rounded-md border border-border bg-muted/40 pr-2 pl-8 text-xs text-foreground outline-none transition-colors placeholder:text-muted-foreground/60 hover:border-muted-foreground/40 hover:bg-background focus:border-muted-foreground/50 focus:bg-background focus:ring-3 focus:ring-ring/15"
        />
      </label>

      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button type="button" className={toolbarButton}>
            <TagIcon className="size-3.5 text-muted-foreground" aria-hidden="true" />
            标记
            {filters.markers.length ? (
              <CountBadge value={filters.markers.length} />
            ) : null}
            <ChevronDownIcon
              className="size-3 text-muted-foreground/60"
              aria-hidden="true"
            />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-60">
          <DropdownMenuLabel>pytest marker · 可多选</DropdownMenuLabel>
          {markers.length === 0 ? (
            <div className="px-2 py-1.5 text-xs text-muted-foreground/70">
              索引里没有任何 marker
            </div>
          ) : (
            markers.map((marker) => (
              <DropdownMenuCheckboxItem
                key={marker.value}
                checked={filters.markers.includes(marker.value)}
                onSelect={(event) => {
                  event.preventDefault()
                  onToggleMarker(marker.value)
                }}
                className="h-8 text-xs"
              >
                <span className="font-mono text-xs">{marker.value}</span>
                <span className="ml-1 text-xs text-muted-foreground">
                  {marker.label}
                </span>
                <span className="ml-auto text-xs tabular-nums text-muted-foreground/60">
                  {marker.count}
                </span>
              </DropdownMenuCheckboxItem>
            ))
          )}
        </DropdownMenuContent>
      </DropdownMenu>

      <Popover open={filterOpen} onOpenChange={setFilterOpen}>
        <PopoverTrigger asChild>
          <button type="button" className={toolbarButton} aria-haspopup="dialog">
            <FilterIcon className="size-3.5 text-muted-foreground" aria-hidden="true" />
            筛选
            {facetCount ? <CountBadge value={facetCount} /> : null}
          </button>
        </PopoverTrigger>
        <PopoverContent align="end" className="w-[268px] overflow-hidden p-0">
          <div className="px-3 pt-2 pb-3">
            <div className="pt-2 pb-1.5 text-xs font-medium text-muted-foreground">
              快速视图
              <span className="ml-1 font-normal text-muted-foreground/50">
                与资产 tab 正交
              </span>
            </div>
            <div className="grid grid-cols-2 gap-1.5">
              {QUICK_META.map((option) => (
                <button
                  key={option.key}
                  type="button"
                  aria-pressed={filters.quick === option.key}
                  title={option.hint}
                  onClick={() => onQuickChange(option.key)}
                  className={cn(
                    "inline-flex h-6 items-center justify-between gap-1 rounded border px-1.5 text-xs transition-colors",
                    filters.quick === option.key
                      ? "border-foreground bg-foreground text-background"
                      : "border-border bg-background text-muted-foreground hover:border-muted-foreground/50 hover:text-foreground"
                  )}
                >
                  <span className="truncate">{option.label}</span>
                  <span className="tabular-nums opacity-70">
                    {counts[option.key]}
                  </span>
                </button>
              ))}
            </div>

            <div className="pt-4 pb-1.5 text-xs font-medium text-muted-foreground">
              跳过原因
            </div>
            {skipKinds.length === 0 ? (
              <div className="pb-1 text-xs text-muted-foreground/70">
                当前索引没有跳过用例
              </div>
            ) : (
              <div className="grid grid-cols-2 gap-1.5">
                {skipKinds.map((option) => (
                  <button
                    key={option.value}
                    type="button"
                    onClick={() => onToggleSkipKind(option.value as SkipKind)}
                    className={cn(
                      "inline-flex h-6 items-center justify-between gap-1 rounded border px-1.5 text-xs transition-colors",
                      filters.skipKinds.includes(option.value as SkipKind)
                        ? "border-foreground bg-foreground text-background"
                        : "border-border bg-background text-muted-foreground hover:border-muted-foreground/50 hover:text-foreground"
                    )}
                  >
                    <span className="truncate">{option.label}</span>
                    <span className="tabular-nums opacity-70">{option.count}</span>
                  </button>
                ))}
              </div>
            )}

            <div className="pt-4 pb-1.5 text-xs font-medium text-muted-foreground">
              Git 状态
              <span className="ml-1 font-normal text-muted-foreground/50">
                按文件 · 可多选
              </span>
            </div>
            <div className="grid grid-cols-2 gap-1.5">
              {GIT_FILTER_ORDER.map((filter) => (
                <button
                  key={filter}
                  type="button"
                  aria-pressed={filters.git.includes(filter)}
                  onClick={() => onToggleGit(filter)}
                  className={cn(
                    "inline-flex h-6 items-center justify-between gap-1 rounded border px-1.5 text-xs transition-colors",
                    filters.git.includes(filter)
                      ? "border-foreground bg-foreground text-background"
                      : "border-border bg-background text-muted-foreground hover:border-muted-foreground/50 hover:text-foreground"
                  )}
                >
                  <span className="truncate">{GIT_FILTER_LABEL[filter]}</span>
                  <span className="tabular-nums opacity-70">
                    {gitCounts[filter]}
                  </span>
                </button>
              ))}
            </div>
            {gitCounts.unindexed > 0 ? (
              <p className="mt-1.5 mb-0 text-[11px] leading-relaxed text-warning">
                {gitCounts.unindexed} 条未收录于 Git 快照；重新生成后生效。
              </p>
            ) : null}

            <div className="pt-4 pb-1.5 text-xs font-medium text-muted-foreground">
              数据绑定
            </div>
            <div className="flex gap-0.5 rounded-md bg-muted p-0.5">
              {BOUND_OPTIONS.map((option) => (
                <button
                  key={option}
                  type="button"
                  onClick={() => onBoundChange(option)}
                  className={cn(
                    "h-[25px] flex-1 rounded text-xs transition-colors",
                    filters.bound === option
                      ? "bg-background font-medium text-foreground shadow-xs"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                >
                  {BOUND_LABEL[option]}
                </button>
              ))}
            </div>
          </div>
          <div className="flex items-center justify-between gap-2 border-t border-border bg-muted/20 px-3 py-2">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="h-[26px] px-2 text-xs text-muted-foreground"
              onClick={onClearFacets}
            >
              清空
            </Button>
            <Button
              type="button"
              size="sm"
              className="h-[26px] px-3 text-xs"
              onClick={() => setFilterOpen(false)}
            >
              完成
            </Button>
          </div>
        </PopoverContent>
      </Popover>

      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button type="button" className={toolbarButton}>
            <ArrowUpDownIcon
              className="size-3.5 text-muted-foreground"
              aria-hidden="true"
            />
            <span className="case-sort-label max-w-[62px] truncate">
              {SORT_LABEL[filters.sort]}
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
            onValueChange={(value) => onSortChange(value as SortKey)}
          >
            {SORT_ORDER.map((sort) => (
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

      {trailing}
    </div>
  )
}

export type CaseFacetBarProps = {
  filters: CaseFilters
  /** 跳过原因 chip 需要中文名，从索引派生的选项里查。 */
  skipKinds: OptionCount[]
  onQuickChange: (quick: CaseQuick) => void
  onToggleMarker: (marker: string) => void
  onToggleSkipKind: (kind: SkipKind) => void
  onToggleGit: (filter: GitFilter) => void
  onBoundChange: (bound: BoundFilter) => void
  onClearAll: () => void
}

/** 已生效的筛选项：标题行下面的一条 chips，没有筛选时不渲染。 */
export function CaseFacetBar({
  filters,
  skipKinds,
  onQuickChange,
  onToggleMarker,
  onToggleSkipKind,
  onToggleGit,
  onBoundChange,
  onClearAll,
}: CaseFacetBarProps) {
  if (!hasFacetFilters(filters)) return null
  const activeQuick = QUICK_META.find((option) => option.key === filters.quick)

  return (
    <div className="flex min-h-9 flex-none flex-wrap items-center gap-1.5 border-b border-border bg-muted/20 px-3.5 py-1.5 text-xs text-muted-foreground">
      <span>筛选</span>
      {activeQuick ? (
        <span className="inline-flex h-6 items-center gap-1 rounded border border-border bg-background pr-1 pl-2 text-xs whitespace-nowrap">
          视图 <b className="font-medium text-foreground/80">{activeQuick.label}</b>
          <button
            type="button"
            aria-label={`移除快速视图 ${activeQuick.label}`}
            onClick={() => onQuickChange(activeQuick.key)}
            className="grid size-4 place-items-center rounded text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <XIcon className="size-2.5" />
          </button>
        </span>
      ) : null}
      {filters.markers.map((marker) => (
        <span
          key={marker}
          className="inline-flex h-6 items-center gap-1 rounded border border-border bg-background pr-1 pl-2 text-xs whitespace-nowrap"
        >
          标记 <b className="font-mono text-xs font-medium text-foreground/80">{marker}</b>
          <button
            type="button"
            aria-label={`移除标记 ${marker} 筛选`}
            onClick={() => onToggleMarker(marker)}
            className="grid size-4 place-items-center rounded text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <XIcon className="size-2.5" />
          </button>
        </span>
      ))}
      {filters.skipKinds.map((kind) => {
        const option = skipKinds.find((entry) => entry.value === kind)
        return (
          <span
            key={kind}
            className="inline-flex h-6 items-center gap-1 rounded border border-border bg-background pr-1 pl-2 text-xs whitespace-nowrap"
          >
            跳过 <b className="font-medium text-foreground/80">{option?.label ?? kind}</b>
            <button
              type="button"
              aria-label={`移除跳过原因 ${option?.label ?? kind} 筛选`}
              onClick={() => onToggleSkipKind(kind)}
              className="grid size-4 place-items-center rounded text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              <XIcon className="size-2.5" />
            </button>
          </span>
        )
      })}
      {filters.git.map((filter) => (
        <span
          key={filter}
          className="inline-flex h-6 items-center gap-1 rounded border border-border bg-background pr-1 pl-2 text-xs whitespace-nowrap"
        >
          Git <b className="font-medium text-foreground/80">{GIT_FILTER_LABEL[filter]}</b>
          <button
            type="button"
            aria-label={`移除 Git ${GIT_FILTER_LABEL[filter]} 筛选`}
            onClick={() => onToggleGit(filter)}
            className="grid size-4 place-items-center rounded text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <XIcon className="size-2.5" />
          </button>
        </span>
      ))}
      {filters.bound !== "any" ? (
        <span className="inline-flex h-6 items-center gap-1 rounded border border-border bg-background pr-1 pl-2 text-xs whitespace-nowrap">
          数据 <b className="font-medium text-foreground/80">{BOUND_LABEL[filters.bound]}</b>
          <button
            type="button"
            aria-label="移除数据绑定筛选"
            onClick={() => onBoundChange("any")}
            className="grid size-4 place-items-center rounded text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <XIcon className="size-2.5" />
          </button>
        </span>
      ) : null}
      <button
        type="button"
        onClick={onClearAll}
        className="text-button ml-auto text-xs text-muted-foreground hover:text-foreground"
      >
        清除全部
      </button>
    </div>
  )
}
