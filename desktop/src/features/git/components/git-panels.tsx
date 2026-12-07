/** 详情 Sheet 里的 Git 区块与提交历史。 */

import type { ReactNode } from "react"
import { CopyIcon, GitBranchIcon, GitCommitIcon, HistoryIcon } from "lucide-react"

import {
  GIT_REPO,
  formatGitDate,
  gitRemoteLabel,
  gitStateTooltip,
} from "../lib/git-assets"
import type { GitFileState } from "../types"
import { GitStateBadge } from "./git-badge"

function Row({
  label,
  children,
}: {
  label: string
  children: ReactNode
}) {
  return (
    <div className="flex items-start gap-2 py-0.5 text-xs">
      <span className="w-[64px] shrink-0 text-muted-foreground/60">{label}</span>
      <span className="min-w-0 flex-1 break-words text-foreground/85">{children}</span>
    </div>
  )
}

function CopyButton({
  text,
  label,
  onCopy,
}: {
  text: string
  label: string
  onCopy: (text: string, message: string) => void
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      onClick={() => onCopy(text, label)}
      className="grid size-5 shrink-0 place-items-center rounded text-muted-foreground/60 hover:bg-muted hover:text-foreground"
    >
      <CopyIcon className="size-2.5" aria-hidden="true" />
    </button>
  )
}

export function GitFileSection({
  path,
  state,
  draft = false,
  onCopy,
  showHeadline = true,
}: {
  path: string
  state: GitFileState | null
  draft?: boolean
  onCopy: (text: string, message: string) => void
  /** 详情头部已经展示状态徽标时关掉状态标题，避免同一屏出现两遍「未提交 / main」。 */
  showHeadline?: boolean
}) {
  if (draft) {
    return (
      <div className="rounded-md border border-border bg-muted/20 px-2.5 py-2 text-xs text-muted-foreground">
        本地草稿：尚未写盘、尚未提交到 Git。保存并走分支 + PR 后才会出现提交状态。
      </div>
    )
  }

  if (!GIT_REPO.available) {
    return (
      <div className="rounded-md border border-warning-border bg-warning-soft px-2.5 py-2 text-xs text-warning">
        Git 不可用：{GIT_REPO.error ?? "未读取到仓库信息"}。请在终端运行
        <code className="case-sheet-monospace mx-1">export_git_status.py</code>
        后重新加载页面。
      </div>
    )
  }

  if (!state) {
    return (
      <div className="rounded-md border border-dashed border-border px-2.5 py-2 text-xs text-muted-foreground">
        该文件尚未进入 Git 快照。重新生成 git-index 后再看；不影响源码与数据本身。
      </div>
    )
  }

  const remote = gitRemoteLabel() || GIT_REPO.remoteRef
  const mergeText = remote
    ? state.merged
      ? `已合入 ${remote}`
      : `未合入 ${remote}`
    : "无远端分支"
  const logCommand = `git log --follow -n 20 -- "${state.path}"`

  return (
    <div className="space-y-1">
      {showHeadline ? (
        <div className="flex items-center gap-2">
          <GitStateBadge state={state} />
          <span className="min-w-0 truncate text-[11px] text-muted-foreground/60" title={gitStateTooltip(state)}>
            {state.merged ? "内容已在远端默认分支" : GIT_REPO.branch}
          </span>
        </div>
      ) : null}

      <Row label="仓库">
        <span className="inline-flex min-w-0 items-center gap-1">
          <GitBranchIcon className="size-3 shrink-0 text-muted-foreground/60" aria-hidden="true" />
          <span className="truncate">{GIT_REPO.name}</span>
          <span className="text-muted-foreground/50">·</span>
          <code className="case-sheet-monospace truncate">{GIT_REPO.branch}</code>
        </span>
      </Row>

      <Row label="路径">
        <span className="inline-flex min-w-0 items-center gap-1">
          <code className="case-sheet-monospace truncate" title={path}>
            {path}
          </code>
          <CopyButton text={path} label="已复制 Git 仓库路径" onCopy={onCopy} />
        </span>
      </Row>

      <Row label="最近提交">
        {state.head ? (
          <span className="inline-flex min-w-0 items-center gap-1">
            <GitCommitIcon className="size-3 shrink-0 text-muted-foreground/60" aria-hidden="true" />
            <code className="case-sheet-monospace shrink-0 text-[11px] text-foreground/80">
              {state.head.short}
            </code>
            <span className="truncate" title={state.head.subject}>
              {state.head.subject}
            </span>
            <CopyButton text={state.head.sha} label="已复制 commit SHA" onCopy={onCopy} />
          </span>
        ) : (
          <span className="text-muted-foreground/60">无（文件未提交）</span>
        )}
      </Row>

      <Row label="提交人">
        {state.head ? (
          <span>
            {state.head.author} · {formatGitDate(state.head.at)}
          </span>
        ) : (
          <span className="text-muted-foreground/60">—</span>
        )}
      </Row>

      {state.remote ? (
        <Row label="远端提交">
          <span className="inline-flex min-w-0 items-center gap-1">
            <GitCommitIcon className="size-3 shrink-0 text-muted-foreground/60" aria-hidden="true" />
            <code className="case-sheet-monospace shrink-0 text-[11px] text-foreground/80">
              {state.remote.short}
            </code>
            <span className="truncate" title={state.remote.subject}>
              {state.remote.subject}
            </span>
            <CopyButton text={state.remote.sha} label="已复制远端 commit SHA" onCopy={onCopy} />
          </span>
        </Row>
      ) : null}

      <Row label="合入">
        <span className={state.merged ? "text-success" : "text-muted-foreground/80"}>
          {mergeText}
        </span>
      </Row>

      <Row label="工作区">
        {state.lifecycle === "untracked" ? (
          <span className="text-warning">文件未跟踪</span>
        ) : state.dirty ? (
          <span className="text-warning">有未提交改动</span>
        ) : (
          <span className="text-success">干净</span>
        )}
      </Row>

      <div className="flex items-center justify-between gap-2 pt-1">
        <p className="m-0 text-[11px] leading-relaxed text-muted-foreground/60">
          Git 状态按文件计算；同一文件内的多条用例 / 多个数据组共享该状态。
        </p>
        <button
          type="button"
          onClick={() => onCopy(logCommand, "已复制 git log 命令（在仓库根执行）")}
          className="text-button shrink-0 text-[11px] text-muted-foreground hover:text-foreground"
        >
          复制 git log
        </button>
      </div>
    </div>
  )
}

