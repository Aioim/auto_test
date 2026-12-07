/**
 * 右侧常驻区域由两块独立区域组成，左右并排：
 * - 用例导航列表：负责选中切换，标题区不再单独占用一行；
 * - CaseDetailPanel：当前用例的身份与数据 / 执行 / Git 页签。
 *
 * 详情只在这里渲染：不再有弹窗/抽屉模式，所以面板必须自带身份信息、
 * 页签与操作按钮，切换用例时不打断列表。上一条/下一条与位置计数跟详情
 * 共用同一行标题，列表因此能多显示一行内容。
 *
 * 去重约定：头部只放「一眼可见的身份 + 状态摘要」，页签放完整事实；
 * 同一个结论（执行结果、数据绑定、Git 状态）不在两处各写一份。
 */

import * as React from "react"
import {
  ChevronLeftIcon,
  ChevronRightIcon,
  CopyIcon,
  SquareTerminalIcon,
} from "lucide-react"

import { cn } from "cn"

import { nodeidCommand } from "../lib/case-command"
import { SUITE_LABEL } from "../data/case-labels"
import { GitStateBadge } from "../../git/components/git-badge"
import type { CaseItem, DetailTab } from "../types"
import { AssetBadge, OutcomeBadge } from "./case-badges"
import { DataTab, HistoryView, RunTab } from "./case-detail-tabs"

const DETAIL_TABS: { key: DetailTab; label: string }[] = [
  { key: "data", label: "数据" },
  { key: "run", label: "执行" },
  { key: "history", label: "Git" },
]

const tabId = (key: DetailTab) => `case-detail-tab-${key}`
const TABPANEL_ID = "case-detail-panel-body"

export type CaseDetailPanelProps = {
  item: CaseItem | null
  index: number
  total: number
  canPrev: boolean
  canNext: boolean
  onPrev: () => void
  onNext: () => void
  onOpenData: (file: string, group: string) => void
  onCopy: (text: string, message: string) => void
  snapshotAt: string
}

