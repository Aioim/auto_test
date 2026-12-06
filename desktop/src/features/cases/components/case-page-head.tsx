/**
 * 页头：标题 + 索引来源。
 *
 * 没有分支切换/导入/新建：这些入口都需要写 Git 或写文件，当前没有 sidecar，
 * 留着只能变成 toast。改用「索引快照」说明数据从哪来、怎么刷新。
 */

import * as React from "react"
import {
  ChevronDownIcon,
  ClipboardCopyIcon,
  GitCommitIcon,
} from "lucide-react"
import { cn } from "cn"

import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { GitRepoChip } from "../../git/components/git-repo-chip"
import { GIT_REPO, formatGitDate } from "../../git/lib/git-assets"
import type { GitFilter, GitFilterCounts } from "../../git/types"
import { QUICK_META } from "../data/case-labels"
import { formatGeneratedAt } from "../lib/case-health"
import type {
  CaseCounts,
  CaseIndexMeta,
  CaseQuick,
  CaseQuickFilter,
} from "../types"

export type CasePageHeadProps = {
  meta: CaseIndexMeta
  counts: CaseCounts
  quick: CaseQuick
  onQuickChange: (quick: CaseQuick) => void
  fileCount: number
  gitCounts: GitFilterCounts
  activeGit: GitFilter[]
  onToggleGit: (filter: GitFilter) => void
  onClearGit: () => void
  onShowUnsubmitted: () => void
  onCopy: (text: string, message: string) => void
}

function Fact({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-3 text-xs">
      <span className="text-muted-foreground/70">{label}</span>
      <span className="truncate font-medium text-foreground/90">{value}</span>
    </div>
  )
}

function QuickChip({
  option,
  count,
  active,
  onClick,
}: {
  option: (typeof QUICK_META)[number]
  count: number
  active: boolean
  onClick: () => void
}) {
  return (
    <button
      type="button"
      aria-pressed={active}
      title={option.hint}
      onClick={onClick}
      className={cn(
        "inline-flex h-5 items-center gap-1 rounded border px-1.5 text-[11px] whitespace-nowrap transition-colors",
        active
          ? "border-foreground bg-foreground font-medium text-background"
          : option.tone === "bad"
            ? "border-critical-border bg-critical-soft text-critical hover:bg-critical-soft/80"
            : option.tone === "warn"
              ? "border-warning-border bg-warning-soft text-warning hover:bg-warning-soft/80"
              : "border-border bg-background text-muted-foreground hover:border-muted-foreground/50 hover:text-foreground"
      )}
    >
      {option.label}
      <span className="tabular-nums opacity-70">{count}</span>
    </button>
  )
}

export function CasePageHead({
  meta,
  counts,
  quick,
  onQuickChange,
  fileCount,
  gitCounts,
  activeGit,
  onToggleGit,
  onClearGit,
  onShowUnsubmitted,
  onCopy,
}: CasePageHeadProps) {
  const quickKeys: CaseQuickFilter[] = [
    "attention",
    "skipped",
    "unrun",
    "failed",
    "needsMeta",
  ]
  const quickOptions = QUICK_META.filter(
    (option) => quickKeys.includes(option.key) && counts[option.key] > 0
  )

  return (
    <div className="flex flex-none flex-col gap-1.5">
      <div className="flex min-h-[30px] flex-wrap items-center justify-between gap-2">
        <h1 className="m-0 text-[20px] leading-tight font-semibold tracking-tight">
          用例管理
        </h1>
        <div className="ml-auto flex flex-wrap items-center gap-1.5">
          <GitRepoChip
            scopeLabel="条用例"
            counts={gitCounts}
            fileCount={fileCount}
            activeGit={activeGit}
            onToggleGit={onToggleGit}
            onClearGit={onClearGit}
            onShowUnsubmitted={onShowUnsubmitted}
            onCopy={onCopy}
          />
          <Popover>
            <PopoverTrigger asChild>
              <button
                type="button"
                className="inline-flex h-[30px] shrink-0 items-center gap-1.5 rounded-md border border-border bg-background px-2 font-mono text-xs whitespace-nowrap text-foreground/80 shadow-xs transition-colors hover:bg-muted"
                title="索引来源与重新生成方式"
              >
                <GitCommitIcon
                  className="size-3.5 text-muted-foreground"
                  aria-hidden="true"
                />
                索引快照 · {formatGeneratedAt(meta.generatedAt)}
                <ChevronDownIcon
                  className="size-3 text-muted-foreground/60"
                  aria-hidden="true"
                />
              </button>
            </PopoverTrigger>
            <PopoverContent align="end" className="w-[336px] p-0">
              <div className="space-y-1.5 px-3 pt-3 pb-2">
                <Fact
                  label="实例 / 文件"
                  value={`${meta.caseCount} / ${meta.fileCount}`}
                />
                <Fact label="环境" value={meta.env} />
                <Fact label="pytest" value={meta.pytest} />
                <Fact
                  label="生成时间"
                  value={formatGeneratedAt(meta.generatedAt)}
                />
                <Fact
                  label="运行结果"
                  value={meta.hasRun ? "已合并最近一次运行" : "未包含"}
                />
                <Fact
                  label="运行范围"
                  value="tests/unit + tests/api（e2e 默认排除）"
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
                <div className="mb-1 text-xs text-muted-foreground/70">
                  重新生成（只读快照，不写仓库）
                </div>
                <pre className="case-sheet-monospace m-0 rounded border border-border bg-muted/40 px-2 py-1.5 text-[11px] leading-relaxed whitespace-pre-wrap text-foreground/80">
                  {meta.command}
                </pre>
                <div className="mt-2 flex items-center justify-between gap-2">
                  <span className="text-[11px] text-muted-foreground/60">
                    页面不执行用例，运行请复制命令到终端
                  </span>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="h-[26px] gap-1 px-2 text-xs"
                    onClick={() => onCopy(meta.command, "已复制索引生成命令")}
                  >
                    <ClipboardCopyIcon className="size-3" aria-hidden="true" />
                    复制
                  </Button>
                </div>
              </div>
            </PopoverContent>
          </Popover>
        </div>
      </div>

      <div
        className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground"
        title="全库计数，不随当前筛选变化"
      >
        <span className="inline-flex items-baseline gap-1">
          <b className="font-semibold text-foreground/90">{counts.definitions}</b>
          <span>条用例</span>
          <span className="text-muted-foreground/40">/</span>
          <b className="font-semibold text-foreground/90">{counts.all}</b>
          <span>个实例</span>
        </span>
        <span className="h-3 w-px bg-border" aria-hidden="true" />
        <span>
          业务标签 <b className="font-medium text-foreground/80">{counts.business}</b>
        </span>
        <span>
          示例 <b className="font-medium text-foreground/80">{counts.sample}</b>
        </span>
        <span>
          框架自测{" "}
          <b className="font-medium text-foreground/80">{counts.framework}</b>
        </span>
        {quickOptions.length ? (
          <span className="h-3 w-px bg-border" aria-hidden="true" />
        ) : null}
        {quickOptions.map((option) => (
          <QuickChip
            key={option.key}
            option={option}
            count={counts[option.key]}
            active={quick === option.key}
            onClick={() => onQuickChange(option.key)}
          />
        ))}
      </div>
    </div>
  )
}
