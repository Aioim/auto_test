/**
 * 测试数据页右侧常驻详情面板。
 *
 * 与用例管理页的详情面板同构：标题栏放位置与上一条/下一条，身份区放
 * group / 文件 / 操作，下面才是页签正文。详情不再是 Sheet，切换 group
 * 时列表不会被遮罩打断。
 *
 * 页签只留「引用测试 / Git」：参数值在左侧 YAML 源里就能看，概览里的
 * 说明、字段契约、来源与校验已随页签一起移除。
 */

import * as React from "react"
import { cn } from "cn"
import {
  ChevronLeftIcon,
  ChevronRightIcon,
  CopyIcon,
  FileCodeIcon,
  FileTextIcon,
} from "lucide-react"

import { GitStateBadge } from "../../git/components/git-badge"
import { buildGroupYaml } from "../lib/yaml-source"
import { secretFields } from "../lib/data-issues"
import type { DataGroup, DataSourceFilter, DetailTab } from "../types"
import {
  FormTag,
  OrphanTag,
  SecretTag,
  SourceChips,
} from "./data-badges"
import { BindingsView, GitView } from "./data-detail-sections"

const DETAIL_TABS: { key: DetailTab; label: string }[] = [
  { key: "bindings", label: "引用测试" },
  { key: "history", label: "Git" },
]

const tabId = (key: DetailTab) => `data-detail-tab-${key}`
const TABPANEL_ID = "data-detail-panel-body"

function IconButton({
  label,
  disabled = false,
  onClick,
  children,
}: {
  label: string
  disabled?: boolean
  onClick: () => void
  children: React.ReactNode
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      disabled={disabled}
      onClick={onClick}
      className="grid size-6 shrink-0 place-items-center rounded border border-border bg-background text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-35 disabled:hover:bg-background disabled:hover:text-muted-foreground"
    >
      {children}
    </button>
  )
}

function TinyCopy({
  label,
  onClick,
}: {
  label: string
  onClick: () => void
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      onClick={onClick}
      className="grid size-5 shrink-0 place-items-center rounded text-muted-foreground/60 transition-colors hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/40 focus-visible:outline-none"
    >
      <CopyIcon className="size-2.5" aria-hidden="true" />
    </button>
  )
}

export type DataDetailPanelProps = {
  group: DataGroup | null
  env: DataSourceFilter
  tab: DetailTab
  onTabChange: (tab: DetailTab) => void
  index: number
  total: number
  canPrev: boolean
  canNext: boolean
  onPrev: () => void
  onNext: () => void
  reveal: boolean
  onCopy: (text: string, message: string) => void
  /** 从「引用测试」卡片跳到用例管理里的该条用例；不传则卡片不可点。 */
  onOpenCase?: (caseId: string) => void
}

