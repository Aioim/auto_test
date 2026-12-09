/**
 * 运行中心页头与「运行记录」来源 chip。
 *
 * 页头只放标题与工具栏（tabs / 搜索 / 排序 / 重新加载）；来源、聚合规则与
 * 缺失字段说明收进侧栏的 chip 弹层，和用例页 / 数据页把「仓库状态」放侧栏一致。
 */

import type { ReactNode } from "react"
import {
  ChevronDownIcon,
  CircleHelpIcon,
  ListChecksIcon,
} from "lucide-react"

import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { cn } from "cn"
import { formatDateTime, formatRunTime } from "../lib/run-format"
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
      <h1 className="m-0 shrink-0 text-[18px] leading-tight font-semibold tracking-tight">
        运行中心
      </h1>
      <span className="hidden shrink-0 items-center gap-1 text-[11px] text-muted-foreground/70 xl:inline-flex">
        <ListChecksIcon className="size-3" aria-hidden="true" />
        Allure 产物 · 只读
      </span>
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

/** 侧栏「仓库」分组里的运行来源：聚合规则、时间范围与缺失字段都在这一个弹层里。 */
export function RunSourceChip({
  index,
  compact = false,
  refreshing = false,
}: RunSourceChipProps) {
  const last = index.runs[0]
  const cases = index.runs.reduce((sum, run) => sum + run.totals.total, 0)

  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          className={cn(
            "inline-flex h-[30px] shrink-0 items-center gap-1.5 rounded-md border border-border bg-background px-2 font-mono text-xs whitespace-nowrap text-foreground/80 shadow-xs transition-colors hover:bg-muted",
            compact && "w-full min-w-0 gap-1 px-1.5"
          )}
          title="运行记录的来源与聚合规则"
        >
          <CircleHelpIcon
            className="size-3.5 shrink-0 text-muted-foreground"
            aria-hidden="true"
          />
          <span className="min-w-0 truncate">
            {refreshing
              ? "更新中…"
              : `运行记录 · ${index.runs.length} 次`}
          </span>
          <ChevronDownIcon
            className="ml-auto size-3 shrink-0 text-muted-foreground/60"
            aria-hidden="true"
          />
        </button>
      </PopoverTrigger>
      <PopoverContent align={compact ? "start" : "end"} className="w-[352px] p-0">
        <div className="space-y-1.5 px-3 pt-3 pb-2">
          <Fact
            label="运行 / 用例"
            value={`${index.runs.length} / ${cases}`}
          />
          <Fact
            label="最近一次"
            value={last ? formatRunTime(last.startedAt) : "还没有运行记录"}
          />
          <Fact
            label="结果文件"
            value={`${index.source.resultFiles} result · ${index.source.containerFiles} container`}
          />
          <Fact
            label="聚合规则"
            value={`间隔 > ${Math.round(index.source.gapSeconds / 60)} 分钟算新运行`}
          />
          <Fact
            label="来源目录"
            value={<code className="run-mono text-[11px]">{index.source.dir}</code>}
          />
          <Fact
            label="导出时 HEAD"
            value={
              index.repo.commit
                ? `${index.repo.commit}${index.repo.branch ? ` · ${index.repo.branch}` : ""}`
                : "Git 不可用"
            }
          />
          <Fact
            label="生成时间"
            value={formatDateTime(index.generatedAt)}
          />
        </div>
        <div className="border-t border-border px-3 py-2">
          <div className="mb-1 text-xs font-medium text-muted-foreground/80">
            口径说明
          </div>
          <ul className="m-0 list-disc space-y-1 pl-4 text-[11px] leading-relaxed text-muted-foreground/70">
            {index.notes.slice(0, 3).map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
          <p className="mt-2 mb-0 text-[11px] leading-relaxed text-muted-foreground/60">
            运行记录由 autotest-core 聚合 Allure 结果得到；文件监听会在结果目录
            变化时自动更新，页面不执行用例、不修改产物。
          </p>
        </div>
      </PopoverContent>
    </Popover>
  )
}
