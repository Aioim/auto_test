/**
 * 运行控制：启动 → 轮询 → 结束。
 *
 * 宿主的 `run.start` 立即返回，`run.status` 才有进度；这个 hook 负责
 * 轮询生命周期（卸载即停）、取消，以及结束后刷新运行账本。UI 只拿到
 * `running/canceling` 等状态，不直接碰定时器。
 */

import * as React from "react"

import { HostError } from "@/lib/host"
import { cancelRun, runStatus, startRun } from "@/features/workspace/client"
import { ensureRuns } from "@/features/workspace/store"
import {
  POLL_FAILURE_LIMIT,
  POLL_MS,
  isTerminalPollFailure,
  pollRetryDelay,
} from "./run-poll"

export interface RunFinished {
  runId: string
  status: string
  counts?: Record<string, number>
}

/** A failed run action, with the host error code kept for actionable UI. */
export interface RunFailure {
  code: string
  message: string
  data?: unknown
}

export interface RunController {
  running: boolean
  canceling: boolean
  runId: string | null
  start: (targets: string[], label?: string) => Promise<void>
  cancel: () => Promise<void>
}

function toFailure(reason: unknown, fallback: string): RunFailure {
  if (reason instanceof HostError) {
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
  const { onFinished, onError } = options
  const [running, setRunning] = React.useState(false)
  const [canceling, setCanceling] = React.useState(false)
  const [runId, setRunId] = React.useState<string | null>(null)

  const timer = React.useRef<number | null>(null)
  const alive = React.useRef(true)
  const active = React.useRef<string | null>(null)
  const failures = React.useRef(0)
  const inFlight = React.useRef(false)
  const pollRef = React.useRef<(id: string) => Promise<void>>(async () => {})
  const callbacks = React.useRef({ onFinished, onError })
  // Commit-phase update: a timer from the previous render can fire at any
  // point after paint, so the latest callbacks must already be visible.
  React.useLayoutEffect(() => {
    callbacks.current = { onFinished, onError }
  }, [onFinished, onError])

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
    failures.current = 0
    active.current = null
    setRunning(false)
    setCanceling(false)
    if (failure) {
      callbacks.current.onError?.(failure)
    }
  }, [stopTimer])

  const schedulePoll = React.useCallback(
    (id: string, delay: number) => {
      stopTimer()
      if (!alive.current) return
      if (
        typeof document !== "undefined" &&
        document.visibilityState === "hidden"
      ) {
        return
      }
      timer.current = window.setTimeout(() => void pollRef.current(id), delay)
    },
    [stopTimer]
  )

  const poll = React.useCallback(
    async (id: string) => {
      if (inFlight.current) return
      inFlight.current = true
      stopTimer()
      try {
        const next = await runStatus(id)
        if (!alive.current || active.current !== id) return
        failures.current = 0
        if (next.state === "running" || next.state === "canceling") {
          schedulePoll(id, POLL_MS)
          return
        }
        stopTimer()
        active.current = null
        setRunning(false)
        setCanceling(false)
        // A finished run is now in the ledger; refetch the document.
        void ensureRuns(true)
        callbacks.current.onFinished?.({
          runId: id,
          status: next.status,
          counts: next.counts,
        })
      } catch (reason) {
        if (!alive.current || active.current !== id) return
        const failure = toFailure(reason, "读取运行状态失败")
        if (isTerminalPollFailure(failure.code)) {
          settle(failure)
          return
        }
        failures.current += 1
        if (failures.current >= POLL_FAILURE_LIMIT) {
          settle(failure)
          return
        }
        schedulePoll(id, pollRetryDelay(failures.current))
      } finally {
        inFlight.current = false
      }
    },
    [schedulePoll, settle, stopTimer]
  )

  React.useEffect(() => {
    pollRef.current = poll
  }, [poll])

  React.useEffect(() => {
    if (typeof document === "undefined") return
    const onVisibilityChange = () => {
      if (document.visibilityState === "hidden") {
        stopTimer()
        return
      }
      const id = active.current
      if (!id || inFlight.current || timer.current !== null) return
      // The hidden window skipped scheduling; catch up right away on return.
      void pollRef.current(id)
    }
    document.addEventListener("visibilitychange", onVisibilityChange)
    return () =>
      document.removeEventListener("visibilitychange", onVisibilityChange)
  }, [stopTimer])

  const start = React.useCallback(
    async (targets: string[], label?: string) => {
      if (active.current) return
      failures.current = 0
      setRunning(true)
      try {
        const started = await startRun(targets, { label: label ?? null })
        if (!alive.current) return
        active.current = started.runId
        setRunId(started.runId)
        schedulePoll(started.runId, POLL_MS)
      } catch (reason) {
        if (!alive.current) return
        settle(toFailure(reason, "启动运行失败"))
      }
    },
    [schedulePoll, settle]
  )

  const cancel = React.useCallback(async () => {
    const id = active.current
    if (!id) return
    setCanceling(true)
    try {
      await cancelRun(id)
    } catch (reason) {
      if (!alive.current) return
      // The run may still be alive on the host. Keep polling so the next
      // status read settles the real outcome instead of hiding the task.
      setCanceling(false)
      callbacks.current.onError?.(toFailure(reason, "取消失败"))
    }
  }, [])

  return { running, canceling, runId, start, cancel }
}
