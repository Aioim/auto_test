import * as React from "react"
import {
  ArrowDownAZIcon,
  ArrowUpDownIcon,
  BracesIcon,
  ChevronDownIcon,
  ClockIcon,
  FileTextIcon,
  GitBranchIcon,
  ListOrderedIcon,
  SearchIcon,
  ShieldAlertIcon,
  TriangleAlertIcon,
  XIcon,
} from "lucide-react"

import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"

import {
  GIT_FILTER_LABEL,
  GIT_FILTER_ORDER,
} from "../../git/lib/git-assets"
import type { GitFilter, GitFilterCounts } from "../../git/types"
import { SORT_LABEL, TABS } from "../data/data-meta"
import { fieldOptions } from "../lib/data-filters"
import type {
  DataCounts,
  DataFilters,
  DataGroup,
  DataSort,
  DataTab,
} from "../types"

const SORT_ICON = {
  file: FileTextIcon,
  name: ArrowDownAZIcon,
  rows: ListOrderedIcon,
  issues: TriangleAlertIcon,
  updated: ClockIcon,
} as const

export type DataToolbarProps = {
  groups: DataGroup[]
  filters: DataFilters
  counts: DataCounts
  gitCounts: GitFilterCounts
  searchRef: React.RefObject<HTMLInputElement | null>
  onTabChange: (tab: DataTab) => void
  onSearchChange: (q: string) => void
  onToggleField: (field: string) => void
  onToggleSecrets: () => void
  onToggleGit: (filter: GitFilter) => void
  onSortChange: (sort: DataSort) => void
  onClearAll: () => void
}

