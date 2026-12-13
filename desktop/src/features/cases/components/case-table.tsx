/**
 * 用例导航列表：一行 = 一个 pytest nodeid。
 *
 * 列表只承载「选中哪条用例」：标题 + 参数实例 + 执行状态点，不重复详情里的
 * 文件路径 / 行号 / 说明。资产、标签、数据与执行结果都在右侧详情面板里看，
 * 因此这里只有勾选、用例与操作三列，行高按单行收紧。
 *
 * 批量操作的「N 项已选」「清除选择」与「运行所选用例」放在表头（标题栏）：
 * 页脚只留范围与翻页，选中信息紧贴列表标题，不用每次滑到底部才能看到。
 * 没勾选时右侧整体不渲染，也不显示 0 项已选。
 *
 * 表头不再为批量操作单独占一列：标题格横跨「用例 + 操作」两列，批量按钮因此
 * 不会把每行的标题挤窄。行内操作只有「运行用例」，其余入口在右侧详情。
 */

import * as React from "react"
import { cn } from "cn"
import {
  ChevronLeftIcon,
  ChevronRightIcon,
  LoaderCircleIcon,
  PlayIcon,
  SearchIcon,
  XIcon,
} from "lucide-react"

import { Button } from "@/components/ui/button"
import { OverlayScroll } from "@/components/overlay-scroll"
import type { CaseItem } from "../types"
import { SelectionCheckbox } from "./case-badges"

export type CaseTableProps = {
  rows: CaseItem[]
  checked: ReadonlySet<string>
  activeId: string | null
  onRowClick: (id: string) => void
  onToggleChecked: (id: string) => void
  onToggleAll: () => void
  /** 运行单条用例（走 sidecar `run.start`）；行内只有这一个操作。 */
  onRunCase: (id: string) => void
  onClearFilters: () => void
  /** 清空已勾选的用例（含当前筛选外的）。 */
  onClearSelection: () => void
  rangeText: string
  pageLabel: string
  canPrev: boolean
  canNext: boolean
  onPrevPage: () => void
  onNextPage: () => void
  selectionCount: number
  hiddenCount: number
  /** 运行所选用例（走 sidecar `run.start`）；不传则隐藏运行入口。 */
  onRunSelection?: () => void
  /** 已有一个运行在跑：按钮转圈并禁用。 */
  runBusy?: boolean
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
  onRowClick,
  onToggleChecked,
  onToggleAll,
  onRunCase,
  onClearFilters,
  onClearSelection,
  rangeText,
  pageLabel,
  canPrev,
  canNext,
  onPrevPage,
  onNextPage,
  selectionCount,
  hiddenCount,
  onRunSelection,
  runBusy = false,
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
              {/* 标题格横跨「用例 + 操作」两列：已选组紧贴标题左侧读，
                  运行按钮靠右；不单独占一列，每行的标题因此能用满列表宽度。 */}
              <th colSpan={2}>
                <div className="case-th-bar">
                  <span className="case-th-title">用例</span>
                  {selectionCount > 0 ? (
                    <div className="case-th-bulk">
                      <span className="case-th-selected" title={selectionTitle}>
                        <b className="tabular-nums">{selectionCount}</b>
                        <span className="case-th-selected-suffix"> 项已选</span>
                        {hiddenCount > 0 ? (
                          <span className="case-th-selected-hidden">
                            {" · "}
                            {hiddenCount} 条在筛选外
                          </span>
                        ) : null}
                      </span>
                      <button
                        type="button"
                        className="case-th-clear"
                        aria-label="清除选择"
                        title={`清除选择（${selectionCount} 条）`}
                        onClick={onClearSelection}
                      >
                        <XIcon className="size-3" aria-hidden="true" />
                      </button>
                    </div>
                  ) : null}
                  {/* 运行不属于「已选」这一组：贴右排，和详情里的主操作同一侧。 */}
                  {selectionCount > 0 && onRunSelection ? (
                    <Button
                      type="button"
                      size="xs"
                      aria-label={`运行所选 ${selectionCount} 条用例`}
                      title={
                        runBusy
                          ? "正在运行…"
                          : "运行所选用例（需要引擎已信任）"
                      }
                      onClick={onRunSelection}
                      disabled={runBusy}
                      className="case-th-run text-[11px]"
                    >
                      {runBusy ? (
                        <LoaderCircleIcon
                          className="size-3 animate-spin"
                          aria-hidden="true"
                        />
                      ) : (
                        <PlayIcon className="size-3" aria-hidden="true" />
                      )}
                      <span className="case-th-run-label">
                        {runBusy ? "正在运行…" : "运行所选用例"}
                      </span>
                    </Button>
                  ) : null}
                </div>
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
                          aria-label={`运行用例 ${item.displayTitle}`}
                          title={runBusy ? "正在运行…" : "运行用例"}
                          disabled={runBusy}
                          onClick={(event) => {
                            event.stopPropagation()
                            onRunCase(item.id)
                          }}
                          className="case-row-run grid size-6 place-items-center rounded-md text-muted-foreground/60 opacity-0 transition-all group-hover:opacity-100 group-focus-within:opacity-100 hover:bg-info-soft hover:text-info focus-visible:opacity-100 disabled:cursor-progress disabled:opacity-30"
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
