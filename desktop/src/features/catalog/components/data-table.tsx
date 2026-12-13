/**
 * 数据组导航列表：一行 = 一个 YAML group。
 *
 * 列表只负责「选中哪组数据」：group 名、参数条数、绑定与凭据标记。
 * 校验状态、Git 状态、字段契约、来源都在右侧常驻详情里看，因此表格保持单行，
 * 行尾不再重复放状态圆点（一份状态只出现一次）。
 *
 * 大目录只渲染视口内的行（固定 39px 行高 + 上下占位行）；键盘上下移动按
 * 索引滚动后聚焦，不依赖目标行已经在 DOM 里。
 */

import * as React from "react"
import { cn } from "cn"
import {
  CopyIcon,
  Link2OffIcon,
  LinkIcon,
  SearchIcon,
  ShieldAlertIcon,
} from "lucide-react"

import { Button } from "@/components/ui/button"
import { OverlayScroll } from "@/components/overlay-scroll"
import type { DataGroup } from "../types"

export type DataTableProps = {
  groups: DataGroup[]
  activeId: string | null
  onRowClick: (id: string) => void
  /** 行内只保留「复制 YAML」；其余动作在常驻详情里完成。 */
  onCopyYaml: (group: DataGroup) => void
  onClearFilters: () => void
  /** Git 筛选为空时给出可操作的解释，而不是泛泛的“没有匹配”。 */
  emptyState?: {
    title: string
    hint: string
    actionLabel?: string
    onAction?: () => void
  }
}

type DataTableRowProps = {
  group: DataGroup
  index: number
  active: boolean
  tabStop: boolean
  onRowClick: (id: string) => void
  onCopyYaml: (group: DataGroup) => void
  onFocusRow: (id: string) => void
  onRowKeyDown: (
    event: React.KeyboardEvent<HTMLTableRowElement>,
    id: string
  ) => void
}

const DataTableRow = React.memo(function DataTableRow({
  group,
  index,
  active,
  tabStop,
  onRowClick,
  onCopyYaml,
  onFocusRow,
  onRowKeyDown,
}: DataTableRowProps) {
  const binding = group.bindings[0]
  // Validation already reports plaintext credentials. Do not rescan every row
  // here; the table may contain thousands of groups and rerenders on selection.
  const masked =
    group.issuesReady &&
    group.issues.some((issue) => issue.code === "plaintext-secret")

  return (
    <tr
      data-group-id={group.id}
      tabIndex={tabStop ? 0 : -1}
      aria-current={active ? "true" : undefined}
      onFocus={() => onFocusRow(group.id)}
      onClick={(event) => {
        if ((event.target as HTMLElement).closest("button")) return
        onRowClick(group.id)
      }}
      onKeyDown={(event) => onRowKeyDown(event, group.id)}
      className={cn(
        "group",
        index % 2 === 1 && "cat-data-row-alt",
        active && "cat-data-row-selected"
      )}
    >
      <td className="min-w-0">
        <div className="flex min-w-0 items-center gap-1.5">
          <span
            className="cat-mono min-w-0 truncate text-xs font-medium text-foreground"
            title={`${group.id}\n${group.fields.length} 个字段\n${
              group.desc || "未填写说明"
            }`}
          >
            {group.group}
          </span>
          {group.draft ? (
            <span className="inline-flex h-4 shrink-0 items-center rounded border border-violet-border bg-violet-soft px-1 text-[10px] leading-none font-medium text-violet">
              草稿
            </span>
          ) : null}
          <span
            className="shrink-0 rounded border border-border bg-muted/40 px-1 text-[10px] tabular-nums text-muted-foreground"
            title={`${group.rowCount} 条参数`}
          >
            {group.rowCount} 行
          </span>
          {binding ? (
            <span
              role="img"
              aria-label={`${group.bindings.length} 处测试引用`}
              title={`${binding.testFile}::${binding.className}::${binding.testName}`}
              className="inline-flex shrink-0"
            >
              <LinkIcon className="size-3 text-info" aria-hidden="true" />
            </span>
          ) : group.bindingsKnown ? (
            <span
              role="img"
              aria-label="没有测试引用"
              title="未绑定测试"
              className="inline-flex shrink-0"
            >
              <Link2OffIcon
                className="size-3 text-muted-foreground/50"
                aria-hidden="true"
              />
            </span>
          ) : null}
          {masked ? (
            <span
              role="img"
              aria-label="含明文凭据"
              title="含明文凭据，详情默认遮罩"
              className="inline-flex shrink-0"
            >
              <ShieldAlertIcon
                className="size-3 text-critical"
                aria-hidden="true"
              />
            </span>
          ) : null}
        </div>
      </td>
      <td>
        <div className="flex items-center justify-end">
          <button
            type="button"
            aria-label={`复制 ${group.group} 的 YAML 片段`}
            title="复制 YAML 片段（凭据已遮罩）"
            onClick={(event) => {
              event.stopPropagation()
              onCopyYaml(group)
            }}
            className="grid size-6 place-items-center rounded-md text-muted-foreground/60 opacity-0 transition-all group-hover:opacity-100 group-focus-within:opacity-100 hover:bg-info-soft hover:text-info focus-visible:opacity-100"
          >
            <CopyIcon className="size-3.5" aria-hidden="true" />
          </button>
        </div>
      </td>
    </tr>
  )
})

