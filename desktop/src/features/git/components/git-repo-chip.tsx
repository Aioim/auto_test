/** 页头 Git 快照 chip：分支 / ahead / 未提交计数 / 快照时间 / 重生成命令。 */

import { useState, type ReactNode } from "react"
import {
  ChevronDownIcon,
  ClipboardCopyIcon,
  FilterIcon,
  GitBranchIcon,
  GitCommitIcon,
  TriangleAlertIcon,
} from "lucide-react"

import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { cn } from "cn"

import {
  GIT_FILTER_LABEL,
  GIT_FILTER_ORDER,
  GIT_REPO,
  formatGitDate,
  formatGitRelative,
  gitIndexLoading,
  gitRemoteLabel,
  isGitSnapshotStale,
} from "../lib/git-assets"
import type { GitFilter, GitFilterCounts } from "../types"

function Fact({
  label,
  value,
}: {
  label: string
  value: ReactNode
}) {
  return (
    <div className="flex items-baseline justify-between gap-3 text-xs">
      <span className="shrink-0 text-muted-foreground/70">{label}</span>
      <span className="min-w-0 truncate text-right font-medium text-foreground/90">
        {value}
      </span>
    </div>
  )
}

function Seed({
  label,
  value,
  active,
  onClick,
}: {
  label: string
  value: number
  active: boolean
  onClick: () => void
}) {
  return (
    <button
      type="button"
      aria-pressed={active}
      title={`${active ? "取消" : "只看"}${label}（${value}）`}
      onClick={onClick}
      className={cn(
        "rounded border px-1.5 py-1 text-center transition-colors",
        active
          ? "border-foreground bg-foreground text-background"
          : "border-border bg-background text-foreground hover:border-muted-foreground/40 hover:bg-muted/50"
      )}
    >
      <div className="text-[13px] font-semibold tabular-nums">{value}</div>
      <div
        className={cn(
          "text-[10px]",
          active ? "text-background/70" : "text-muted-foreground/70"
        )}
      >
        {label}
      </div>
    </button>
  )
}

export type GitRepoChipProps = {
  /** “条用例” / “个数据组”。 */
  scopeLabel: string
  counts: GitFilterCounts
  /** 可选用例文件数：用例页用来区分“539 条用例”和“43 个文件”。 */
  fileCount?: number
  activeGit: GitFilter[]
  onToggleGit: (filter: GitFilter) => void
  onClearGit?: () => void
  onShowUnsubmitted?: () => void
  onCopy: (text: string, message: string) => void
  /** 塞进左侧导航时用：撑满宽度、收紧间距，弹层改为向右展开。 */
  compact?: boolean
}

