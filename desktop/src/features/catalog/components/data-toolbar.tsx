/**
 * 测试数据工具栏：搜索、环境切换、筛选 Popover、排序。
 *
 * 原「全部 / 已绑定 / 未绑定 / 有校验问题」状态 Tab 已并入「筛选」弹层：它本来
 * 就是一种结果集筛选，单列一条 tab 栏会占掉整行高度；合并后工具栏只剩搜索 +
 * 环境 + 筛选 + 排序 + 新增。
 *
 * 字段契约 / 凭据 / Git / 状态统一收进「筛选」，和用例页的 facet 交互一致；
 * 表格只保留结果集，来源切换（环境）属于范围控制，紧跟在搜索框右侧。
 *
 * 工具栏不再自己占一行：它被塞进页头，与「测试数据」标题同排。
 * 已生效的筛选项单独由 `DataFacetBar` 画在标题行下面，只有存在筛选时才占高度。
 */

import * as React from "react"
import { cn } from "cn"
import {
  ArrowUpDownIcon,
  ChevronDownIcon,
  FilterIcon,
  SearchIcon,
  ShieldAlertIcon,
  XIcon,
} from "lucide-react"

import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"

import {
  GIT_FILTER_LABEL,
  GIT_FILTER_ORDER,
} from "../../git/lib/git-assets"
import type { GitFilter, GitFilterCounts } from "../../git/types"
import { SORT_LABEL, TABS, TAB_LABEL } from "../data/data-meta"
import { fieldOptions } from "../lib/data-filters"
import type {
  DataCounts,
  DataFilters,
  DataGroup,
  DataSort,
  DataSourceFilter,
  DataTab,
} from "../types"
import { DataEnvSwitch } from "./data-page-head"

const toolbarButton =
  "inline-flex h-[30px] shrink-0 items-center gap-1.5 rounded-md border border-border bg-background px-2 text-xs whitespace-nowrap text-foreground/80 shadow-xs transition-colors hover:border-muted-foreground/40 hover:bg-muted/60"

function CountBadge({ value }: { value: number }) {
  return (
    <span className="inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-foreground px-1 text-xs font-semibold tabular-nums text-background">
      {value}
    </span>
  )
}

export type DataToolbarProps = {
  groups: DataGroup[]
  filters: DataFilters
  counts: DataCounts
  /** 后台静态校验还有多少 group 未完成；问题数先显示“…”而不是 0。 */
  validationPending?: number
  gitCounts: GitFilterCounts
  searchRef: React.RefObject<HTMLInputElement | null>
  env: DataSourceFilter
  onEnvChange: (env: DataSourceFilter) => void
  onTabChange: (tab: DataTab) => void
  onSearchChange: (q: string) => void
  onToggleField: (field: string) => void
  onToggleSecrets: () => void
  onToggleGit: (filter: GitFilter) => void
  onSortChange: (sort: DataSort) => void
  onClearFacets: () => void
  /** 主操作（新增数据组）：跟在搜索 / 筛选 / 排序后面，换行时整组一起走。 */
  trailing?: React.ReactNode
}