/** Fallback until the first row is measured; CSS may change the real height. */
const DEFAULT_ROW_HEIGHT = 39
const OVERSCAN = 8

type Viewport = { top: number; height: number }

export function DataTable({
  groups,
  activeId,
  onRowClick,
  onCopyYaml,
  onClearFilters,
  emptyState,
}: DataTableProps) {
  // 表头固定在滚动区之外，滚动条浮在内容之上（OverlayScroll）：内容与表头等宽，
  // 两张 table 共用一份 colgroup 就天然对齐；行分隔线也能铺到面板右边缘。
  // 整张表只保留一个 Tab 停靠点：键盘停留的行 → 当前选中行 → 首行。
  const [focusedId, setFocusedId] = React.useState<string | null>(null)
  const [pendingFocusId, setPendingFocusId] = React.useState<string | null>(null)
  const [viewport, setViewport] = React.useState<Viewport>({ top: 0, height: 0 })
  const [rowHeight, setRowHeight] = React.useState(DEFAULT_ROW_HEIGHT)
  const listRef = React.useRef<HTMLDivElement>(null)
  const scrollerRef = React.useRef<HTMLDivElement | null>(null)

  const commitViewport = React.useCallback((scroller: HTMLDivElement) => {
    setViewport((previous) =>
      previous.top === scroller.scrollTop &&
      previous.height === scroller.clientHeight
        ? previous
        : { top: scroller.scrollTop, height: scroller.clientHeight }
    )
  }, [])

  React.useEffect(() => {
    const scroller =
      listRef.current?.querySelector<HTMLDivElement>(".cat-data-scroll") ?? null
    scrollerRef.current = scroller
    if (!scroller) return
    let frame = 0
    const sync = () => {
      frame = 0
      commitViewport(scroller)
      // Measure the real row height once a row is rendered: CSS box-sizing /
      // border changes must not desynchronize the spacer heights.
      const row = scroller.querySelector<HTMLElement>("tr[data-group-id]")
      const measured = row?.getBoundingClientRect().height ?? 0
      if (measured > 1) {
        setRowHeight((previous) =>
          Math.abs(previous - measured) > 0.5 ? measured : previous
        )
      }
    }
    frame = window.requestAnimationFrame(sync)
    const onScroll = () => {
      if (frame) return
      frame = window.requestAnimationFrame(sync)
    }
    scroller.addEventListener("scroll", onScroll, { passive: true })
    const observer = new ResizeObserver(sync)
    observer.observe(scroller)
    return () => {
      if (frame) window.cancelAnimationFrame(frame)
      scroller.removeEventListener("scroll", onScroll)
      observer.disconnect()
      scrollerRef.current = null
    }
  }, [commitViewport])

  const total = groups.length
  const viewportRows = Math.max(1, Math.ceil(viewport.height / rowHeight))
  let start = Math.max(0, Math.floor(viewport.top / rowHeight) - OVERSCAN)
  // Filters can shrink the list while the scroller still sits at an old
  // offset; clamp so the window never starts past the end.
  start = Math.min(start, Math.max(0, total - 1))
  let end = Math.min(total, start + viewportRows + OVERSCAN * 2)
  // Keep the row we are about to focus mounted even when it is outside the
  // current window; the spacer heights still describe the full list.
  const pendingIndex = pendingFocusId
    ? groups.findIndex((group) => group.id === pendingFocusId)
    : -1
  if (pendingIndex >= 0 && (pendingIndex < start || pendingIndex >= end)) {
    start = Math.max(0, pendingIndex - 1)
    end = Math.min(total, pendingIndex + 2)
  }
  const shown = groups.slice(start, end)

  const renderedIds = new Set(shown.map((group) => group.id))
  const tabStopId =
    focusedId && renderedIds.has(focusedId)
      ? focusedId
      : activeId && renderedIds.has(activeId)
        ? activeId
        : (shown[0]?.id ?? null)

  const scrollToIndex = React.useCallback(
    (index: number) => {
      const scroller = scrollerRef.current
      if (!scroller || index < 0) return
      const top = index * rowHeight
      const bottom = top + rowHeight
      if (top < scroller.scrollTop) {
        scroller.scrollTop = top
      } else if (bottom > scroller.scrollTop + scroller.clientHeight) {
        scroller.scrollTop = bottom - scroller.clientHeight
      }
    },
    [rowHeight]
  )

  const focusIndex = React.useCallback(
    (index: number) => {
      if (index < 0 || index >= groups.length) return
      scrollToIndex(index)
      setPendingFocusId(groups[index].id)
    },
    [groups, scrollToIndex]
  )

  const onRowKeyDown = React.useCallback(
    (event: React.KeyboardEvent<HTMLTableRowElement>, id: string) => {
      if ((event.target as HTMLElement).closest("button")) return

      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault()
        const index = groups.findIndex((group) => group.id === id)
        focusIndex(index + (event.key === "ArrowDown" ? 1 : -1))
        return
      }

      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault()
        onRowClick(id)
      }
    },
    [focusIndex, groups, onRowClick]
  )
  const onFocusRow = React.useCallback((id: string) => setFocusedId(id), [])

  React.useEffect(() => {
    if (!pendingFocusId) return
    const row = listRef.current?.querySelector<HTMLElement>(
      `tr[data-group-id="${CSS.escape(pendingFocusId)}"]`
    )
    if (!row) return
    row.focus()
    queueMicrotask(() => setPendingFocusId(null))
  }, [end, pendingFocusId, start])

  // 选中项变化（点击/上一个/下一个/页面跳转）时把它滚进视口；虚拟滚动下
  // 不能靠 DOM 行是否存在来判断。只在 activeId 变化时滚动：后台投影更新
  // （Git/校验）不应该把正在浏览的用户拽回选中行。
  const lastActiveRef = React.useRef<string | null>(null)
  React.useEffect(() => {
    if (!activeId) {
      lastActiveRef.current = null
      return
    }
    if (lastActiveRef.current === activeId) return
    lastActiveRef.current = activeId
    const index = groups.findIndex((group) => group.id === activeId)
    if (index >= 0) scrollToIndex(index)
  }, [activeId, groups, scrollToIndex])

  return (
    <div ref={listRef} className="cat-data-list flex min-h-0 flex-1 flex-col">
      {/* 表头独立于滚动区：滚动条不再压住「数据组」那一条。 */}
      <div className="cat-data-head">
        <table className="cat-data-table">
          <colgroup>
            <col />
            <col className="cat-col-actions" />
          </colgroup>
          <thead>
            <tr>
              <th>数据组</th>
              <th>
                <span className="sr-only">操作</span>
              </th>
            </tr>
          </thead>
        </table>
      </div>

      <OverlayScroll className="min-h-0 flex-1" scrollClassName="cat-data-scroll">
        <table className="cat-data-table">
          <colgroup>
            <col />
            <col className="cat-col-actions" />
          </colgroup>
          <tbody>
            {groups.length === 0 ? (
              <tr>
                <td colSpan={2} className="h-[240px]!">
                  <div className="flex flex-col items-center justify-center gap-1.5 text-xs whitespace-normal text-muted-foreground/70">
                    <span className="mb-0.5 grid size-9 place-items-center rounded-full bg-muted text-muted-foreground/80">
                      <SearchIcon className="size-4.5" aria-hidden="true" />
                    </span>
                    <strong className="text-xs font-medium text-foreground/80">
                      {emptyState?.title ?? "没有匹配的数据组"}
                    </strong>
                    <span className="text-center">
                      {emptyState?.hint ?? "试试调整搜索、状态或数据来源"}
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
              <>
                {start > 0 ? (
                  <tr className="cat-data-spacer" aria-hidden="true">
                    <td colSpan={2} style={{ height: start * rowHeight }} />
                  </tr>
                ) : null}
                {shown.map((group, offset) => (
                  <DataTableRow
                    key={group.id}
                    group={group}
                    index={start + offset}
                    active={activeId === group.id}
                    tabStop={group.id === tabStopId}
                    onRowClick={onRowClick}
                    onCopyYaml={onCopyYaml}
                    onFocusRow={onFocusRow}
                    onRowKeyDown={onRowKeyDown}
                  />
                ))}
                {end < total ? (
                  <tr className="cat-data-spacer" aria-hidden="true">
                    <td
                      colSpan={2}
                      style={{ height: (total - end) * rowHeight }}
                    />
                  </tr>
                ) : null}
              </>
            )}
          </tbody>
        </table>
      </OverlayScroll>
    </div>
  )
}
