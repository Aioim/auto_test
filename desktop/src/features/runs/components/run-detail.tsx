/** 运行详情外壳：状态头、关键数字与三个页签（用例 / 套件 / 日志）。 */

import * as React from "react"
import { toast } from "sonner"
import { SquareIcon } from "lucide-react"

import { Button } from "@/components/ui/button"
import { cn } from "cn"
import { cancelRun } from "@/features/workspace/client"
import type { CaseFilters } from "../lib/run-filters"
import { formatDateTime, formatDuration, formatPassRate } from "../lib/run-format"
import type { Run } from "../types"
import { RunCases } from "./run-cases"
import { RunLog } from "./run-log"
import { RunStatusChip, RunStatusIcon } from "./run-status"
import { RunSuites } from "./run-suites"

export type RunDetailTab = "cases" | "suites" | "log"

const TAB_LABEL: Record<RunDetailTab, string> = {
  cases: "用例",
  suites: "套件",
  log: "日志",
}

function Stat({
  label,
  value,
  tone,
}: {
  label: string
  value: React.ReactNode
  tone?: "ok" | "bad" | "warn" | "muted"
}) {
  return (
    <div className="run-stat">
      <span className="run-stat-label">{label}</span>
      <span
        className={cn(
          "run-stat-value",
          tone === "ok" && "text-success",
          tone === "bad" && "text-critical",
          tone === "warn" && "text-warning",
          tone === "muted" && "text-muted-foreground/60"
        )}
      >
        {value}
      </span>
    </div>
  )
}

export type RunDetailProps = {
  run: Run
  tab: RunDetailTab
  onTabChange: (tab: RunDetailTab) => void
  caseFilters: CaseFilters
  onCaseFiltersChange: (patch: Partial<CaseFilters>) => void
  caseSearchRef: React.RefObject<HTMLInputElement | null>
  onCopy: (text: string, message: string) => void
}

export function RunDetail({
  run,
  tab,
  onTabChange,
  caseFilters,
  onCaseFiltersChange,
  caseSearchRef,
  onCopy,
}: RunDetailProps) {
  const total = run.counts.total || 1
  const [canceling, setCanceling] = React.useState(false)

  const cancel = async () => {
    if (canceling) return
    setCanceling(true)
    try {
      await cancelRun(run.id)
      toast.success("已请求取消运行")
    } catch (error: unknown) {
      toast.error(error instanceof Error ? error.message : "取消失败")
    } finally {
      setCanceling(false)
    }
  }

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col bg-background">
      <header className="run-detail-head">
        <div className="flex min-w-0 flex-wrap items-start gap-x-3 gap-y-2">
          <RunStatusIcon status={run.status} className="mt-0.5 size-5" />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="run-detail-title" title={run.id}>
                {run.label}
              </h2>
              <RunStatusChip run={run} />
            </div>
            <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-muted-foreground/70">
              <span>{formatDateTime(run.startedAt)}</span>
              <span className="text-muted-foreground/35">·</span>
              <span>第 {run.index} 次运行</span>
              {run.env ? (
                <>
                  <span className="text-muted-foreground/35">·</span>
                  <span>环境 {run.env}</span>
                </>
              ) : null}
              {run.git ? (
                <>
                  <span className="text-muted-foreground/35">·</span>
                  <span>
                    Git {run.git.commit ?? run.git.branch ?? "已记录"}
                  </span>
                </>
              ) : null}
            </div>
          </div>

          {run.status === "running" ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-[28px] shrink-0 gap-1 px-2 text-xs"
              disabled={canceling}
              onClick={() => void cancel()}
            >
              <SquareIcon className="size-3" aria-hidden="true" />
              {canceling ? "取消中…" : "取消"}
            </Button>
          ) : null}
        </div>

        <div className="run-stat-strip">
          <Stat label="用例" value={run.counts.total} />
          <Stat label="通过" value={run.counts.passed} tone="ok" />
          <Stat
            label="失败"
            value={run.counts.failed}
            tone={run.counts.failed > 0 ? "bad" : "muted"}
          />
          <Stat
            label="跳过"
            value={run.counts.skipped}
            tone={run.counts.skipped > 0 ? "warn" : "muted"}
          />
          {run.counts.unknown > 0 ? (
            <Stat label="未知" value={run.counts.unknown} tone="warn" />
          ) : null}
          <Stat label="通过率" value={`${formatPassRate(run.passRate)}%`} />
          <Stat label="耗时" value={formatDuration(run.durationMs)} />
          <div className="run-stat-bar" aria-hidden="true">
            <span
              className="run-stat-bar-pass"
              style={{ width: `${(run.counts.passed / total) * 100}%` }}
            />
            <span
              className="run-stat-bar-fail"
              style={{ width: `${(run.counts.failed / total) * 100}%` }}
            />
            <span
              className="run-stat-bar-skip"
              style={{ width: `${(run.counts.skipped / total) * 100}%` }}
            />
          </div>
        </div>
      </header>

      <div className="run-detail-tabs" role="tablist" aria-label="运行详情">
        {(Object.keys(TAB_LABEL) as RunDetailTab[]).map((key) => {
          const active = tab === key
          const count =
            key === "cases"
              ? run.counts.total
              : key === "suites"
                ? run.suites.length
                : null
          return (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => onTabChange(key)}
              className={cn("run-detail-tab", active && "run-detail-tab--active")}
            >
              {TAB_LABEL[key]}
              {count === null ? null : (
                <span className="tabular-nums opacity-60">{count}</span>
              )}
            </button>
          )
        })}
      </div>

      {tab === "cases" ? (
        <RunCases
          key={run.id}
          run={run}
          filters={caseFilters}
          onFiltersChange={onCaseFiltersChange}
          onCopy={onCopy}
          searchRef={caseSearchRef}
        />
      ) : null}

      {tab === "suites" ? (
        <RunSuites
          run={run}
          suites={run.suites}
          activeSuite={caseFilters.suite}
          onOpenSuite={(name) => {
            onCaseFiltersChange({ suite: name, tab: "all", q: "" })
            onTabChange("cases")
          }}
        />
      ) : null}

      {tab === "log" ? <RunLog key={run.id} run={run} onCopy={onCopy} /> : null}
    </div>
  )
}
