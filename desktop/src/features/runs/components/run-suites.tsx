/** 运行详情「套件」：按套件聚合的用例数、通过 / 跳过、通过率与墙钟耗时。 */

import * as React from "react"
import { ChevronRightIcon } from "lucide-react"

import { OverlayScroll } from "@/components/overlay-scroll"
import { cn } from "cn"
import { formatDuration, formatPassRate } from "../lib/run-format"
import type { Run, RunSuite } from "../types"

export type RunSuitesProps = {
  run: Run
  suites: RunSuite[]
  activeSuite: string | null
  onOpenSuite: (name: string) => void
}

export function RunSuites({
  run,
  suites,
  activeSuite,
  onOpenSuite,
}: RunSuitesProps) {
  const [sort, setSort] = React.useState<"count" | "duration" | "name">("count")
  const ordered = React.useMemo(() => {
    const list = [...suites]
    if (sort === "duration") {
      list.sort((left, right) => right.durationMs - left.durationMs)
    } else if (sort === "name") {
      list.sort((left, right) => left.name.localeCompare(right.name, "zh-CN"))
    } else {
      list.sort((left, right) => right.total - left.total || left.name.localeCompare(right.name))
    }
    return list
  }, [suites, sort])

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex flex-none flex-wrap items-center gap-2 border-b border-border px-3 py-2 text-[11px] text-muted-foreground/70">
        <span>
          共 <b className="font-medium text-foreground/80">{suites.length}</b> 个套件 ·{" "}
          {run.counts.total} 条用例
        </span>
        <span className="text-muted-foreground/40">·</span>
        <span>套件耗时是该文件内用例耗时之和</span>
        <div className="ml-auto flex items-center gap-0.5 rounded-md border border-border bg-muted/40 p-0.5">
          {(
            [
              ["count", "用例数"],
              ["duration", "耗时"],
              ["name", "名称"],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              aria-pressed={sort === key}
              onClick={() => setSort(key)}
              className={cn(
                "h-[22px] rounded-[5px] px-1.5 text-[11px] transition-colors",
                sort === key
                  ? "bg-background font-semibold text-foreground shadow-xs"
                  : "text-muted-foreground hover:text-foreground"
              )}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      <OverlayScroll className="min-h-0 flex-1" scrollClassName="run-suite-scroll">
        <table className="run-suite-table">
          <colgroup>
            <col />
            <col className="run-col-suite-total" />
            <col className="run-col-suite-pass" />
            <col className="run-col-suite-skip" />
            <col className="run-col-suite-rate" />
            <col className="run-col-suite-duration" />
            <col className="run-col-expand" />
          </colgroup>
          <thead>
            <tr>
              <th>套件</th>
              <th className="text-right">用例</th>
              <th className="text-right">通过</th>
              <th className="text-right">跳过</th>
              <th>通过率</th>
              <th className="text-right">耗时</th>
              <th>
                <span className="sr-only">查看用例</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {ordered.map((suite) => {
              const rate = suite.total
                ? (suite.passed / suite.total) * 100
                : 0
              return (
                <tr
                  key={suite.name}
                  tabIndex={0}
                  aria-current={suite.name === activeSuite ? "true" : undefined}
                  onClick={() => onOpenSuite(suite.name)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault()
                      onOpenSuite(suite.name)
                    }
                  }}
                  className={cn(
                    "run-suite-tr",
                    suite.name === activeSuite && "run-suite-tr--active"
                  )}
                  title="查看该套件下的用例"
                >
                  <td>
                    <span className="run-mono run-suite-name">{suite.name}</span>
                  </td>
                  <td className="text-right tabular-nums">{suite.total}</td>
                  <td className="text-right tabular-nums text-success">
                    {suite.passed}
                  </td>
                  <td
                    className={cn(
                      "text-right tabular-nums",
                      suite.skipped ? "text-warning" : "text-muted-foreground/40"
                    )}
                  >
                    {suite.skipped}
                  </td>
                  <td>
                    <div className="flex items-center gap-1.5">
                      <span className="run-mini-track" aria-hidden="true">
                        <span
                          className="run-mini-fill"
                          style={{ width: `${rate}%` }}
                        />
                        <span
                          className="run-mini-skip"
                          style={{
                            width: `${
                              suite.total
                                ? (suite.skipped / suite.total) * 100
                                : 0
                            }%`,
                          }}
                        />
                      </span>
                      <span className="w-12 text-right text-[11px] tabular-nums text-muted-foreground/70">
                        {formatPassRate(rate)}%
                      </span>
                    </div>
                  </td>
                  <td className="text-right tabular-nums">
                    {formatDuration(suite.durationMs)}
                  </td>
                  <td>
                    <span className="grid size-5 place-items-center text-muted-foreground/40">
                      <ChevronRightIcon className="size-3.5" aria-hidden="true" />
                    </span>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </OverlayScroll>
    </div>
  )
}
