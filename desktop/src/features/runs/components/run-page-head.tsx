/**
 * 运行中心页头与「运行账本」来源 chip。
 *
 * 页头只放标题与工具栏（tabs / 搜索 / 排序 / 重新加载）；来源目录收进侧栏的
 * chip 弹层，和用例页 / 数据页把「仓库状态」放侧栏一致。
 */

import type { ReactNode } from "react"
import { ChevronDownIcon, CircleHelpIcon } from "lucide-react"

import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { cn } from "cn"
import { formatRunTime } from "../lib/run-format"
import type { RunIndex } from "../types"

function Fact({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-3 text-xs">
      <span className="shrink-0 text-muted-foreground/70">{label}</span>
      <span className="min-w-0 truncate text-right font-medium text-foreground/90">
        {value}
      </span>
    </div>
  )
}

export function RunPageHead({ children }: { children?: ReactNode }) {
  return (
    <div className="flex min-h-[46px] flex-none flex-wrap items-center gap-x-3 gap-y-1 border-b border-border bg-background px-3.5 py-2">
      <h1 className="m-0 shrink-0 text-base leading-tight font-semibold tracking-tight">
        运行中心
      </h1>
      {children}
    </div>
  )
}

export type RunSourceChipProps = {
  index: RunIndex
  /** 侧栏里撑满宽度，弹层向右展开。 */
  compact?: boolean
  /** 正在重新加载：chip 文案切换成「更新中」。 */
  refreshing?: boolean
}

/** 侧栏「仓库」分组里的运行来源：只保留运行/用例、最近一次与账本目录。 */
export function RunSourceChip({
  index,
  compact = false,
  refreshing = false,
}: RunSourceChipProps) {
  const last = index.runs[0]
  const cases = index.runs.reduce((sum, run) => sum + run.counts.total, 0)

  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          className={cn(
            "inline-flex h-[30px] shrink-0 items-center gap-1.5 rounded-md border border-border bg-background px-2 font-mono text-xs whitespace-nowrap text-foreground/80 shadow-xs transition-colors hover:bg-muted",
            compact && "w-full min-w-0 gap-1 px-1.5"
          )}
          title="运行账本的来源"
        >
          <CircleHelpIcon
            className="size-3.5 shrink-0 text-muted-foreground"
            aria-hidden="true"
          />
          <span className="min-w-0 truncate">
            {refreshing ? "更新中…" : "运行账本"}
          </span>
          <ChevronDownIcon
            className="ml-auto size-3 shrink-0 text-muted-foreground/60"
            aria-hidden="true"
          />
        </button>
      </PopoverTrigger>
      <PopoverContent align={compact ? "start" : "end"} className="w-[320px] p-0">
        <div className="space-y-1.5 px-3 py-3">
          <Fact
            label="运行 / 用例"
            value={`${index.runs.length} / ${cases}`}
          />
          <Fact
            label="最近一次"
            value={last ? formatRunTime(last.startedAt) : "还没有运行记录"}
          />
          <Fact
            label="来源目录"
            value={
              <code className="run-mono text-[11px]" title={index.source.dir}>
                {index.source.dir}
              </code>
            }
          />
        </div>
      </PopoverContent>
    </Popover>
  )
}
