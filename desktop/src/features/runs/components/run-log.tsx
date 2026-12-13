/** 运行日志：账本 artifacts/run.log 的只读视图。 */

import * as React from "react"

import { runLog } from "@/features/workspace/client"

interface LogState {
  loading: boolean
  text: string
  path: string | null
  lines: number
  error: string | null
}

const INITIAL: LogState = { loading: true, text: "", path: null, lines: 0, error: null }

export function RunLog({ runId }: { runId: string }) {
  const [state, setState] = React.useState<LogState>(INITIAL)

  React.useEffect(() => {
    let active = true
    runLog(runId)
      .then((payload) => {
        if (!active) return
        setState({
          loading: false,
          text: payload.text,
          path: payload.path ?? null,
          lines: payload.lines ?? payload.text.split("\n").length,
          error: null,
        })
      })
      .catch((error: unknown) => {
        if (!active) return
        setState({
          loading: false,
          text: "",
          path: null,
          lines: 0,
          error: error instanceof Error ? error.message : "日志读取失败",
        })
      })
    return () => {
      active = false
    }
  }, [runId])

  if (state.loading) {
    return <div className="p-4 text-xs text-muted-foreground">正在读取日志…</div>
  }
  if (state.error) {
    return <div className="p-4 text-xs text-destructive">{state.error}</div>
  }
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2 p-4">
      <div className="text-[11px] text-muted-foreground">
        {state.path ? `日志：${state.path}` : "该运行没有持久化日志"}
        {state.lines > 0 ? ` · ${state.lines} 行` : ""}
      </div>
      <pre className="min-h-0 flex-1 overflow-auto rounded-md border border-border/60 bg-muted/30 p-3 font-mono text-[11px] leading-relaxed whitespace-pre-wrap">
        {state.text || "（空）"}
      </pre>
    </div>
  )
}
