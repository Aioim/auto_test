/**
 * 数据组导航列表：一行 = 一个 YAML group。
 *
 * 列表只负责「选中哪组数据」：group 名、参数条数、绑定与凭据标记。
 * 校验状态、Git 状态、字段契约、来源都在右侧常驻详情里看，因此表格保持单行，
 * 行尾不再重复放状态圆点（一份状态只出现一次）。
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
import { secretFields } from "../lib/data-issues"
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
  const ids = groups.map((group) => group.id)
  const tabStopId =
    focusedId && ids.includes(focusedId)
      ? focusedId
      : ids.includes(activeId ?? "")
        ? activeId
        : (ids[0] ?? null)

  const onRowKeyDown = (
    event: React.KeyboardEvent<HTMLTableRowElement>,
    id: string
  ) => {
    if ((event.target as HTMLElement).closest("button")) return

    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault()
      const nodes = Array.from(
        event.currentTarget.parentElement?.querySelectorAll<HTMLTableRowElement>(
          "tr[data-group-id]"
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
    <div className="cat-data-list flex min-h-0 flex-1 flex-col">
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
              groups.map((group, index) => {
                const masked = secretFields(group).length > 0
                const binding = group.bindings[0]
                const isActive = activeId === group.id
                return (
                  <tr
                    key={group.id}
                    data-group-id={group.id}
                    tabIndex={group.id === tabStopId ? 0 : -1}
                    aria-current={isActive ? "true" : undefined}
                    onFocus={() => setFocusedId(group.id)}
                    onClick={(event) => {
                      if ((event.target as HTMLElement).closest("button")) return
                      onRowClick(group.id)
                    }}
                    onKeyDown={(event) => onRowKeyDown(event, group.id)}
                    className={cn(
                      "group",
                      index % 2 === 1 && "cat-data-row-alt",
                      isActive && "cat-data-row-selected"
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
                          title={`${group.rows.length} 条参数`}
                        >
                          {group.rows.length} 行
                        </span>
                        {binding ? (
                          <span
                            role="img"
                            aria-label={`${group.bindings.length} 处测试引用`}
                            title={`${binding.testFile}::${binding.className}::${binding.testName}`}
                            className="inline-flex shrink-0"
                          >
                            <LinkIcon
                              className="size-3 text-info"
                              aria-hidden="true"
                            />
                          </span>
                        ) : (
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
                        )}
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
            )}
        </tbody>
        </table>
      </OverlayScroll>
    </div>
  )
}