export function CaseDetailPanel({
  item,
  index,
  total,
  canPrev,
  canNext,
  onPrev,
  onNext,
  onOpenData,
  onCopy,
  snapshotAt,
}: CaseDetailPanelProps) {
  const scrollRef = React.useRef<HTMLDivElement>(null)
  const tabRefs = React.useRef<Map<DetailTab, HTMLButtonElement>>(new Map())
  const [tab, setTab] = React.useState<DetailTab>("run")

  React.useEffect(() => {
    scrollRef.current?.scrollTo({ top: 0 })
  }, [item?.id, tab])

  const moveTab = (key: DetailTab, delta: number) => {
    const current = DETAIL_TABS.findIndex((entry) => entry.key === key)
    const next =
      DETAIL_TABS[(current + delta + DETAIL_TABS.length) % DETAIL_TABS.length]
    setTab(next.key)
    tabRefs.current.get(next.key)?.focus()
  }

  return (
    <div
      className="case-detail-panel @container flex min-h-0 flex-1 flex-col"
      aria-label="用例详情"
    >
      <div className="pane-head">
        <span className="pane-title">用例详情</span>
        <div
          role="group"
          aria-label="用例导航"
          className="ml-auto flex shrink-0 items-center gap-1"
        >
          <span className="text-[10px] tabular-nums text-muted-foreground/70 @max-[160px]:hidden">
            {total > 0 ? `${index + 1} / ${total}` : "0 / 0"}
          </span>
          <button
            type="button"
            aria-label="上一条用例"
            title="上一条用例（在筛选结果内切换）"
            disabled={!canPrev}
            onClick={onPrev}
            className="grid size-6 place-items-center rounded text-muted-foreground/70 transition-colors hover:bg-muted hover:text-foreground disabled:opacity-35 disabled:hover:bg-transparent disabled:hover:text-muted-foreground/70"
          >
            <ChevronLeftIcon className="size-3" aria-hidden="true" />
          </button>
          <button
            type="button"
            aria-label="下一条用例"
            title="下一条用例（在筛选结果内切换）"
            disabled={!canNext}
            onClick={onNext}
            className="grid size-6 place-items-center rounded text-muted-foreground/70 transition-colors hover:bg-muted hover:text-foreground disabled:opacity-35 disabled:hover:bg-transparent disabled:hover:text-muted-foreground/70"
          >
            <ChevronRightIcon className="size-3" aria-hidden="true" />
          </button>
        </div>
      </div>

      {!item ? (
        <div className="flex min-h-0 flex-1 items-center justify-center px-4 text-center text-xs leading-relaxed text-muted-foreground/60">
          从用例导航中选择一条用例，这里会显示数据与执行详情。
        </div>
      ) : (
        <>
          <div className="flex-none border-b border-border px-3 py-2">
            <div className="flex min-w-0 flex-wrap items-center gap-1">
              <span className="inline-flex h-[18px] items-center rounded border border-border bg-muted/50 px-1.5 text-[10px] font-medium text-muted-foreground">
                {SUITE_LABEL[item.suite]}
              </span>
              <AssetBadge kind={item.asset} />
              <GitStateBadge state={item.git} />
              {item.lastRun ? <OutcomeBadge run={item.lastRun} /> : null}
            </div>

            <div className="mt-1.5 mb-1 flex min-w-0 items-center gap-1">
              <h3
                className="m-0 min-w-0 text-sm leading-snug font-semibold tracking-tight break-words text-foreground"
                title={item.title}
              >
                {item.displayTitle}
              </h3>
              <button
                type="button"
                aria-label="复制运行命令"
                title="复制运行命令"
                onClick={() => onCopy(nodeidCommand(item), "已复制运行命令")}
                className="grid size-6 shrink-0 place-items-center rounded text-muted-foreground/60 transition-colors hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/40 focus-visible:outline-none"
              >
                <SquareTerminalIcon className="size-3" aria-hidden="true" />
              </button>
            </div>

            <div className="flex min-w-0 items-center gap-1">
              <code
                className="case-sheet-monospace min-w-0 flex-1 truncate text-[10px] text-muted-foreground/70"
                title={item.id}
              >
                {item.id}
              </code>
              <button
                type="button"
                aria-label="复制 nodeid"
                title="复制 nodeid"
                onClick={() => onCopy(item.id, "已复制 nodeid")}
                className="grid size-5 shrink-0 place-items-center rounded text-muted-foreground/60 hover:bg-muted hover:text-foreground"
              >
                <CopyIcon className="size-2.5" aria-hidden="true" />
              </button>
            </div>
          </div>

          <div
            role="tablist"
            aria-label="用例详情页签"
            className="flex h-8 flex-none items-center gap-px border-b border-border bg-muted/10 px-2"
          >
            {DETAIL_TABS.map((entry) => {
              const active = tab === entry.key
              return (
                <button
                  key={entry.key}
                  ref={(node) => {
                    if (node) tabRefs.current.set(entry.key, node)
                    else tabRefs.current.delete(entry.key)
                  }}
                  id={tabId(entry.key)}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  aria-controls={TABPANEL_ID}
                  tabIndex={active ? 0 : -1}
                  onClick={() => setTab(entry.key)}
                  onKeyDown={(event) => {
                    if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
                      event.preventDefault()
                      moveTab(entry.key, event.key === "ArrowRight" ? 1 : -1)
                      return
                    }
                    if (event.key === "Home" || event.key === "End") {
                      event.preventDefault()
                      const target =
                        event.key === "Home"
                          ? DETAIL_TABS[0]
                          : DETAIL_TABS[DETAIL_TABS.length - 1]
                      setTab(target.key)
                      tabRefs.current.get(target.key)?.focus()
                    }
                  }}
                  className={cn(
                    "relative inline-flex h-full items-center px-2 text-[11px] whitespace-nowrap transition-colors",
                    active
                      ? "font-medium text-foreground"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                >
                  {entry.label}
                  {entry.key === "data" && item.data ? (
                    <span
                      className="ml-1 size-1 rounded-full bg-violet"
                      aria-hidden="true"
                    />
                  ) : null}
                  {active ? (
                    <span className="absolute right-2 bottom-0 left-2 h-0.5 rounded-t bg-foreground" />
                  ) : null}
                </button>
              )
            })}
          </div>

          <div
            ref={scrollRef}
            id={TABPANEL_ID}
            role="tabpanel"
            aria-labelledby={tabId(tab)}
            tabIndex={-1}
            className="min-h-0 flex-1 overflow-y-auto px-3 py-2.5"
          >
            {tab === "data" ? (
              <DataTab item={item} onOpenData={onOpenData} />
            ) : tab === "run" ? (
              <RunTab item={item} snapshotAt={snapshotAt} />
            ) : (
              <HistoryView item={item} onCopy={onCopy} />
            )}
          </div>
        </>
      )}
    </div>
  )
}
