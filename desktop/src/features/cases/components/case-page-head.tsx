/**
 * 页头：标题与工具栏同一行。
 *
 * Git 分支 / 未提交计数与“索引快照”不再是页头的一部分，已经搬到左侧导航底部
 * （见 `AppSidebar` 的“仓库”分组）：它们描述的是仓库与索引的现状，不属于
 * 当前页面的操作。页头因此只留身份（标题）与工具栏（tabs / 搜索 / 筛选 / 排序）。
 *
 * 没有分支切换/导入/新建：这些入口都需要写 Git 或写文件，当前没有 sidecar，
 * 留着只能变成 toast。
 */

import * as React from "react"
import {
  ChevronDownIcon,
  ClipboardCopyIcon,
  GitCommitIcon,
} from "lucide-react"

import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { cn } from "cn"
import { GIT_REPO, formatGitDate } from "../../git/lib/git-assets"
import type { CaseIndexMeta } from "../types"

function Fact({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-3 text-xs">
      <span className="text-muted-foreground/70">{label}</span>
      <span className="truncate font-medium text-foreground/90">{value}</span>
    </div>
  )
}

export type CasePageHeadProps = {
  /** 工具栏：tabs、搜索、筛选、排序，直接排在同一行的右侧。 */
  children?: React.ReactNode
}

export function CasePageHead({ children }: CasePageHeadProps) {
  return (
    <div className="flex min-h-[46px] flex-none flex-wrap items-center gap-x-3 gap-y-1 border-b border-border bg-background px-3.5 py-2">
      <h1 className="m-0 shrink-0 text-base leading-tight font-semibold tracking-tight">
        用例管理
      </h1>
      {children}
    </div>
  )
}

export type CaseSnapshotChipProps = {
  meta: CaseIndexMeta
  onCopy: (text: string, message: string) => void
  /** 左侧导航里撑满宽度、弹层向右展开。 */
  compact?: boolean
  /** 正在重新加载：chip 文案切成「更新中」。 */
  refreshing?: boolean
}

/** 索引快照 chip：数据从哪来、怎么刷新。侧栏“仓库”分组使用。 */
export function CaseSnapshotChip({
  meta,
  onCopy,
  compact = false,
  refreshing = false,
}: CaseSnapshotChipProps) {
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          className={cn(
            "inline-flex h-[30px] shrink-0 items-center gap-1.5 rounded-md border border-border bg-background px-2 font-mono text-xs whitespace-nowrap text-foreground/80 shadow-xs transition-colors hover:bg-muted",
            compact && "w-full min-w-0 gap-1 px-1.5"
          )}
          title="索引来源与重新生成方式"
        >
          <GitCommitIcon
            className="size-3.5 shrink-0 text-muted-foreground"
            aria-hidden="true"
          />
          <span className="min-w-0 truncate">
            {refreshing ? "更新中…" : "用例索引 · v2"}
          </span>
          <ChevronDownIcon
            className="ml-auto size-3 shrink-0 text-muted-foreground/60"
            aria-hidden="true"
          />
        </button>
      </PopoverTrigger>
      <PopoverContent align={compact ? "start" : "end"} className="w-[336px] p-0">
        <div className="space-y-1.5 px-3 pt-3 pb-2">
          <Fact
            label="实例 / 文件"
            value={`${meta.caseCount} / ${meta.fileCount}`}
          />
          <Fact label="来源" value="workspace.get(cases) · v2 瘦投影" />
          <Fact
            label="运行结果"
            value="按用例合并账本里最近一次结果"
          />
          <Fact
            label="Git 快照"
            value={
              GIT_REPO.available
                ? formatGitDate(GIT_REPO.generatedAt)
                : "Git 不可用"
            }
          />
        </div>
        <div className="border-t border-border px-3 py-2">
          <div className="mb-1 text-xs text-muted-foreground/70">数据来源</div>
          <pre className="case-sheet-monospace m-0 rounded border border-border bg-muted/40 px-2 py-1.5 text-[11px] leading-relaxed whitespace-pre-wrap text-foreground/80">
            autotest-core · workspace.get(cases)
          </pre>
          <div className="mt-2 flex items-center justify-between gap-2">
            <span className="text-[11px] text-muted-foreground/60">
              文件监听重建后按 workspace.changed 整域重读
            </span>
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="h-[26px] gap-1 px-2 text-xs"
              onClick={() =>
                onCopy("autotest-core workspace.get(cases)", "已复制数据来源")
              }
            >
              <ClipboardCopyIcon className="size-3" aria-hidden="true" />
              复制
            </Button>
          </div>
        </div>
      </PopoverContent>
    </Popover>
  )
}
