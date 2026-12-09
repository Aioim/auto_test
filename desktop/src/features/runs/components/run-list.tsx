/** 左侧运行记录列表：一行 = 一次运行，选中后右侧看详情。 */

import { CircleMinusIcon, CircleXIcon, SearchIcon } from "lucide-react"

import { Button } from "@/components/ui/button"
import { OverlayScroll } from "@/components/overlay-scroll"
import { cn } from "cn"
import {
  formatDuration,
  formatRunTime,
  RUN_STATUS_LABEL,
} from "../lib/run-format"
import type { Run, RunIndexSource } from "../types"
import { RunStatusIcon } from "./run-status"

function segmentWidth(count: number, total: number): string {
  if (!total) return "0%"
  return `${Math.max(0, (count / total) * 100)}%`
}

export type RunListProps = {
  runs: Run[]
  totalRuns: number
  activeId: string | null
  source: RunIndexSource
  filtered: boolean
  onSelect: (id: string) => void
  onClearFilters: () => void
}

export function RunList({
  runs,
  totalRuns,
  activeId,
  source,
  filtered,
  onSelect,
  onClearFilters,
}: RunListProps) {
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="pane-head">
        <span className="pane-title">运行记录</span>
        <span className="ml-auto text-[11px] tabular-nums text-muted-foreground/70">
          {filtered ? `${runs.length} / ${totalRuns}` : totalRuns} 次
        </span>
      </div>

      <OverlayScroll className="min-h-0 flex-1" scrollClassName="run-list-scroll">
        {runs.length === 0 ? (
          <div className="flex h-[240px] flex-col items-center justify-center gap-1.5 px-6 text-center text-xs text-muted-foreground/70">
            <span className="mb-0.5 grid size-9 place-items-center rounded-full bg-muted text-muted-foreground/80">
              <SearchIcon className="size-4" aria-hidden="true" />
            </span>
            <strong className="text-xs font-medium text-foreground/80">
              没有匹配的运行
            </strong>
            <span>试试清除状态或搜索条件</span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="mt-1 h-7 text-xs"
              onClick={onClearFilters}
            >
              清除筛选
            </Button>
          </div>
        ) : (
          <>
            {runs.map((run) => {
              const active = run.id === activeId
              return (
                <button
                  key={run.id}
                  type="button"
                  aria-current={active ? "true" : undefined}
                  onClick={() => onSelect(run.id)}
                  className={cn("run-card", active && "run-card--active")}
                >
                  <div className="flex min-w-0 items-center gap-1.5">
                    <RunStatusIcon status={run.status} />
                    <span className="run-card-label">{run.label}</span>
                    <span className="ml-auto shrink-0 text-[11px] tabular-nums text-muted-foreground/70">
                      {formatRunTime(run.startedAt)}
                    </span>
                  </div>

                  <div className="mt-1 flex min-w-0 items-center gap-1.5 text-[11px] text-muted-foreground/70">
                    <span className="run-mono min-w-0 truncate">{run.id}</span>
                    <span className="shrink-0 tabular-nums">
                      {formatDuration(run.durationMs)}
                    </span>
                  </div>

                  <div className="mt-1.5 flex min-w-0 items-center gap-2 text-[11px] tabular-nums">
                    <span className="inline-flex items-center gap-0.5 text-success">
                      ✓ {run.totals.passed}
                    </span>
                    <span
                      className={cn(
                        "inline-flex items-center gap-0.5",
                        run.totals.failed > 0
                          ? "text-critical"
                          : "text-muted-foreground/50"
                      )}
                    >
                      <CircleXIcon className="size-2.5" aria-hidden="true" />
                      {run.totals.failed}
                    </span>
                    <span
                      className={cn(
                        "inline-flex items-center gap-0.5",
                        run.totals.skipped > 0
                          ? "text-warning"
                          : "text-muted-foreground/50"
                      )}
                    >
                      <CircleMinusIcon className="size-2.5" aria-hidden="true" />
                      {run.totals.skipped}
                    </span>
                    <span className="ml-auto shrink-0 text-muted-foreground/50">
                      第 {run.index} 次 · {RUN_STATUS_LABEL[run.status]}
                    </span>
                  </div>

                  <div
                    className="run-card-bar"
                    role="img"
                    aria-label={`${run.totals.passed} 通过 / ${run.totals.failed} 失败 / ${run.totals.skipped} 跳过`}
                  >
                    <span
                      className="run-card-bar-pass"
                      style={{ width: segmentWidth(run.totals.passed, run.totals.total) }}
                    />
                    <span
                      className="run-card-bar-fail"
                      style={{ width: segmentWidth(run.totals.failed, run.totals.total) }}
                    />
                    <span
                      className="run-card-bar-skip"
                      style={{ width: segmentWidth(run.totals.skipped, run.totals.total) }}
                    />
                  </div>
                </button>
              )
            })}
            {!filtered && totalRuns <= 3 ? (
              <div className="run-list-hint">
                <p>更早的运行会按开始时间排在这里。</p>
                <p>
                  只保留最近 {source.maxRuns} 次；相邻结果间隔超过{" "}
                  {Math.round(source.gapSeconds / 60)} 分钟算新运行。
                </p>
              </div>
            ) : null}
          </>
        )}
      </OverlayScroll>

      <div className="flex h-8 flex-none items-center gap-2 border-t border-border bg-muted/20 px-3 text-[11px] text-muted-foreground/70">
        <span className="min-w-0 truncate">
          来源 ·{" "}
          <code className="run-mono text-[10px] text-foreground/70">
            {source.dir}
          </code>
        </span>
        <span className="ml-auto shrink-0 tabular-nums">
          {source.resultFiles} 个结果
        </span>
      </div>
    </div>
  )
}
