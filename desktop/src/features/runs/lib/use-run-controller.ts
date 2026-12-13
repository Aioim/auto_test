/**
 * 运行控制：启动 → 轮询 → 结束。
 *
 * sidecar 的 `run.start` 立即返回，`run.status` 才有进度；这个 hook 负责
 * 轮询生命周期（卸载即停）、取消，以及结束后刷新运行账本。UI 只拿到
 * `running/canceling/logTail` 三件事，不直接碰定时器。
 */

import * as React from "react"

import { SidecarError } from "@/lib/rpc"
import { cancelRun, runStatus, startRun } from "@/features/workspace/client"
import { ensureRuns } from "@/features/workspace/store"

const POLL_MS = 1200

export interface RunFinished {
  runId: string
  status: string
  counts?: Record<string, number>
}

/** A failed run action, with the sidecar error code kept for actionable UI. */
export interface RunFailure {
  code: string
  message: string
  data?: unknown
}

export interface RunController {
  running: boolean
  canceling: boolean
  runId: string | null
  /** 运行日志尾部（最多 80 行，由 `run.status` 提供）。 */
  logTail: string[]
  error: string | null
  start: (targets: string[], label?: string) => Promise<void>
  cancel: () => Promise<void>
}

function toFailure(reason: unknown, fallback: string): RunFailure {
  if (reason instanceof SidecarError) {
    return { code: reason.code, message: reason.message, data: reason.data }
  }
  return {
    code: "E_UNKNOWN",
    message: reason instanceof Error ? reason.message : fallback,
  }
}

export function useRunController(options: {
  onFinished?: (finished: RunFinished) => void
  onError?: (failure: RunFailure) => void
} = {}): RunController {
  const [running, setRunning] = React.useState(false)
  const [canceling, setCanceling] = React.useState(false)
  const [runId, setRunId] = React.useState<string | null>(null)
  const [logTail, setLogTail] = React.useState<string[]>([])
  const [error, setError] = React.useState<string | null>(null)

  const timer = React.useRef<number | null>(null)
  const alive = React.useRef(true)
  const active = React.useRef<string | null>(null)
  const callbacks = React.useRef(options)
  callbacks.current = options

  const stopTimer = React.useCallback(() => {
    if (timer.current !== null) {
      window.clearTimeout(timer.current)
      timer.current = null
    }
  }, [])

  React.useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
      stopTimer()
    }
  }, [stopTimer])

  const settle = React.useCallback((failure: RunFailure | null) => {
    stopTimer()
    active.current = null
    setRunning(false)
    setCanceling(false)
    if (failure) {
      setError(failure.message)
      callbacks.current.onError?.(failure)
    }
  }, [stopTimer])

  const poll = React.useCallback(
    async (id: string) => {
      try {
        const next = await runStatus(id)
        if (!alive.current || active.current !== id) return
        setLogTail(next.logTail ?? [])
        if (next.state === "running" || next.state === "canceling") {
          timer.current = window.setTimeout(() => void poll(id), POLL_MS)
          return
        }
        stopTimer()
        active.current = null
        setRunning(false)
        setCanceling(false)
        setLogTail([])
        // A finished run is now in the ledger; refetch the document.
        void ensureRuns(true)
        callbacks.current.onFinished?.({
          runId: id,
          status: next.status,
          counts: next.counts,
        })
      } catch (reason) {
        if (!alive.current) return
        settle(toFailure(reason, "读取运行状态失败"))
      }
    },
    [settle, stopTimer]
  )

  const start = React.useCallback(
    async (targets: string[], label?: string) => {
      if (active.current) return
      setError(null)
      setLogTail([])
      setRunning(true)
      try {
        const started = await startRun(targets, { label: label ?? null })
        if (!alive.current) return
        active.current = started.runId
        setRunId(started.runId)
        timer.current = window.setTimeout(
          () => void poll(started.runId),
          POLL_MS
        )
      } catch (reason) {
        if (!alive.current) return
        settle(toFailure(reason, "启动运行失败"))
      }
    },
    [poll, settle]
  )

  const cancel = React.useCallback(async () => {
    const id = active.current
    if (!id) return
    setCanceling(true)
    try {
      await cancelRun(id)
    } catch (reason) {
      settle(toFailure(reason, "取消失败"))
    }
  }, [settle])

  return { running, canceling, runId, logTail, error, start, cancel }
}
