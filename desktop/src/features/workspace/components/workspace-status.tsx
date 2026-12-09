/**
 * 数据通道未就绪时的整页状态。
 *
 * 基线加载期间显示骨架；浏览器预览/无项目/engine 缺失/扫描失败显示原因与
 * 重试入口。页面本身只在 ready 之后挂载，因此不需要在每个页面里判空。
 */

import { AlertTriangleIcon, LoaderCircleIcon, RefreshCwIcon } from "lucide-react"

import type { WorkspaceState } from "../types"

export type WorkspaceStatusProps = {
  state: WorkspaceState
  onRetry: () => void
}

function Skeleton() {
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3 p-6" aria-busy="true">
      <div className="h-7 w-40 animate-pulse rounded bg-muted" />
      <div className="grid min-h-0 flex-1 grid-cols-[240px_1fr_320px] gap-3">
        <div className="space-y-2 rounded-md border border-border bg-background p-3">
          {Array.from({ length: 8 }).map((_, index) => (
            <div
              key={index}
              className="h-4 animate-pulse rounded bg-muted"
              style={{ width: `${55 + (index % 4) * 10}%` }}
            />
          ))}
        </div>
        <div className="space-y-2 rounded-md border border-border bg-background p-3">
          {Array.from({ length: 10 }).map((_, index) => (
            <div key={index} className="h-5 animate-pulse rounded bg-muted" />
          ))}
        </div>
        <div className="space-y-2 rounded-md border border-border bg-background p-3">
          {Array.from({ length: 5 }).map((_, index) => (
            <div key={index} className="h-16 animate-pulse rounded bg-muted" />
          ))}
        </div>
      </div>
    </div>
  )
}

export function WorkspaceStatus({ state, onRetry }: WorkspaceStatusProps) {
  if (state.phase === "idle" || state.phase === "connecting") {
    return <Skeleton />
  }
  if (state.phase === "building") {
    return (
      <div className="flex min-h-0 flex-1 items-center justify-center">
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <LoaderCircleIcon className="size-4 animate-spin" aria-hidden="true" />
          正在建立数据基线…
        </div>
      </div>
    )
  }

  const failure = state.error
  const unavailable = state.phase === "unavailable"
  const title = unavailable ? "数据通道不可用" : "数据加载失败"
  const message = failure?.message ?? (unavailable ? "没有可用的数据提供者" : "未知错误")

  return (
    <div className="flex min-h-0 flex-1 items-center justify-center p-6">
      <div className="w-full max-w-[520px] rounded-lg border border-border bg-background p-5 shadow-sm">
        <div className="flex items-start gap-3">
          <AlertTriangleIcon
            className="mt-0.5 size-5 shrink-0 text-destructive"
            aria-hidden="true"
          />
          <div className="min-w-0 flex-1">
            <h2 className="m-0 text-base font-semibold">{title}</h2>
            <p className="mt-1 mb-0 text-sm text-muted-foreground">{message}</p>
            {failure?.detail ? (
              <p className="mt-1 mb-0 break-words text-xs text-muted-foreground/70">
                {failure.detail}
              </p>
            ) : null}
            {failure?.stage ? (
              <p className="mt-1 mb-0 font-mono text-[11px] text-muted-foreground/60">
                stage={failure.stage}
              </p>
            ) : null}
          </div>
        </div>
        <div className="mt-4 flex justify-end">
          <button
            type="button"
            onClick={onRetry}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border bg-background px-3 text-xs text-foreground/80 transition-colors hover:bg-muted"
          >
            <RefreshCwIcon className="size-3.5" aria-hidden="true" />
            重试
          </button>
        </div>
      </div>
    </div>
  )
}