export function GitHistoryList({
  state,
  onCopy,
  showLogCommand = true,
}: {
  state: GitFileState | null
  onCopy: (text: string, message: string) => void
  /** 同一页签里已经有「复制 git log」时关掉，避免重复入口。 */
  showLogCommand?: boolean
}) {
  if (!GIT_REPO.available) {
    return (
      <div className="rounded-md border border-dashed border-border px-3 py-6 text-center text-xs text-muted-foreground/70">
        Git 不可用：{GIT_REPO.error ?? "未读取到仓库信息"}。
      </div>
    )
  }

  if (!state) {
    return (
      <div className="rounded-md border border-dashed border-border px-3 py-6 text-center text-xs text-muted-foreground/70">
        Git 快照未收录该文件；重新生成 git-index 后再看。
      </div>
    )
  }

  if (!state.history.length) {
    return (
      <div className="rounded-md border border-dashed border-border px-3 py-6 text-center text-xs text-muted-foreground/70">
        <HistoryIcon className="mx-auto mb-2 size-5 text-muted-foreground/40" aria-hidden="true" />
        {state.lifecycle === "untracked"
          ? "该文件尚未提交到 Git，没有提交历史。"
          : "没有可显示的提交历史。"}
      </div>
    )
  }

  return (
    <div className="space-y-1.5">
      {state.history.map((commit, index) => (
        <div
          key={commit.sha}
          className="flex items-start gap-2 rounded-md border border-border bg-background px-2.5 py-2"
        >
          <GitCommitIcon
            className="mt-0.5 size-3 shrink-0 text-muted-foreground/60"
            aria-hidden="true"
          />
          <div className="min-w-0 flex-1">
            <div className="flex min-w-0 items-center gap-1.5">
              <code className="case-sheet-monospace shrink-0 text-[11px] text-foreground/80">
                {commit.short}
              </code>
              <span className="truncate text-xs text-foreground/85" title={commit.subject}>
                {commit.subject}
              </span>
              {index === 0 ? (
                <span className="ml-auto shrink-0 rounded border border-border bg-muted/50 px-1 text-[10px] text-muted-foreground">
                  最新
                </span>
              ) : null}
            </div>
            <div className="mt-0.5 text-[11px] text-muted-foreground/60">
              {commit.author} · {formatGitDate(commit.at)}
            </div>
          </div>
          <CopyButton text={commit.sha} label="已复制 commit SHA" onCopy={onCopy} />
        </div>
      ))}

      <div className="flex items-center justify-between gap-2 pt-0.5 text-[11px] text-muted-foreground/60">
        <span>按文件 · 最近 {state.history.length} 条</span>
        {showLogCommand ? (
          <button
            type="button"
            onClick={() =>
              onCopy(
                `git log --follow -n 20 -- "${state.path}"`,
                "已复制 git log 命令（在仓库根执行）"
              )
            }
            className="text-button shrink-0 hover:text-foreground"
          >
            复制完整 git log
          </button>
        ) : null}
      </div>
    </div>
  )
}
