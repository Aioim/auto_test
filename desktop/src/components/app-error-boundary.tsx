import * as React from "react"
import { RefreshCwIcon, TriangleAlertIcon } from "lucide-react"

type Props = { children: React.ReactNode }
type State = { error: Error | null }

/**
 * 顶层错误边界：任一页面渲染抛错时给出可读提示，而不是整窗白屏。
 *
 * 典型场景：dev server 的模块转换缓存过期（快速连续改文件时偶发），
 * 页面拿到的数据结构和代码不是同一版；重启 dev server 即可恢复。
 */
export class AppErrorBoundary extends React.Component<Props, State> {
  state: State = { error: null }

  static getDerivedStateFromError(error: Error): State {
    return { error }
  }

  render() {
    const { error } = this.state
    if (!error) return this.props.children

    return (
      <div className="grid h-svh w-full place-items-center bg-background p-6 text-foreground">
        <div className="w-full max-w-lg rounded-xl border border-border bg-card p-5 shadow-sm">
          <div className="flex items-center gap-2 text-sm font-semibold">
            <TriangleAlertIcon
              className="size-4 text-amber-600"
              aria-hidden="true"
            />
            页面渲染失败
          </div>
          <p className="mt-2 text-xs leading-relaxed text-muted-foreground">
            可以先重新加载；如果仍然失败，重启
            <code className="mx-1 rounded bg-muted px-1 py-0.5 font-mono">
              npm run tauri:dev
            </code>
            （dev server 的模块缓存可能已过期）。
          </p>
          <pre className="mt-3 max-h-40 overflow-auto rounded-md border border-border bg-muted/60 p-2 font-mono text-[11px] leading-relaxed whitespace-pre-wrap">
            {error.message}
          </pre>
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="mt-4 inline-flex h-8 items-center gap-1.5 rounded-md bg-primary px-3 text-xs font-medium text-primary-foreground hover:bg-primary/90"
          >
            <RefreshCwIcon className="size-3.5" aria-hidden="true" />
            重新加载
          </button>
        </div>
      </div>
    )
  }
}
