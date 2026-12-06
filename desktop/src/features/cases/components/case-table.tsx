/**
 * 用例表格：一行 = 一个 pytest nodeid。
 *
 * 6 列（勾选 / 用例 / 资产 / 标签数据 / 执行状态 / 操作）。
 * 文件行与 Git 小圆点收进用例列第二行；“运行”落成“复制运行命令”，页面不假装执行。
 */

import * as React from "react"
import { cn } from "cn"
import {
  ArrowDownIcon,
  ArrowUpIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  DatabaseIcon,
  FileCodeIcon,
  MoreHorizontalIcon,
  PlayIcon,
  SearchIcon,
  SquareTerminalIcon,
} from "lucide-react"

import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { GitDot } from "../../git/components/git-badge"
import { MAX_BATCH_CASES } from "../lib/case-command"
import { paramLabel, shortFileLabel } from "../lib/case-health"
import type { CaseAction, CaseItem, SortKey } from "../types"
import { AssetBadge, MarkerList, RunCell, SelectionCheckbox } from "./case-badges"
import { CaseInlineSource } from "./case-inline-source"

function SortArrow({ active, direction }: { active: boolean; direction: "up" | "down" }) {
  const Icon = direction === "up" ? ArrowUpIcon : ArrowDownIcon
  return (
    <Icon
      className={cn(
        "size-2.5 shrink-0 text-muted-foreground/50 transition-opacity",
        active ? "opacity-100" : "opacity-0 group-hover:opacity-70"
      )}
      aria-hidden="true"
    />
  )
}

export type CaseTableProps = {
  rows: CaseItem[]
  checked: ReadonlySet<string>
  activeId: string | null
  sort: SortKey
  onRowClick: (id: string) => void
  onToggleChecked: (id: string) => void
  onToggleAll: () => void
  onRowAction: (id: string, action: CaseAction) => void
  onSort: (sort: SortKey) => void
  onClearFilters: () => void
  /** 已在列表内展开源码的用例 id。 */
  expandedSource: ReadonlySet<string>
  onToggleSource: (id: string) => void
  onCopy: (text: string, message: string) => void
  rangeText: string
  pageLabel: string
  canPrev: boolean
  canNext: boolean
  onPrevPage: () => void
  onNextPage: () => void
  selectionCount: number
  hiddenCount: number
  onClearSelection: () => void
  onCopySelectionCommand: () => void
  /** 索引快照时间；用于“未纳入/通过”的 tooltip。 */
  snapshotAt: string
  /** Git 筛选为空时给出可操作的解释，而不是泛泛的“没有匹配”。 */
  emptyState?: {
    title: string
    hint: string
    actionLabel?: string
    onAction?: () => void
  }
  /** 运行条等替代页脚；当前页面未使用，保留插槽便于后续接 sidecar。 */
  footerExtra?: React.ReactNode
}