export function DataToolbar({
  groups,
  filters,
  counts,
  validationPending = 0,
  gitCounts,
  searchRef,
  env,
  onEnvChange,
  onTabChange,
  onSearchChange,
  onToggleField,
  onToggleSecrets,
  onToggleGit,
  onSortChange,
  onClearFacets,
  trailing,
}: DataToolbarProps) {
  const [filterOpen, setFilterOpen] = React.useState(false)
  const options = React.useMemo(() => fieldOptions(groups, "all"), [groups])
  const secretCount = groups.filter(
    (group) =>
      group.issuesReady &&
      group.issues.some((issue) => issue.code === "plaintext-secret")
  ).length
  const facetCount =
    (filters.tab !== "all" ? 1 : 0) +
    filters.fields.length +
    (filters.secretsOnly ? 1 : 0) +
    filters.git.length

  return (
    <div className="flex min-w-0 flex-1 flex-wrap items-center justify-end gap-1.5">
      <label className="relative block w-[206px] max-w-[206px] min-w-[96px] flex-[0_1_206px] max-[1320px]:w-[184px] max-[1320px]:max-w-[184px] max-[1320px]:flex-[0_1_184px] max-[1100px]:w-[160px] max-[1100px]:max-w-[160px] max-[1100px]:flex-[0_1_160px]">
        <SearchIcon
          className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground/70"
          aria-hidden="true"
        />
        <input
          ref={searchRef}
          type="search"
          value={filters.q}
          onChange={(event) => onSearchChange(event.target.value)}
          placeholder="搜索 group / 文件 / 测试"
          autoComplete="off"
          aria-label="搜索数据组"
          className="h-[30px] w-full rounded-md border border-border bg-muted/40 pr-2 pl-8 text-xs text-foreground outline-none transition-colors placeholder:text-muted-foreground/60 hover:border-muted-foreground/40 hover:bg-background focus:border-muted-foreground/50 focus:bg-background focus:ring-3 focus:ring-ring/15"
        />
      </label>

      {/* 环境标识：紧跟搜索框右侧，只切来源范围，不占筛选 badge。 */}
      <DataEnvSwitch env={env} onEnvChange={onEnvChange} />

      <Popover open={filterOpen} onOpenChange={setFilterOpen}>
        <PopoverTrigger asChild>
          <button
            type="button"
            className={toolbarButton}
            aria-haspopup="dialog"
          >
            <FilterIcon
              className="size-3.5 text-muted-foreground"
              aria-hidden="true"
            />
            筛选
            {facetCount ? <CountBadge value={facetCount} /> : null}
          </button>
        </PopoverTrigger>
        <PopoverContent align="end" className="w-[292px] overflow-hidden p-0">
          <div className="px-3 pt-2 pb-3">
            <div className="pt-2 pb-1.5 text-xs font-medium text-muted-foreground">
              状态
              <span className="ml-1 font-normal text-muted-foreground/50">
                单选
              </span>
            </div>
            <div className="grid grid-cols-2 gap-1.5">
              {TABS.map((tab) => {
                const active = filters.tab === tab.key
                return (
                  <button
                    key={tab.key}
                    type="button"
                    aria-pressed={active}
                    onClick={() => onTabChange(tab.key)}
                    className={cn(
                      "inline-flex h-7 items-center justify-between gap-1 rounded border px-1.5 text-xs transition-colors",
                      active
                        ? "border-foreground bg-foreground text-background"
                        : "border-border bg-background text-muted-foreground hover:border-muted-foreground/50 hover:text-foreground"
                    )}
                  >
                    <span className="truncate">{tab.label}</span>
                    <span
                      className={cn(
                        "tabular-nums",
                        !active && tab.tone === "bad" && counts.issue > 0
                          ? "text-critical"
                          : "opacity-70"
                      )}
                    >
                      {tab.key === "issue" && validationPending > 0
                        ? "…"
                        : counts[tab.key]}
                    </span>
                  </button>
                )
              })}
            </div>

            <div className="pt-4 pb-1.5 text-xs font-medium text-muted-foreground">
              字段契约
              <span className="ml-1 font-normal text-muted-foreground/50">
                组内包含 · 可多选
              </span>
            </div>
            <div className="max-h-[220px] overflow-auto rounded border border-border">
              {options.map(({ field, count }) => {
                const active = filters.fields.includes(field)
                return (
                  <button
                    key={field}
                    type="button"
                    aria-pressed={active}
                    onClick={() => onToggleField(field)}
                    className={cn(
                      "flex h-7 w-full items-center gap-2 px-2 text-left text-xs transition-colors",
                      active
                        ? "bg-foreground text-background"
                        : "text-muted-foreground hover:bg-muted/60 hover:text-foreground"
                    )}
                  >
                    <span className="min-w-0 flex-1 truncate font-mono">
                      {field}
                    </span>
                    <span className="tabular-nums opacity-70">
                      {count}
                    </span>
                  </button>
                )
              })}
            </div>

            <div className="pt-4 pb-1.5 text-xs font-medium text-muted-foreground">
              凭据
            </div>
            <button
              type="button"
              aria-pressed={filters.secretsOnly}
              onClick={onToggleSecrets}
              className={cn(
                "inline-flex h-7 w-full items-center gap-2 rounded border px-2 text-xs transition-colors",
                filters.secretsOnly
                  ? "border-foreground bg-foreground text-background"
                  : "border-border bg-background text-muted-foreground hover:border-muted-foreground/50 hover:text-foreground"
              )}
            >
              <ShieldAlertIcon className="size-3.5" aria-hidden="true" />
              只看含明文凭据
              <span className="ml-auto tabular-nums opacity-70">
                {secretCount}
              </span>
            </button>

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
                  <span className="truncate">
                    {GIT_FILTER_LABEL[filter]}
                  </span>
                  <span className="tabular-nums opacity-70">
                    {gitCounts[filter]}
                  </span>
                </button>
              ))}
            </div>
            {gitCounts.unindexed > 0 ? (
              <p className="mt-1.5 mb-0 text-[11px] leading-relaxed text-warning">
                {gitCounts.unindexed} 个文件未收录于 Git 状态；刷新后生效。
              </p>
            ) : null}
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
            <span className="max-w-[62px] truncate">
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
            onValueChange={(value) => onSortChange(value as DataSort)}
          >
            {(Object.keys(SORT_LABEL) as DataSort[]).map((sort) => (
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

export type DataFacetBarProps = {
  filters: DataFilters
  onTabChange: (tab: DataTab) => void
  onToggleField: (field: string) => void
  onToggleSecrets: () => void
  onToggleGit: (filter: GitFilter) => void
  onClearAll: () => void
}

/** 已生效的筛选项：标题行下面的一条 chips，没有筛选时不渲染。 */
export function DataFacetBar({
  filters,
  onTabChange,
  onToggleField,
  onToggleSecrets,
  onToggleGit,
  onClearAll,
}: DataFacetBarProps) {
  const facetCount =
    (filters.tab !== "all" ? 1 : 0) +
    filters.fields.length +
    (filters.secretsOnly ? 1 : 0) +
    filters.git.length
  if (!facetCount) return null

  return (
    <div className="flex min-h-9 flex-none flex-wrap items-center gap-1.5 border-b border-border bg-muted/20 px-3.5 py-1.5 text-xs text-muted-foreground">
      <span>筛选</span>
      {filters.tab !== "all" ? (
        <span className="inline-flex h-6 items-center gap-1 rounded border border-border bg-background pr-1 pl-2 text-xs whitespace-nowrap">
          状态{" "}
          <b className="font-medium text-foreground/80">
            {TAB_LABEL[filters.tab]}
          </b>
          <button
            type="button"
            aria-label="清除状态筛选"
            onClick={() => onTabChange("all")}
            className="grid size-4 place-items-center rounded text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <XIcon className="size-2.5" />
          </button>
        </span>
      ) : null}
      {filters.fields.map((field) => (
        <span
          key={field}
          className="inline-flex h-6 items-center gap-1 rounded border border-border bg-background pr-1 pl-2 text-xs whitespace-nowrap"
        >
          字段{" "}
          <b className="font-mono text-xs font-medium text-foreground/80">
            {field}
          </b>
          <button
            type="button"
            aria-label={`移除字段筛选 ${field}`}
            onClick={() => onToggleField(field)}
            className="grid size-4 place-items-center rounded text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <XIcon className="size-2.5" />
          </button>
        </span>
      ))}
      {filters.secretsOnly ? (
        <span className="inline-flex h-6 items-center gap-1 rounded border border-border bg-background pr-1 pl-2 text-xs whitespace-nowrap">
          凭据 <b className="font-medium text-foreground/80">仅含明文凭据</b>
          <button
            type="button"
            aria-label="关闭凭据筛选"
            onClick={onToggleSecrets}
            className="grid size-4 place-items-center rounded text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <XIcon className="size-2.5" />
          </button>
        </span>
      ) : null}
      {filters.git.map((filter) => (
        <span
          key={filter}
          className="inline-flex h-6 items-center gap-1 rounded border border-border bg-background pr-1 pl-2 text-xs whitespace-nowrap"
        >
          Git{" "}
          <b className="font-medium text-foreground/80">
            {GIT_FILTER_LABEL[filter]}
          </b>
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
