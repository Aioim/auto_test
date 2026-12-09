/** 运行 / 用例状态图标与徽标：列表、详情、侧栏共用同一套语义色。 */

import {
  CircleCheckIcon,
  CircleHelpIcon,
  CircleMinusIcon,
  CircleSlashIcon,
  CircleXIcon,
  LoaderCircleIcon,
} from "lucide-react"

import { cn } from "cn"
import { caseTone, CASE_STATUS_LABEL, RUN_STATUS_LABEL, type Tone } from "../lib/run-format"
import type { Run, RunCaseStatus, RunStatus } from "../types"

const TONE_TEXT: Record<Tone, string> = {
  ok: "text-success",
  bad: "text-critical",
  warn: "text-warning",
  info: "text-info",
  muted: "text-muted-foreground",
}

const TONE_CHIP: Record<Tone, string> = {
  ok: "border-success-border bg-success-soft text-success",
  bad: "border-critical-border bg-critical-soft text-critical",
  warn: "border-warning-border bg-warning-soft text-warning",
  info: "border-info-border bg-info-soft text-info",
  muted: "border-border bg-muted text-muted-foreground",
}

export function RunStatusIcon({
  status,
  className,
}: {
  status: RunStatus
  className?: string
}) {
  const shared = cn("size-4 shrink-0", className)
  if (status === "passed") {
    return <CircleCheckIcon className={cn(shared, TONE_TEXT.ok)} aria-hidden="true" />
  }
  if (status === "failed") {
    return <CircleXIcon className={cn(shared, TONE_TEXT.bad)} aria-hidden="true" />
  }
  if (status === "running") {
    return (
      <LoaderCircleIcon
        className={cn(shared, TONE_TEXT.info, "animate-spin")}
        aria-hidden="true"
      />
    )
  }
  if (status === "canceled") {
    return <CircleMinusIcon className={cn(shared, TONE_TEXT.muted)} aria-hidden="true" />
  }
  return <CircleHelpIcon className={cn(shared, TONE_TEXT.muted)} aria-hidden="true" />
}

export function CaseStatusIcon({
  status,
  className,
}: {
  status: RunCaseStatus
  className?: string
}) {
  const shared = cn("size-3.5 shrink-0", className)
  const tone = TONE_TEXT[caseTone(status)]
  if (status === "passed") {
    return <CircleCheckIcon className={cn(shared, tone)} aria-hidden="true" />
  }
  if (status === "failed" || status === "broken") {
    return <CircleXIcon className={cn(shared, tone)} aria-hidden="true" />
  }
  if (status === "skipped") {
    return <CircleSlashIcon className={cn(shared, tone)} aria-hidden="true" />
  }
  return <CircleHelpIcon className={cn(shared, tone)} aria-hidden="true" />
}

export function RunStatusChip({
  run,
  className,
}: {
  run: Run
  className?: string
}) {
  const tone = run.status === "failed" || run.totals.failed > 0 ? "bad" : run.status === "passed" ? "ok" : run.status === "running" ? "info" : "muted"
  return (
    <span
      className={cn(
        "inline-flex h-[20px] shrink-0 items-center gap-1 rounded-full border px-1.5 text-[11px] leading-none font-medium whitespace-nowrap",
        TONE_CHIP[tone],
        className
      )}
    >
      <RunStatusIcon status={run.status} className="size-3" />
      {RUN_STATUS_LABEL[run.status]}
      {run.totals.skipped > 0 && run.status === "passed"
        ? ` · ${run.totals.skipped} 跳过`
        : ""}
    </span>
  )
}

export function CaseStatusChip({ status }: { status: RunCaseStatus }) {
  return (
    <span
      className={cn(
        "inline-flex h-[18px] shrink-0 items-center rounded border px-1 text-[10px] leading-none font-medium",
        TONE_CHIP[caseTone(status)]
      )}
    >
      {CASE_STATUS_LABEL[status]}
    </span>
  )
}
