/**
 * 刷新入口与失败提示。
 *
 * 两个页面共用同一对组件：刷新是全局操作（一次替换用例 + 数据 + Git），
 * 视觉与文案在两页之间不该有第二套说法。
 */

import { AlertTriangleIcon, RefreshCwIcon, XIcon } from "lucide-react"
import { cn } from "cn"

import type { ReloadErrorCode, ReloadFailure } from "../types"
import type { SnapshotStatus } from "../store"

export type SnapshotRefreshButtonProps = {
  status: SnapshotStatus
  /** 自动重试进行到第几次（1 起）；0 表示不在重试。 */
  attempt: number
  onReload: () => void
}

/**
 * 失败原因的人话补充：错误码本身对使用者没有意义。
 *
 * 用 `Record<ReloadErrorCode, string>` 而不是 `Record<string, string>`：新增错误码
 * 时这里会编译报错，不会静默落到兜底文案。
 */
const HINTS: Record<ReloadErrorCode, string> = {
  E_NO_PROVIDER: "需重新生成索引后重启应用",
  E_IO: "检查 engine/.venv 是否可用、目录是否有读权限",
  E_PARSE: "先修掉对应文件的语法错误再重试",
  E_SCHEMA: "索引结构与页面不兼容，需同步更新两侧",
  E_TIMEOUT: "可缩小收集范围后重试",
  E_BUSY: "等当前刷新结束即可",
  E_UNKNOWN: "查看引擎日志后重试；旧数据仍然可用",
}

export function SnapshotRefreshButton({
  status,
  attempt,
  onReload,
}: SnapshotRefreshButtonProps) {
  const busy = status === "refreshing"
  // 标签写「重新加载」而不是「刷新」：它紧挨排序控件，两个字容易被读成排序的一部分。
  const label = busy ? (attempt ? `重试中 ${attempt}/3` : "加载中") : "重新加载"

  return (
    <span className="flex shrink-0 items-center border-l border-border pl-1.5">
      <button
        type="button"
        onClick={onReload}
        disabled={busy}
        aria-busy={busy}
        title="重新加载用例与测试数据（Ctrl+Shift+R）"
        className="inline-flex h-[30px] shrink-0 items-center gap-1.5 rounded-md border border-border bg-background px-2 text-xs whitespace-nowrap text-foreground/80 shadow-xs transition-colors hover:border-muted-foreground/40 hover:bg-muted/60 disabled:cursor-not-allowed disabled:opacity-60"
      >
        <RefreshCwIcon
          className={cn("size-3.5 text-muted-foreground", busy && "animate-spin")}
          aria-hidden="true"
        />
        {label}
      </button>
    </span>
  )
}

export type SnapshotErrorBarProps = {
  failure: ReloadFailure
  onRetry: () => void
  onDismiss: () => void
}

/** 失败提示条：旧数据仍在页面上，这里只解释「这次刷新为什么没成」。 */
export function SnapshotErrorBar({
  failure,
  onRetry,
  onDismiss,
}: SnapshotErrorBarProps) {
  const hint = HINTS[failure.code] ?? "稍后重试；旧数据仍然可用"

  return (
    <div
      role="alert"
      className="flex flex-none items-start gap-2 border-b border-border bg-destructive/5 py-1.5 pr-2 pl-3"
      style={{ boxShadow: "inset 3px 0 0 0 var(--destructive)" }}
    >
      <AlertTriangleIcon
        className="mt-0.5 size-3.5 shrink-0 text-destructive"
        aria-hidden="true"
      />
      <div className="min-w-0 flex-1">
        <div className="truncate text-xs font-medium text-foreground">
          {failure.message}
        </div>
        <div className="truncate text-[11px] text-muted-foreground">
          {hint}
          {failure.detail ? ` · ${failure.detail}` : ""}
        </div>
      </div>
      <button
        type="button"
        onClick={onRetry}
        className="inline-flex h-[24px] shrink-0 items-center rounded border border-border bg-background px-2 text-xs text-foreground/80 transition-colors hover:bg-muted"
      >
        重试
      </button>
      <button
        type="button"
        onClick={onDismiss}
        aria-label="关闭错误提示"
        className="inline-flex size-[24px] shrink-0 items-center justify-center rounded text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
      >
        <XIcon className="size-3.5" aria-hidden="true" />
      </button>
    </div>
  )
}