export function DataDetailPanel({
  group,
  env,
  tab,
  onTabChange,
  index,
  total,
  canPrev,
  canNext,
  onPrev,
  onNext,
  reveal,
  onCopy,
  onOpenCase,
}: DataDetailPanelProps) {
  const scrollRef = React.useRef<HTMLDivElement>(null)
  const tabRefs = React.useRef<Map<DetailTab, HTMLButtonElement>>(new Map())

  React.useEffect(() => {
    scrollRef.current?.scrollTo({ top: 0 })
  }, [group?.id, tab])

  const moveTab = (key: DetailTab, delta: number) => {
    const current = DETAIL_TABS.findIndex((entry) => entry.key === key)
    const next =
      DETAIL_TABS[(current + delta + DETAIL_TABS.length) % DETAIL_TABS.length]
    onTabChange(next.key)
    tabRefs.current.get(next.key)?.focus()
  }

  const countOf = (key: DetailTab): number | null => {
    if (!group) return null
    if (key === "bindings") return group.bindings.length
    if (key === "history") return group.git?.history.length ?? 0
    return null
  }

  return (
    <div
      className="cat-detail-panel @container flex min-h-0 flex-1 flex-col"
      aria-label="数据组详情"
    >
      <div className="pane-head">
        <span className="pane-title">数据组详情</span>
        <div
          role="group"
          aria-label="数据组导航"
          className="ml-auto flex shrink-0 items-center gap-1"
        >
          <span className="text-[10px] tabular-nums text-muted-foreground/70 @max-[160px]:hidden">
            {total > 0 ? `${index + 1} / ${total}` : "0 / 0"}
          </span>
          <IconButton
            label="上一个数据组"
            disabled={!canPrev}
            onClick={onPrev}
          >
            <ChevronLeftIcon className="size-3" aria-hidden="true" />
          </IconButton>
          <IconButton
            label="下一个数据组"
            disabled={!canNext}
            onClick={onNext}
          >
            <ChevronRightIcon className="size-3" aria-hidden="true" />
          </IconButton>
        </div>
      </div>

      {!group ? (
        <div className="flex min-h-0 flex-1 items-center justify-center px-4 text-center text-xs leading-relaxed text-muted-foreground/60">
          从数据列表中选择一个数据组，这里会显示参数、引用与 Git 详情。
        </div>
      ) : (
        <>
          <div className="flex-none border-b border-border px-3 py-2">
            <div className="flex min-w-0 flex-wrap items-center gap-1">
              {group.draft ? (
                <span className="inline-flex h-[17px] items-center rounded border border-violet-border bg-violet-soft px-1 text-[10px] font-medium text-violet">
                  草稿
                </span>
              ) : (
                <GitStateBadge state={group.git} />
              )}
              <FormTag form={group.form} />
              <SourceChips sources={group.sources} active={env} />
              {secretFields(group).length ? <SecretTag /> : null}
              {group.bindings.length ? null : <OrphanTag />}
            </div>

            <div className="mt-1.5 mb-1 flex min-w-0 items-center gap-1">
              <h3
                className="m-0 min-w-0 text-sm leading-snug font-semibold tracking-tight break-words text-foreground"
                title={`${group.file}#${group.group}`}
              >
                {group.group}
              </h3>
              <button
                type="button"
                aria-label="复制 YAML 片段"
                title={reveal ? "复制 YAML（含凭据原文）" : "复制 YAML（凭据已遮罩）"}
                onClick={() =>
                  onCopy(
                    buildGroupYaml(group, { reveal }),
                    reveal
                      ? "已复制 YAML（含凭据原文）"
                      : "已复制 YAML（凭据已遮罩）"
                  )
                }
                className="grid size-5 shrink-0 place-items-center rounded text-muted-foreground/60 transition-colors hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/40 focus-visible:outline-none"
              >
                <FileTextIcon className="size-3" aria-hidden="true" />
              </button>
            </div>

            <div className="flex min-w-0 items-center gap-1">
              <code
                className="cat-mono min-w-0 flex-1 truncate text-[10px] text-muted-foreground/70"
                title={group.id}
              >
                {group.id}
              </code>
              <TinyCopy
                label="复制 file#group"
                onClick={() => onCopy(group.id, "已复制 file#group")}
              />
            </div>

            <div className="flex min-w-0 items-center gap-1">
              <FileCodeIcon
                className="size-2.5 shrink-0 text-muted-foreground/50"
                aria-hidden="true"
              />
              <code
                className="cat-mono min-w-0 flex-1 truncate text-[10px] text-muted-foreground/50"
                title={group.path}
              >
                {group.path}
              </code>
              <TinyCopy
                label="复制文件路径"
                onClick={() => onCopy(group.path, "已复制文件路径")}
              />
            </div>
          </div>

          <div
            role="tablist"
            aria-label="数据组详情页签"
            className="flex h-8 flex-none items-center gap-px border-b border-border bg-muted/10 px-2"
          >
            {DETAIL_TABS.map((entry) => {
              const active = tab === entry.key
              const count = countOf(entry.key)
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
                  onClick={() => onTabChange(entry.key)}
                  onKeyDown={(event) => {
                    if (
                      event.key === "ArrowRight" ||
                      event.key === "ArrowLeft"
                    ) {
                      event.preventDefault()
                      moveTab(
                        entry.key,
                        event.key === "ArrowRight" ? 1 : -1
                      )
                      return
                    }
                    if (event.key === "Home" || event.key === "End") {
                      event.preventDefault()
                      const target =
                        event.key === "Home"
                          ? DETAIL_TABS[0]
                          : DETAIL_TABS[DETAIL_TABS.length - 1]
                      onTabChange(target.key)
                      tabRefs.current.get(target.key)?.focus()
                    }
                  }}
                  className={cn(
                    "relative inline-flex h-full items-center gap-1 px-2 text-[11px] whitespace-nowrap transition-colors",
                    active
                      ? "font-medium text-foreground"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                >
                  {entry.label}
                  {count !== null ? (
                    <span className="text-[10px] tabular-nums text-muted-foreground/50">
                      {count}
                    </span>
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
            className="cat-scope min-h-0 flex-1 overflow-y-auto px-3 py-2.5"
          >
            {tab === "bindings" ? (
              <BindingsView
                group={group}
                onCopy={onCopy}
                onOpenCase={onOpenCase}
              />
            ) : (
              <GitView group={group} onCopy={onCopy} />
            )}
          </div>
        </>
      )}
    </div>
  )
}
