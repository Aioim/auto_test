/** 运行输出：账本记录的运行命令、run.log 与运行产物。 */

import * as React from "react"
import { CopyIcon } from "lucide-react"

import { runLog } from "@/features/workspace/client"
import { rerunCommand } from "../lib/run-format"
import type { Run } from "../types"
import { RunArtifacts } from "./run-artifacts"

interface LogState {
  loading: boolean
  text: string
  path: string | null
  lines: number
  error: string | null
}

const INITIAL: LogState = { loading: true, text: "", path: null, lines: 0, error: null }

export function RunLog({
  run,
  onCopy,
}: {
  run: Run
  onCopy: (text: string, message: string) => void
}) {
  const [state, setState] = React.useState<LogState>(INITIAL)
  const command = rerunCommand(run)

  React.useEffect(() => {
    let active = true
    runLog(run.id)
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
  }, [run.id])

  return (
    <div className="min-h-0 flex-1 overflow-auto p-3">
      <div className="flex flex-col gap-4">
        <section className="flex flex-col gap-1.5">
          <div className="flex items-center gap-2">
            <span className="text-xs font-medium text-foreground/85">运行命令</span>
            {command ? (
              <button
                type="button"
                onClick={() => onCopy(command, "已复制运行命令")}
                className="text-button inline-flex items-center gap-1 text-[11px] text-muted-foreground/70 hover:text-foreground"
              >
                <CopyIcon className="size-3" aria-hidden="true" />
                复制
              </button>
            ) : null}
          </div>
          {command ? (
            <pre className="run-pre m-0">{command}</pre>
          ) : (
            <p className="m-0 text-[11px] text-muted-foreground/60">
              这次运行没有记录命令。
            </p>
          )}
        </section>

        <section className="flex flex-col gap-1.5">
          <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
            <span className="text-xs font-medium text-foreground/85">运行日志</span>
            <span className="min-w-0 truncate text-[11px] text-muted-foreground/60">
              {state.loading
                ? "读取中…"
                : (state.path ?? "没有持久化日志")}
              {!state.loading && state.lines > 0 ? ` · ${state.lines} 行` : ""}
            </span>
          </div>
          {state.loading ? (
            <p className="m-0 text-xs text-muted-foreground">正在读取日志…</p>
          ) : state.error ? (
            <p className="m-0 text-xs text-destructive">{state.error}</p>
          ) : (
            <pre className="run-pre m-0 max-h-[420px] overflow-auto">
              {state.text || "（空）"}
            </pre>
          )}
        </section>

        {run.artifactEntries && run.artifactEntries.length > 0 ? (
          <RunArtifacts runId={run.id} entries={run.artifactEntries} />
        ) : null}
      </div>
    </div>
  )
}
