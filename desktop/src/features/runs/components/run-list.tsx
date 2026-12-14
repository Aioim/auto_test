/** 左侧运行记录列表：一行 = 一次运行，选中后右侧看详情。 */

import { CircleMinusIcon, CircleXIcon, SearchIcon } from "lucide-react"

import { Button } from "@/components/ui/button"
import { OverlayScroll } from "@/components/overlay-scroll"
import { cn } from "cn"
import { formatDuration, formatRunTime } from "../lib/run-format"
import type { Run } from "../types"
import { RunStatusIcon } from "./run-status"

export type RunListProps = {
  runs: Run[]
  totalRuns: number
  activeId: string | null
  filtered: boolean
  onSelect: (id: string) => void
  onClearFilters: () => void
}

export function RunList({
  runs,
  totalRuns,
  activeId,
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
          runs.map((run) => {
            const active = run.id === activeId
            return (
              <button
                key={run.id}
                type="button"
                aria-current={active ? "true" : undefined}
                title={run.id}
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

                <div className="mt-1 flex min-w-0 items-center gap-2 text-[11px] tabular-nums">
                  <span className="inline-flex items-center gap-0.5 text-success">
                    ✓ {run.counts.passed}
                  </span>
                  <span
                    className={cn(
                      "inline-flex items-center gap-0.5",
                      run.counts.failed > 0
                        ? "text-critical"
                        : "text-muted-foreground/50"
                    )}
                  >
                    <CircleXIcon className="size-2.5" aria-hidden="true" />
                    {run.counts.failed}
                  </span>
                  <span
                    className={cn(
                      "inline-flex items-center gap-0.5",
                      run.counts.skipped > 0
                        ? "text-warning"
                        : "text-muted-foreground/50"
                    )}
                  >
                    <CircleMinusIcon className="size-2.5" aria-hidden="true" />
                    {run.counts.skipped}
                  </span>
                  <span className="ml-auto shrink-0 text-muted-foreground/60">
                    {formatDuration(run.durationMs)}
                  </span>
                </div>
              </button>
            )
          })
        )}
      </OverlayScroll>
    </div>
  )
}
