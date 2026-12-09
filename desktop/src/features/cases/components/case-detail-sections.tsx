/**
 * 用例详情页签共用的展示件：分节标题、小标签、最近一次运行摘要。
 *
 * 概览页签移除后，这些基础件继续被数据 / 执行 / Git 页签复用。
 */

import * as React from "react"
import { ClockIcon } from "lucide-react"

import { formatDuration } from "../lib/case-health"
import type { CaseItem } from "../types"
import { OutcomeBadge } from "./case-badges"

export function SectionHead({
  title,
  note,
}: {
  title: string
  note?: React.ReactNode
}) {
  return (
    <div className="mb-1.5 flex items-center justify-between gap-2 text-xs font-semibold tracking-wide text-muted-foreground/70">
      <span>{title}</span>
      {note}
    </div>
  )
}

export function Chip({ children }: { children: React.ReactNode }) {
  return (
    <span className="inline-flex h-[18px] shrink-0 items-center rounded border border-border bg-muted/40 px-1.5 text-[10px] font-medium whitespace-nowrap text-muted-foreground">
      {children}
    </span>
  )
}

export function RunSummary({ item }: { item: CaseItem }) {
  const run = item.lastRun
  if (!run) {
    return (
      <div className="flex items-center gap-1.5 rounded-md border border-dashed border-border px-2.5 py-2 text-xs text-muted-foreground/70">
        <ClockIcon className="size-3" aria-hidden="true" />
        当前数据里没有这条用例的执行结果
      </div>
    )
  }

  return (
    <div className="rounded-md border border-border bg-background px-2.5 py-2 shadow-xs">
      <div className="flex flex-wrap items-center gap-2">
        <OutcomeBadge run={run} />
        <span className="text-xs text-muted-foreground/70 tabular-nums">
          {formatDuration(run.durationMs)}
        </span>
      </div>
      {run.message ? (
        <pre className="m-0 mt-2 max-h-32 overflow-auto rounded border border-border bg-muted/30 px-2 py-1.5 text-[11px] leading-relaxed whitespace-pre-wrap text-muted-foreground">
          {run.message}
        </pre>
      ) : null}
    </div>
  )
}