export function CaseTable({
  rows,
  checked,
  activeId,
  sort,
  onRowClick,
  onToggleChecked,
  onToggleAll,
  onRowAction,
  onSort,
  onClearFilters,
  expandedSource,
  onToggleSource,
  onCopy,
  rangeText,
  pageLabel,
  canPrev,
  canNext,
  onPrevPage,
  onNextPage,
  selectionCount,
  hiddenCount,
  onClearSelection,
  onCopySelectionCommand,
  snapshotAt,
  emptyState,
  footerExtra,
}: CaseTableProps) {
  const visibleIds = rows.map((item) => item.id)
  const allSelected =
    visibleIds.length > 0 && visibleIds.every((id) => checked.has(id))
  const someSelected = !allSelected && visibleIds.some((id) => checked.has(id))

  // 整张表只保留一个 Tab 停靠点：键盘停留的行 → 打开详情的行 → 首行。
  const [focusedId, setFocusedId] = React.useState<string | null>(null)
  const tabStopId =
    focusedId && visibleIds.includes(focusedId)
      ? focusedId
      : visibleIds.includes(activeId ?? "")
        ? activeId
        : (visibleIds[0] ?? null)

  const onRowKeyDown = (
    event: React.KeyboardEvent<HTMLTableRowElement>,
    id: string
  ) => {
    if ((event.target as HTMLElement).closest("button")) return

    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault()
      const nodes = Array.from(
        event.currentTarget.parentElement?.querySelectorAll<HTMLTableRowElement>(
          "tr[data-case-id]"
        ) ?? []
      )
      const index = nodes.indexOf(event.currentTarget)
      nodes[index + (event.key === "ArrowDown" ? 1 : -1)]?.focus()
      return
    }

    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault()
      onRowClick(id)
    }
  }

  return (
    <>
      <div className="min-h-0 flex-1 overflow-auto">
        <table className="case-table">
          <colgroup>
            <col className="case-col-check" />
            <col />
            <col className="case-col-asset" />
            <col className="case-col-tags" />
            <col className="case-col-run" />
            <col className="case-col-actions" />
          </colgroup>
          <thead>
            <tr>
              <th>
                <SelectionCheckbox
                  checked={allSelected}
                  indeterminate={someSelected}
                  label="选择当前页全部用例"
                  onToggle={onToggleAll}
                />
              </th>
              <th
                className="group"
                aria-sort={sort === "title" ? "ascending" : "none"}
              >
                <button
                  type="button"
                  className="case-th-sort"
                  onClick={() => onSort("title")}
                >
                  用例
                  <SortArrow active={sort === "title"} direction="up" />
                </button>
              </th>
              <th className="case-col-asset">资产</th>
              <th className="case-col-tags">标签 / 数据</th>
              <th
                className="group case-col-run"
                aria-sort={sort === "duration" ? "descending" : "none"}
              >
                <button
                  type="button"
                  className="case-th-sort"
                  onClick={() => onSort("duration")}
                  title="按上次运行耗时排序"
                >
                  执行状态
                  <SortArrow active={sort === "duration"} direction="down" />
                </button>
              </th>
              <th>
                <span className="sr-only">操作</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 ? (
              <tr>
                <td colSpan={6} className="h-[240px]!">
                  <div className="flex flex-col items-center justify-center gap-1.5 text-xs text-muted-foreground/70">
                    <span className="mb-0.5 grid size-9 place-items-center rounded-full bg-muted text-muted-foreground/80">
                      <SearchIcon className="size-4.5" aria-hidden="true" />
                    </span>
                    <strong className="text-xs font-medium text-foreground/80">
                      {emptyState?.title ?? "没有匹配的用例"}
                    </strong>
                    <span>{emptyState?.hint ?? "试试调整搜索、标记或跳过原因"}</span>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="mt-1 h-7 text-xs"
                      onClick={emptyState?.onAction ?? onClearFilters}
                    >
                      {emptyState?.actionLabel ?? "清除筛选"}
                    </Button>
                  </div>
                </td>
              </tr>
            ) : (
              rows.map((item, index) => {
                const isActive = activeId === item.id
                const isChecked = checked.has(item.id)
                const isSourceOpen = expandedSource.has(item.id)
                const param = paramLabel(item)
                return (
                  <React.Fragment key={item.id}>
                    <tr
                        data-case-id={item.id}
                        tabIndex={item.id === tabStopId ? 0 : -1}
                        aria-current={isActive ? "true" : undefined}
                        onFocus={() => setFocusedId(item.id)}
                        onClick={(event) => {
                          if ((event.target as HTMLElement).closest("button")) return
                          onRowClick(item.id)
                        }}
                        onKeyDown={(event) => onRowKeyDown(event, item.id)}
                        className={cn(
                          "group",
                          index % 2 === 1 && "case-row-alt",
                          isActive && "case-row-selected"
                        )}
                      >
                      <td>
                        <SelectionCheckbox
                          checked={isChecked}
                          label={`选择 ${item.displayTitle}`}
                          onToggle={() => onToggleChecked(item.id)}
                        />
                      </td>
                      <td className="min-w-0">
                        <div className="flex min-w-0 flex-col gap-0.5 py-1">
                          <div className="flex min-w-0 items-center gap-1.5">
                            <button
                              type="button"
                              aria-expanded={isSourceOpen}
                              aria-label={
                                isSourceOpen ? "收起源码" : "在列表中展开源码"
                              }
                              title={
                                isSourceOpen ? "收起源码" : "在列表中展开源码"
                              }
                              onClick={(event) => {
                                event.stopPropagation()
                                onToggleSource(item.id)
                              }}
                              className="grid size-4 shrink-0 place-items-center rounded text-muted-foreground/45 transition-colors hover:bg-muted hover:text-foreground"
                            >
                              <ChevronRightIcon
                                className={cn(
                                  "size-3 transition-transform",
                                  isSourceOpen && "rotate-90"
                                )}
                                aria-hidden="true"
                              />
                            </button>
                            <span
                              className="truncate text-xs font-medium text-foreground"
                              title={`${item.title}\n${item.id}${
                                item.description ? `\n${item.description}` : ""
                              }`}
                            >
                              {item.displayTitle}
                            </span>
                            {param ? (
                              <span
                                className="case-sheet-monospace max-w-[120px] shrink-0 truncate rounded border border-border bg-muted/40 px-1 text-[10px] text-muted-foreground"
                                title={`参数实例：${param}（共 ${item.paramTotal} 组）`}
                              >
                                参数 {param}
                              </span>
                            ) : null}
                          </div>
                          <div className="flex min-w-0 items-center gap-1 text-[11px] text-muted-foreground/70">
                            <span
                              className="case-sheet-monospace truncate"
                              title={`${item.file}:${item.line}`}
                            >
                              {shortFileLabel(item.file)}:{item.line}
                            </span>
                            <GitDot state={item.git} />
                            {item.description ? (
                              <>
                                <span className="shrink-0 text-muted-foreground/40">
                                  ·
                                </span>
                                <span className="truncate" title={item.description}>
                                  {item.description}
                                </span>
                              </>
                            ) : null}
                          </div>
                        </div>
                      </td>
                      <td className="case-col-asset">
                        <AssetBadge kind={item.asset} />
                      </td>
                      <td className="case-col-tags">
                        <div className="flex min-w-0 items-center gap-1 overflow-hidden">
                          {item.markers.length ? (
                            <MarkerList markers={item.markers} max={1} />
                          ) : null}
                          {item.data ? (
                            <span
                              className="inline-flex min-w-0 items-center gap-1 text-xs text-muted-foreground"
                              title={`${item.data.file}#${item.data.group}`}
                            >
                              <DatabaseIcon
                                className="size-3 shrink-0 text-violet"
                                aria-hidden="true"
                              />
                              <span className="case-sheet-monospace truncate">
                                {item.data.group}
                              </span>
                            </span>
                          ) : null}
                          {!item.markers.length && !item.data ? (
                            <span className="text-xs text-muted-foreground/50">—</span>
                          ) : null}
                        </div>
                      </td>
                      <td className="case-col-run">
                        <RunCell
                          run={item.lastRun}
                          skipInfo={item.skipInfo}
                          snapshotAt={snapshotAt}
                        />
                      </td>
                      <td>
                        <div className="flex items-center justify-end gap-0">
                          <button
                            type="button"
                            aria-expanded={isSourceOpen}
                            aria-label={
                              isSourceOpen ? "收起源码" : "在列表中展开源码"
                            }
                            title={isSourceOpen ? "收起源码" : "在列表中展开源码"}
                            onClick={(event) => {
                              event.stopPropagation()
                              onToggleSource(item.id)
                            }}
                            className="grid size-5 place-items-center rounded text-muted-foreground/60 opacity-0 transition-all group-hover:opacity-100 group-focus-within:opacity-100 hover:bg-violet-soft hover:text-violet focus-visible:opacity-100"
                          >
                            <FileCodeIcon className="size-3" aria-hidden="true" />
                          </button>
                          <button
                            type="button"
                            aria-label={`复制 ${item.displayTitle} 的运行命令`}
                            title="复制 pytest 命令"
                            onClick={(event) => {
                              event.stopPropagation()
                              onRowAction(item.id, "copy-command")
                            }}
                            className="grid size-5 place-items-center rounded text-muted-foreground/60 opacity-0 transition-all group-hover:opacity-100 group-focus-within:opacity-100 hover:bg-info-soft hover:text-info focus-visible:opacity-100"
                          >
                            <PlayIcon className="size-3" aria-hidden="true" />
                          </button>
                          <DropdownMenu>
                            <DropdownMenuTrigger asChild>
                              <button
                                type="button"
                                aria-label="更多操作"
                                title="更多操作"
                                onClick={(event) => event.stopPropagation()}
                                className="grid size-5 place-items-center rounded text-muted-foreground/70 hover:bg-muted hover:text-foreground"
                              >
                                <MoreHorizontalIcon
                                  className="size-3.5"
                                  aria-hidden="true"
                                />
                              </button>
                            </DropdownMenuTrigger>
                            <DropdownMenuContent align="end" className="w-56">
                              <DropdownMenuItem
                                onSelect={() => onRowAction(item.id, "copy-command")}
                                className="h-7 text-xs"
                              >
                                <SquareTerminalIcon className="size-3.5 text-muted-foreground" />
                                复制运行命令
                              </DropdownMenuItem>
                              <DropdownMenuItem
                                onSelect={() => onRowAction(item.id, "copy-nodeid")}
                                className="h-7 text-xs"
                              >
                                <FileCodeIcon className="size-3.5 text-muted-foreground" />
                                复制 nodeid
                              </DropdownMenuItem>
                              <DropdownMenuItem
                                onSelect={() => onRowAction(item.id, "copy-path")}
                                className="h-7 text-xs"
                              >
                                <FileCodeIcon className="size-3.5 text-muted-foreground" />
                                复制 路径:行
                              </DropdownMenuItem>
                              <DropdownMenuSeparator />
                              <DropdownMenuItem
                                onSelect={() => onRowAction(item.id, "open-source")}
                                className="h-7 text-xs"
                              >
                                <FileCodeIcon className="size-3.5 text-muted-foreground" />
                                在详情中查看源码
                              </DropdownMenuItem>
                              {item.data ? (
                                <DropdownMenuItem
                                  onSelect={() => onRowAction(item.id, "open-data")}
                                  className="h-7 text-xs"
                                >
                                  <DatabaseIcon className="size-3.5 text-muted-foreground" />
                                  在测试数据中查看
                                </DropdownMenuItem>
                              ) : null}
                            </DropdownMenuContent>
                          </DropdownMenu>
                        </div>
                      </td>
                    </tr>
                    {isSourceOpen ? (
                      <tr className="case-source-row">
                        <td colSpan={6}>
                          <CaseInlineSource
                            item={item}
                            onCopy={onCopy}
                            onOpenDetail={() => onRowClick(item.id)}
                            onCollapse={() => onToggleSource(item.id)}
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
      </div>

      {footerExtra ?? (
        <div className="flex h-11 flex-none items-center gap-2 border-t border-border bg-muted/20 px-3.5 text-xs text-muted-foreground">
          <div className="flex min-w-0 items-center gap-2">
            <span className="tabular-nums">
              <b className="font-semibold text-foreground">{selectionCount}</b> 项已选
              {hiddenCount > 0 ? (
                <span className="ml-1 text-xs text-muted-foreground/70">
                  · {hiddenCount} 条在筛选外
                </span>
              ) : null}
            </span>
            {selectionCount > 0 ? (
              <button
                type="button"
                onClick={onClearSelection}
                className="text-xs text-muted-foreground hover:text-foreground hover:underline hover:underline-offset-2"
              >
                清除
              </button>
            ) : null}
            <span className="h-3 w-px bg-border" aria-hidden="true" />
            {selectionCount === 0 ? (
              <span className="text-xs whitespace-nowrap text-muted-foreground/70">
                勾选用例后可复制批量运行命令（单次最多 {MAX_BATCH_CASES} 条）
              </span>
            ) : (
              <Button
                type="button"
                size="sm"
                className="h-[26px] gap-1 px-2 text-xs"
                onClick={onCopySelectionCommand}
              >
                <SquareTerminalIcon className="size-3" aria-hidden="true" />
                复制运行命令
              </Button>
            )}
          </div>

          <div className="ml-auto flex items-center gap-1.5 whitespace-nowrap">
            <span className="text-xs tabular-nums text-muted-foreground/70">
              {rangeText}
            </span>
            {pageLabel ? (
              <span className="text-xs tabular-nums text-muted-foreground/60">
                {pageLabel}
              </span>
            ) : null}
            <button
              type="button"
              aria-label="上一页"
              disabled={!canPrev}
              onClick={onPrevPage}
              className="grid size-[23px] place-items-center rounded border border-border bg-background text-muted-foreground hover:border-muted-foreground/40 hover:text-foreground disabled:opacity-40 disabled:hover:border-border disabled:hover:text-muted-foreground"
            >
              <ChevronLeftIcon className="size-3" aria-hidden="true" />
            </button>
            <button
              type="button"
              aria-label="下一页"
              disabled={!canNext}
              onClick={onNextPage}
              className="grid size-[23px] place-items-center rounded border border-border bg-background text-muted-foreground hover:border-muted-foreground/40 hover:text-foreground disabled:opacity-40 disabled:hover:border-border disabled:hover:text-muted-foreground"
            >
              <ChevronRightIcon className="size-3" aria-hidden="true" />
            </button>
          </div>
        </div>
      )}
    </>
  )
}
