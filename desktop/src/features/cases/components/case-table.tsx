/**
 * 用例导航列表：一行 = 一个 pytest nodeid。
 *
 * 列表只承载「选中哪条用例」：标题 + 参数实例 + 执行状态点，不重复详情里的
 * 文件路径 / 行号 / 说明。资产、标签、数据与执行结果都在右侧详情面板里看，
 * 因此这里只有勾选、用例与操作三列，行高按单行收紧。
 *
 * 批量操作的「N 项已选」与复制按钮放在表头（标题栏）：页脚只留给范围与翻页，
 * 选中信息紧贴列表标题，不用每次滑到底部才能看到。没勾选时不渲染 0 项已选。
 */

import * as React from "react"
import { cn } from "cn"
import {
  ArrowDownIcon,
  ArrowUpIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  PlayIcon,
  SearchIcon,
  SquareTerminalIcon,
} from "lucide-react"

import { Button } from "@/components/ui/button"
import { OverlayScroll } from "@/components/overlay-scroll"
import type { CaseItem, SortKey } from "../types"
import { SelectionCheckbox } from "./case-badges"

function SortArrow({ active, direction }: { active: boolean; direction: "up" | "down" }) {
  const Icon = direction === "up" ? ArrowUpIcon : ArrowDownIcon
  return (
    <Icon
      className={cn(
        "size-2.5 shrink-0 text-muted-foreground/50 transition-opacity",
        active ? "text-foreground opacity-100" : "opacity-0 group-hover:opacity-70"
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
  /** 复制单条用例的运行命令；行内只有这一个操作，其余入口在右侧详情。 */
  onCopyCommand: (id: string) => void
  onSort: (sort: SortKey) => void
  onClearFilters: () => void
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
  onCopyCommand,
  onSort,
  onClearFilters,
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
  emptyState,
  footerExtra,
}: CaseTableProps) {
  const visibleIds = rows.map((item) => item.id)
  const allSelected =
    visibleIds.length > 0 && visibleIds.every((id) => checked.has(id))
  const someSelected = !allSelected && visibleIds.some((id) => checked.has(id))
  const selectionTitle =
    selectionCount > 0
      ? `已选 ${selectionCount} 条${
          hiddenCount > 0 ? `，其中 ${hiddenCount} 条在当前筛选外` : ""
        }`
      : undefined

  // 表头固定在滚动区之外，滚动条浮在内容之上（OverlayScroll，与数据组列表同款）：
  // 内容与表头等宽，两张 table 用同一份 colgroup 就天然对齐。
  // 整张表只保留一个 Tab 停靠点：键盘停留的行 → 当前选中的行 → 首行。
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
    <div className="case-nav-list flex min-h-0 flex-1 flex-col">
      {/* 表头独立于滚动区：滚动条不再压住「用例」那一条。 */}
      <div className="case-table-head flex-none">
        <table className="case-table">
          <colgroup>
            <col className="case-col-check" />
            <col />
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
              <th className="group" aria-sort={sort === "title" ? "ascending" : "none"}>
                <div className="case-th-bar">
                  <button
                    type="button"
                    className="case-th-sort"
                    onClick={() => onSort("title")}
                  >
                    用例
                    <SortArrow active={sort === "title"} direction="up" />
                  </button>
                  {selectionCount > 0 ? (
                    <>
                      <span className="case-th-selected" title={selectionTitle}>
                        <b className="tabular-nums">{selectionCount}</b> 项已选
                        {hiddenCount > 0 ? (
                          <span className="case-th-selected-hidden">
                            {" · "}
                            {hiddenCount} 条在筛选外
                          </span>
                        ) : null}
                      </span>
                      <button
                        type="button"
                        title="清除已选用例"
                        aria-label="清除已选用例"
                        onClick={onClearSelection}
                        className="case-th-clear"
                      >
                        清除
                      </button>
                    </>
                  ) : null}
                </div>
              </th>
              <th>
                {selectionCount > 0 ? (
                  <button
                    type="button"
                    aria-label={`复制所选 ${selectionCount} 条用例的运行命令`}
                    title="复制所选用例的运行命令"
                    onClick={onCopySelectionCommand}
                    className="case-th-copy"
                  >
                    <SquareTerminalIcon className="size-3.5" aria-hidden="true" />
                  </button>
                ) : (
                  <span className="sr-only">操作</span>
                )}
              </th>
            </tr>
          </thead>
        </table>
      </div>

      <OverlayScroll
        className="min-h-0 flex-1"
        scrollClassName="case-table-scroll"
      >
        <table className="case-table">
          <colgroup>
            <col className="case-col-check" />
            <col />
            <col className="case-col-actions" />
          </colgroup>
          <tbody>
            {rows.length === 0 ? (
              <tr>
                <td colSpan={3} className="h-[240px]!">
                  <div className="flex flex-col items-center justify-center gap-1.5 text-xs whitespace-normal text-muted-foreground/70">
                    <span className="mb-0.5 grid size-9 place-items-center rounded-full bg-muted text-muted-foreground/80">
                      <SearchIcon className="size-4.5" aria-hidden="true" />
                    </span>
                    <strong className="text-xs font-medium text-foreground/80">
                      {emptyState?.title ?? "没有匹配的用例"}
                    </strong>
                    <span className="text-center">
                      {emptyState?.hint ?? "试试调整搜索、标记或跳过原因"}
                    </span>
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
                return (
                  <tr
                    key={item.id}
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
                      <span
                        className="block truncate text-xs font-medium text-foreground"
                        title={`${item.title}\n${item.id}${
                          item.description ? `\n${item.description}` : ""
                        }`}
                      >
                        {item.displayTitle}
                      </span>
                    </td>
                    <td>
                      <div className="flex items-center justify-end">
                        <button
                          type="button"
                          aria-label={`复制 ${item.displayTitle} 的运行命令`}
                          title="复制 pytest 命令"
                          onClick={(event) => {
                            event.stopPropagation()
                            onCopyCommand(item.id)
                          }}
                          className="case-row-copy grid size-6 place-items-center rounded-md text-muted-foreground/60 opacity-0 transition-all group-hover:opacity-100 group-focus-within:opacity-100 hover:bg-info-soft hover:text-info focus-visible:opacity-100"
                        >
                          <PlayIcon className="size-3" aria-hidden="true" />
                        </button>
                      </div>
                    </td>
                  </tr>
                )
              })
            )}
          </tbody>
        </table>
      </OverlayScroll>

      {footerExtra ?? (
        <div className="flex h-9 flex-none items-center gap-2 border-t border-border bg-muted/20 px-3.5 text-xs text-muted-foreground">
          {/* 选中信息已上移到标题栏，页脚只留范围与翻页。 */}
          <div className="flex min-w-0 items-center gap-1.5 whitespace-nowrap">
            <span className="case-footer-range text-xs tabular-nums text-muted-foreground/70">
              {rangeText}
            </span>
            {pageLabel ? (
              <span className="case-footer-page-label text-xs tabular-nums text-muted-foreground/60">
                {pageLabel}
              </span>
            ) : null}
          </div>

          <div className="ml-auto flex items-center gap-1.5 whitespace-nowrap">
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
    </div>
  )
}
