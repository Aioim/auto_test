/** 用例页 / 测试数据页共用的 Git 小展示件。 */

import { cn } from "cn"
import {
  CheckIcon,
  ClockIcon,
  EyeOffIcon,
  FileCodeIcon,
  GitCommitIcon,
  MinusIcon,
  Trash2Icon,
  TriangleAlertIcon,
} from "lucide-react"

import {
  GIT_REPO,
  formatGitDate,
  gitStateLabel,
  gitStateTone,
  gitStateTooltip,
  isUnsubmitted,
  type GitTone,
} from "../lib/git-assets"
import type { GitLifecycle } from "../types"

const TONE_CLASS: Record<GitTone, string> = {
  success: "border-success-border bg-success-soft text-success",
  info: "border-info-border bg-info-soft text-info",
  violet: "border-violet-border bg-violet-soft text-violet",
  warning: "border-warning-border bg-warning-soft text-warning",
  critical: "border-critical-border bg-critical-soft text-critical",
  muted: "border-border bg-muted/50 text-muted-foreground",
}

const DOT_CLASS: Record<GitTone, string> = {
  success: "bg-success",
  info: "bg-info",
  violet: "bg-violet",
  warning: "bg-warning",
  critical: "bg-critical",
  muted: "bg-muted-foreground/50",
}

const LIFECYCLE_ICON: Record<GitLifecycle, typeof CheckIcon> = {
  merged: CheckIcon,
  committed: GitCommitIcon,
  staged: FileCodeIcon,
  modified: TriangleAlertIcon,
  untracked: FileCodeIcon,
  deleted: Trash2Icon,
  ignored: EyeOffIcon,
  conflict: TriangleAlertIcon,
  missing: MinusIcon,
  unavailable: MinusIcon,
}

export function GitStateBadge({
  state,
  className,
}: {
  state: Parameters<typeof gitStateLabel>[0]
  className?: string
}) {
  const label = gitStateLabel(state)
  const tone = gitStateTone(state)
  const Icon = state ? LIFECYCLE_ICON[state.lifecycle] : MinusIcon

  return (
    <span
      className={cn(
        "inline-flex h-[17px] shrink-0 items-center gap-1 rounded border px-1.5 text-[10px] font-medium whitespace-nowrap",
        TONE_CLASS[tone],
        className
      )}
      title={gitStateTooltip(state)}
    >
      <Icon className="size-2.5" strokeWidth={2.4} aria-hidden="true" />
      {label}
    </span>
  )
}

/** 模块树文件节点的小圆点：只有“未提交”类状态才出现。 */
export function GitDot({ state }: { state: Parameters<typeof gitStateLabel>[0] }) {
  if (!state || !isUnsubmitted(state)) return null
  return (
    <span
      className={cn("size-1.5 shrink-0 rounded-full", DOT_CLASS[gitStateTone(state)])}
      title={gitStateTooltip(state)}
      aria-hidden="true"
    />
  )
}

/** 列表 Git 列：状态徽标 + 短 commit；草稿单独表达。 */
export function GitStateCell({
  state,
  draft = false,
}: {
  state: Parameters<typeof gitStateLabel>[0]
  draft?: boolean
}) {
  if (draft) {
    return (
      <span className="text-xs text-muted-foreground/60" title="本地草稿，尚未写盘/提交">
        草稿
      </span>
    )
  }

  if (!GIT_REPO.available) {
    return (
      <span className="text-xs text-muted-foreground/50" title={GIT_REPO.error ?? "Git 不可用"}>
        —
      </span>
    )
  }

  if (!state) {
    return (
      <span
        className="text-xs text-muted-foreground/50"
        title="Git 快照未收录该文件；请重新生成 Git 快照"
      >
        未收录
      </span>
    )
  }

  return (
    <span
      className="inline-flex min-w-0 items-center gap-1.5"
      title={gitStateTooltip(state)}
    >
      <GitStateBadge state={state} />
      {state.head ? (
        <span className="case-sheet-monospace truncate text-[10px] text-muted-foreground/60">
          {state.head.short}
        </span>
      ) : null}
    </span>
  )
}

/** 详情里的“最近提交”摘要；没有提交时给出可读兜底。 */
export function GitCommitLine({
  state,
}: {
  state: Parameters<typeof gitStateLabel>[0]
}) {
  if (!state?.head) {
    return (
      <span className="inline-flex items-center gap-1 text-xs text-muted-foreground/60">
        <ClockIcon className="size-3" aria-hidden="true" />
        无提交记录
      </span>
    )
  }
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
      <GitCommitIcon className="size-3 shrink-0" aria-hidden="true" />
      <code className="case-sheet-monospace shrink-0 text-[11px] text-foreground/80">
        {state.head.short}
      </code>
      <span className="truncate" title={state.head.subject}>
        {state.head.subject}
      </span>
      <span className="shrink-0 text-muted-foreground/60">
        {formatGitDate(state.head.at)}
      </span>
    </span>
  )
}