export function DataToolbar({
  groups,
  filters,
  counts,
  gitCounts,
  searchRef,
  onTabChange,
  onSearchChange,
  onToggleField,
  onToggleSecrets,
  onToggleGit,
  onSortChange,
  onClearAll,
}: DataToolbarProps) {
  const tabListRef = React.useRef<HTMLDivElement>(null)
  const options = React.useMemo(() => fieldOptions(groups, "all"), [groups])
  const secretCount = groups.filter((group) =>
    group.issues.some((issue) => issue.code === "plaintext-secret")
  ).length
  const showFilters =
    filters.fields.length > 0 || filters.secretsOnly || filters.git.length > 0

  const onTabKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return
    const tabs = Array.from(
      tabListRef.current?.querySelectorAll<HTMLButtonElement>('[role="tab"]') ?? []
    )
    const index = tabs.indexOf(document.activeElement as HTMLButtonElement)
    if (index < 0) return
    event.preventDefault()
    let next = index
    if (event.key === "ArrowLeft") next = (index - 1 + tabs.length) % tabs.length
    else if (event.key === "ArrowRight") next = (index + 1) % tabs.length
    else if (event.key === "Home") next = 0
    else next = tabs.length - 1
    tabs[next]?.focus()
    onTabChange(TABS[next].key)
  }

  return (
    <>
      <div className="cat-panel-head">
        <div
          ref={tabListRef}
          className="cat-tabs"
          role="tablist"
          aria-label="数据状态"
          onKeyDown={onTabKeyDown}
        >
          {TABS.map((tab) => {
            const active = filters.tab === tab.key
            return (
              <button
                key={tab.key}
                type="button"
                role="tab"
                aria-selected={active}
                tabIndex={active ? 0 : -1}
                onClick={() => onTabChange(tab.key)}
                className={`cat-tab${active ? " active" : ""}`}
              >
                {tab.label}
                <span
                  className={`cat-tab-count${
                    tab.tone === "bad" && counts.issue > 0 ? " bad" : ""
                  }`}
                >
                  {counts[tab.key]}
                </span>
              </button>
            )
          })}
        </div>

        <div className="cat-toolbar">
          <label className="cat-table-search">
            <SearchIcon aria-hidden="true" />
            <input
              ref={searchRef}
              type="search"
              value={filters.q}
              onChange={(event) => onSearchChange(event.target.value)}
              placeholder="搜索 group / 文件 / 测试"
              autoComplete="off"
              aria-label="搜索数据组"
            />
          </label>

          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                className="cat-btn cat-btn-outline cat-btn-sm"
                aria-haspopup="menu"
              >
                <BracesIcon aria-hidden="true" />
                字段
                {filters.fields.length ? (
                  <span className="cat-filter-badge">
                    {filters.fields.length}
                  </span>
                ) : null}
                <ChevronDownIcon className="cat-chevron" aria-hidden="true" />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent
              align="end"
              sideOffset={6}
              className="cat-menu cat-field-menu"
            >
              <DropdownMenuLabel className="cat-menu-label">
                字段契约 · 可多选
              </DropdownMenuLabel>
              {options.map(({ field, count }) => {
                const active = filters.fields.includes(field)
                return (
                  <DropdownMenuCheckboxItem
                    key={field}
                    checked={active}
                    onSelect={(event) => {
                      event.preventDefault()
                      onToggleField(field)
                    }}
                    className="cat-menu-item cat-field-menu-item"
                  >
                    <code>{field}</code>
                    <span className="cat-field-count">{count}</span>
                  </DropdownMenuCheckboxItem>
                )
              })}
            </DropdownMenuContent>
          </DropdownMenu>

          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                className="cat-btn cat-btn-outline cat-btn-sm"
                aria-haspopup="menu"
              >
                <GitBranchIcon aria-hidden="true" />
                Git
                {filters.git.length ? (
                  <span className="cat-filter-badge">{filters.git.length}</span>
                ) : null}
                <ChevronDownIcon className="cat-chevron" aria-hidden="true" />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent
              align="end"
              sideOffset={6}
              className="cat-menu cat-field-menu"
            >
              <DropdownMenuLabel className="cat-menu-label">
                Git 状态 · 按文件 · 可多选
              </DropdownMenuLabel>
              {GIT_FILTER_ORDER.map((filter) => (
                <DropdownMenuCheckboxItem
                  key={filter}
                  checked={filters.git.includes(filter)}
                  onSelect={(event) => {
                    event.preventDefault()
                    onToggleGit(filter)
                  }}
                  className="cat-menu-item cat-field-menu-item"
                >
                  <span>{GIT_FILTER_LABEL[filter]}</span>
                  <span className="cat-field-count">{gitCounts[filter]}</span>
                </DropdownMenuCheckboxItem>
              ))}
              {gitCounts.unindexed > 0 ? (
                <div className="px-2 py-1 text-[11px] text-[var(--cat-amber)]">
                  {gitCounts.unindexed} 个文件未收录于 Git 快照
                </div>
              ) : null}
            </DropdownMenuContent>
          </DropdownMenu>

          <button
            type="button"
            className={`cat-btn cat-btn-outline cat-btn-sm cat-toggle${
              filters.secretsOnly ? " active" : ""
            }`}
            aria-pressed={filters.secretsOnly}
            title="只看含明文凭据的数据组"
            onClick={onToggleSecrets}
          >
            <ShieldAlertIcon aria-hidden="true" />
            凭据
            <span className="cat-secret-count">{secretCount}</span>
          </button>

          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                className="cat-btn cat-btn-outline cat-btn-sm"
                aria-haspopup="menu"
              >
                <ArrowUpDownIcon aria-hidden="true" />
                <span className="cat-sort-label">
                  {SORT_LABEL[filters.sort]}
                </span>
                <ChevronDownIcon className="cat-chevron" aria-hidden="true" />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent
              align="end"
              sideOffset={6}
              className="cat-menu cat-sort-menu"
            >
              <DropdownMenuLabel className="cat-menu-label">
                排序方式
              </DropdownMenuLabel>
              <DropdownMenuRadioGroup
                value={filters.sort}
                onValueChange={(value) => onSortChange(value as DataSort)}
              >
                {(Object.keys(SORT_LABEL) as DataSort[]).map((sort) => {
                  const Icon = SORT_ICON[sort]
                  return (
                    <DropdownMenuRadioItem
                      key={sort}
                      value={sort}
                      className="cat-menu-item"
                    >
                      <Icon aria-hidden="true" />
                      {SORT_LABEL[sort]}
                    </DropdownMenuRadioItem>
                  )
                })}
              </DropdownMenuRadioGroup>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>

      {showFilters ? (
        <div className="cat-active-filters">
          <span>筛选</span>
          {filters.fields.map((field) => (
            <span className="cat-filter-chip" key={field}>
              字段 <b>{field}</b>
              <button
                type="button"
                className="cat-chip-x"
                aria-label={`移除字段筛选 ${field}`}
                onClick={() => onToggleField(field)}
              >
                <XIcon aria-hidden="true" />
              </button>
            </span>
          ))}
          {filters.secretsOnly ? (
            <span className="cat-filter-chip">
              凭据 <b>仅含明文凭据</b>
              <button
                type="button"
                className="cat-chip-x"
                aria-label="关闭凭据筛选"
                onClick={onToggleSecrets}
              >
                <XIcon aria-hidden="true" />
              </button>
            </span>
          ) : null}
          {filters.git.map((filter) => (
            <span className="cat-filter-chip" key={filter}>
              Git <b>{GIT_FILTER_LABEL[filter]}</b>
              <button
                type="button"
                className="cat-chip-x"
                aria-label={`移除 Git ${GIT_FILTER_LABEL[filter]} 筛选`}
                onClick={() => onToggleGit(filter)}
              >
                <XIcon aria-hidden="true" />
              </button>
            </span>
          ))}
          <button
            type="button"
            className="cat-link-btn cat-clear-all"
            onClick={onClearAll}
          >
            清除全部
          </button>
        </div>
      ) : null}
    </>
  )
}