export function GitRepoChip({
  scopeLabel,
  counts,
  fileCount,
  activeGit,
  onToggleGit,
  onClearGit,
  onShowUnsubmitted,
  onCopy,
  compact = false,
}: GitRepoChipProps) {
  const [open, setOpen] = useState(false)
  const remoteLabel = gitRemoteLabel()
  const snapshotAge = formatGitRelative(GIT_REPO.generatedAt)
  const stale = isGitSnapshotStale(GIT_REPO.generatedAt)
  const onlyUnsubmitted =
    activeGit.length === 1 && activeGit[0] === "unsubmitted"
  const popoverAlign = compact ? "start" : "end"

  // Git is a background projection: show a neutral loading chip instead of
  // claiming the repository is unavailable while the first scan is running.
  if (gitIndexLoading()) {
    return (
      <div
        className={cn(
          "inline-flex h-[30px] shrink-0 items-center gap-1.5 rounded-md border border-border bg-muted/40 px-2 text-xs whitespace-nowrap text-muted-foreground shadow-xs",
          compact && "w-full min-w-0 gap-1 px-1.5"
        )}
        title="Git 状态正在后台读取；数据列表可以先使用"
      >
        <GitBranchIcon
          className="size-3.5 shrink-0 animate-pulse"
          aria-hidden="true"
        />
        <span className="truncate">Git 加载中</span>
      </div>
    )
  }

  if (!GIT_REPO.available) {
    return (
      <Popover>
        <PopoverTrigger asChild>
          <button
            type="button"
            className={cn(
              "inline-flex h-[30px] shrink-0 items-center gap-1.5 rounded-md border border-warning-border bg-warning-soft px-2 text-xs whitespace-nowrap text-warning shadow-xs transition-colors hover:bg-warning-soft/80",
              compact && "w-full min-w-0 gap-1 px-1.5"
            )}
            title={GIT_REPO.error ?? "Git 不可用"}
          >
            <TriangleAlertIcon className="size-3.5 shrink-0" aria-hidden="true" />
            <span className="truncate">Git 不可用</span>
            <ChevronDownIcon
              className="ml-auto size-3 shrink-0 opacity-60"
              aria-hidden="true"
            />
          </button>
        </PopoverTrigger>
        <PopoverContent align={popoverAlign} className="w-[320px] p-3">
          <div className="space-y-2 text-xs text-muted-foreground">
            <p className="m-0 font-medium text-foreground">没有读取到 Git 仓库</p>
            <p className="m-0 break-words">{GIT_REPO.error ?? "未知错误"}</p>
            <p className="m-0">页面仍可打开，但所有资产都会显示“Git 不可用”。</p>
          </div>
          <RegenBlock onCopy={onCopy} />
        </PopoverContent>
      </Popover>
    )
  }

  const pendingLabel =
    counts.total === 0
      ? "无匹配"
      : counts.unsubmitted > 0
        ? `未提交 ${counts.unsubmitted}`
        : counts.committed > 0
          ? `待合并 ${counts.committed}`
          : "已同步"
  const pendingTone =
    counts.total === 0
      ? "border-border bg-muted/50 text-muted-foreground"
      : counts.unsubmitted > 0
        ? "border-warning-border bg-warning-soft text-warning"
        : counts.committed > 0
          ? "border-info-border bg-info-soft text-info"
          : "border-success-border bg-success-soft text-success"

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          className={cn(
            "inline-flex h-[30px] shrink-0 items-center gap-1.5 rounded-md border border-border bg-background px-2 text-xs whitespace-nowrap text-foreground/80 shadow-xs transition-colors hover:bg-muted",
            compact && "w-full min-w-0 gap-1 px-1.5"
          )}
          title={`Git 快照 · ${formatGitDate(GIT_REPO.generatedAt)}（${snapshotAge}）· 点击查看详情`}
        >
          <GitBranchIcon
            className="size-3.5 shrink-0 text-muted-foreground"
            aria-hidden="true"
          />
          <span
            className={cn(
              "min-w-0 truncate",
              compact ? "inline" : "hidden min-[1100px]:inline"
            )}
          >
            {GIT_REPO.branch}
          </span>
          {GIT_REPO.ahead > 0 ? (
            <span className="case-sheet-monospace shrink-0 text-[10px] text-muted-foreground/60">
              +{GIT_REPO.ahead}
            </span>
          ) : null}
          {GIT_REPO.behind > 0 ? (
            <span className="case-sheet-monospace shrink-0 text-[10px] text-muted-foreground/60">
              -{GIT_REPO.behind}
            </span>
          ) : null}
          <span
            className={cn(
              "inline-flex h-[18px] shrink-0 items-center rounded border px-1.5 text-[10px] font-medium",
              pendingTone
            )}
            title={
              fileCount
                ? `${counts.total} 条用例分布在 ${fileCount} 个文件`
                : undefined
            }
          >
            {pendingLabel}
          </span>
          {fileCount ? (
            <span className="shrink-0 text-[10px] text-muted-foreground/60">
              {fileCount} 文件
            </span>
          ) : null}
          {activeGit.length ? (
            <span
              className="inline-flex shrink-0 items-center gap-0.5 text-[10px] text-muted-foreground/70"
              title={`已按 Git 筛选：${activeGit
                .map((filter) => GIT_FILTER_LABEL[filter])
                .join("、")}`}
            >
              <FilterIcon className="size-2.5" aria-hidden="true" />
              {activeGit.length}
            </span>
          ) : null}
          {stale ? (
            <span
              className="size-1.5 shrink-0 rounded-full bg-warning"
              title="Git 状态已超过 7 天未重读；文件监听通常会持续更新"
            />
          ) : null}
          <ChevronDownIcon
            className="ml-auto size-3 shrink-0 text-muted-foreground/60"
            aria-hidden="true"
          />
        </button>
      </PopoverTrigger>
      <PopoverContent align={popoverAlign} className="w-[348px] p-0">
        <div className="space-y-1.5 px-3 pt-3 pb-2">
          <Fact label="仓库" value={GIT_REPO.name} />
          {fileCount ? (
            <Fact
              label="范围"
              value={`${counts.total} 条用例 · ${fileCount} 个文件`}
            />
          ) : null}
          <Fact
            label="分支"
            value={
              <span className="inline-flex items-center gap-1">
                <GitBranchIcon className="size-3 text-muted-foreground" aria-hidden="true" />
                {GIT_REPO.branch}
                {GIT_REPO.ahead || GIT_REPO.behind ? (
                  <span className="text-muted-foreground/60">
                    ({GIT_REPO.ahead > 0 ? `+${GIT_REPO.ahead}` : ""}
                    {GIT_REPO.ahead > 0 && GIT_REPO.behind > 0 ? " " : ""}
                    {GIT_REPO.behind > 0 ? `-${GIT_REPO.behind}` : ""})
                  </span>
                ) : null}
              </span>
            }
          />
          <Fact
            label="HEAD"
            value={
              GIT_REPO.head ? (
                <span className="inline-flex items-center gap-1">
                  <GitCommitIcon className="size-3 text-muted-foreground" aria-hidden="true" />
                  <code className="case-sheet-monospace text-[11px]">
                    {GIT_REPO.head.short}
                  </code>
                  <span className="truncate text-muted-foreground/70">
                    {GIT_REPO.head.subject}
                  </span>
                </span>
              ) : (
                "—"
              )
            }
          />
          <Fact
            label="上游"
            value={GIT_REPO.upstream ?? (remoteLabel || "无远端")}
          />
          <Fact
            label="HEAD 合入"
            value={
              GIT_REPO.headMerged
                ? `已合入 ${remoteLabel}`
                : remoteLabel
                  ? `未合入 ${remoteLabel}`
                  : "无远端分支"
            }
          />
          <Fact
            label="Git 快照"
            value={
              <span className={stale ? "text-warning" : undefined}>
                {formatGitDate(GIT_REPO.generatedAt)} · {snapshotAge}
              </span>
            }
          />
          {stale ? (
            <p className="m-0 rounded border border-warning-border bg-warning-soft px-2 py-1 text-[11px] leading-relaxed text-warning">
              Git 状态已超过 7 天未重读。提交/合入可能已经变化，可手动「重新扫描」后再判断。
            </p>
          ) : null}
        </div>

        <div className="border-t border-border px-3 py-2">
          <div className="mb-1 flex items-center gap-1 text-[11px] text-muted-foreground/70">
            <FilterIcon className="size-3" aria-hidden="true" />
            当前筛选范围 · 点击计数可筛选（同一文件可同时已合入且有本地改动）
          </div>
          <div className="grid grid-cols-4 gap-1">
            {GIT_FILTER_ORDER.map((filter) => (
              <Seed
                key={filter}
                label={GIT_FILTER_LABEL[filter]}
                value={counts[filter]}
                active={activeGit.includes(filter)}
                onClick={() => onToggleGit(filter)}
              />
            ))}
          </div>
          {counts.unindexed > 0 ? (
            <p className="mt-1.5 mb-0 text-[11px] text-warning">
              {counts.unindexed} 个文件未收录于 Git 状态；刷新后可消除。
            </p>
          ) : null}
          <div className="mt-2 flex items-center justify-between gap-2">
            <span className="text-[11px] text-muted-foreground/60">
              共 {counts.total} {scopeLabel}
            </span>
            <div className="flex items-center gap-1">
              {activeGit.length && onClearGit ? (
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  className="h-[26px] px-2 text-xs text-muted-foreground"
                  onClick={onClearGit}
                >
                  清除筛选
                </Button>
              ) : null}
              {onShowUnsubmitted && counts.unsubmitted > 0 && !onlyUnsubmitted ? (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  className="h-[26px] px-2 text-xs"
                  onClick={() => {
                    onShowUnsubmitted()
                    setOpen(false)
                  }}
                >
                  只看未提交
                </Button>
              ) : null}
            </div>
          </div>
        </div>

        <RegenBlock onCopy={onCopy} />
      </PopoverContent>
    </Popover>
  )
}

function RegenBlock({ onCopy }: { onCopy: (text: string, message: string) => void }) {
  return (
    <div className="border-t border-border px-3 py-2">
      <div className="mb-1 text-[11px] text-muted-foreground/70">数据来源</div>
      <p className="m-0 text-[11px] leading-relaxed text-foreground/80">
        Git 状态由 autotest-core 在打开项目、手动「重新扫描」和窗口重新聚焦时读取；
        文件监听只驱动用例/数据重建，不单独重读 Git。时间显示最近一次读取仓库的时间。
      </p>
      <div className="mt-2 flex items-center justify-between gap-2">
        <span className="text-[11px] text-muted-foreground/60">按需读取（非实时）</span>
        <Button
          type="button"
          size="sm"
          variant="outline"
          className="h-[26px] gap-1 px-2 text-xs"
          onClick={() => onCopy("autotest-core workspace.git", "已复制数据来源")}
        >
          <ClipboardCopyIcon className="size-3" aria-hidden="true" />
          复制
        </Button>
      </div>
    </div>
  )
}
