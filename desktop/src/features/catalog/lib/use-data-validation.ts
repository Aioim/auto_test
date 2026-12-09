import * as React from "react"

import type { DataGroup, DataIssue } from "../types"
import { analyzeGroup } from "./data-issues"

/**
 * 数据组静态校验的增量调度。
 *
 * `analyzeGroup()` 会遍历每个 group 的所有参数行与绑定；2500 个 group 全量
 * 同步计算会阻塞数据页首屏。这里只做两件事：
 *
 * 1. 选中/首条 group 立即校验，保证右侧详情、问题计数马上可用；
 * 2. 其余 group 在浏览器空闲时分片校验，完成后再更新筛选与页脚。
 *
 * 校验结果按数据投影版本缓存；cases 到达后 data 投影会带上 bindings，
 * 版本变化，整个校验自然重跑，不会留下“缺绑定所以通过”的旧结论。
 */

type ValidationState = {
  key: string
  issues: Map<string, DataIssue[]>
}

const EMPTY_ISSUES = new Map<string, DataIssue[]>()
// Keep the validated object identity stable between batches: otherwise every
// validation tick creates new DataGroup objects and defeats WeakMap caches in
// the table (notably `secretFields`).
const validatedGroups = new WeakMap<
  DataGroup,
  { issues: DataIssue[]; group: DataGroup }
>()
// A tick may compute many groups; it commits once at the end. Committing every
// 12 groups caused ~209 full table renders for 2500 groups, far more expensive
// than `analyzeGroup` itself.
const MAX_GROUPS_PER_TICK = 256
// Even when the idle deadline is already exhausted, make a little progress per
// tick so a busy main thread cannot starve validation for thousands of ticks.
const MIN_GROUPS_PER_TICK = 8
const IDLE_TIMEOUT_MS = 400
const FALLBACK_DELAY_MS = 16

type IdleHandle = number

function requestIdle(callback: (deadline?: IdleDeadline) => void): IdleHandle {
  if (typeof window === "undefined") return 0
  const schedule = window.requestIdleCallback
  if (typeof schedule === "function") {
    return schedule.call(window, callback, { timeout: IDLE_TIMEOUT_MS })
  }
  return window.setTimeout(() => callback(undefined), FALLBACK_DELAY_MS)
}

function cancelIdle(handle: IdleHandle): void {
  if (typeof window === "undefined") return
  const cancel = window.cancelIdleCallback
  if (typeof cancel === "function") cancel.call(window, handle)
  else window.clearTimeout(handle)
}

export interface DataValidationResult {
  groups: DataGroup[]
  /** 尚未完成校验的磁盘 group 数；页脚用它显示“校验中”。 */
  pending: number
}

export function useDataValidation(
  baseGroups: DataGroup[],
  key: string,
  activeId: string | null
): DataValidationResult {
  const [state, setState] = React.useState<ValidationState>({
    key: "",
    issues: EMPTY_ISSUES,
  })
  const groupsRef = React.useRef(baseGroups)
  const doneRef = React.useRef(new Set<string>())

  React.useEffect(() => {
    groupsRef.current = baseGroups
  }, [baseGroups])

  const current = state.key === key ? state.issues : EMPTY_ISSUES

  const validate = React.useCallback(
    (batch: DataGroup[]) => {
      const fresh = batch.filter((group) => !group.draft && !doneRef.current.has(group.id))
      if (!fresh.length) return
      // Run the expensive derivation outside the state updater. React may call
      // an updater twice in StrictMode; `analyzeGroup` should stay side-effect free.
      const entries = fresh.map((group) => [group.id, analyzeGroup(group)] as const)
      for (const [id] of entries) doneRef.current.add(id)
      setState((previous) => {
        const issues = new Map(previous.key === key ? previous.issues : [])
        for (const [id, found] of entries) issues.set(id, found)
        return { key, issues }
      })
    },
    [key]
  )

  // Validate the remaining groups while the browser is idle. Accumulate results
  // across ticks and commit once; the expensive part is the table render, not
  // `analyzeGroup()` itself. This effect also owns the key reset: it runs before
  // the active-group effect below, so a selected row can be validated
  // immediately on the new key.
  React.useEffect(() => {
    if (!key) return
    doneRef.current = new Set()
    let cancelled = false
    let cursor = 0
    let handle: IdleHandle | null = null
    const queue = groupsRef.current.filter((group) => !group.draft)
    const pending: Array<readonly [string, DataIssue[]]> = []

    const flush = () => {
      if (!pending.length) return
      const fresh = pending.filter(([id]) => !doneRef.current.has(id))
      pending.length = 0
      if (!fresh.length) return
      for (const [id] of fresh) doneRef.current.add(id)
      setState((previous) => {
        const issues = new Map(previous.key === key ? previous.issues : [])
        for (const [id, found] of fresh) issues.set(id, found)
        return { key, issues }
      })
    }

    const tick = (deadline?: IdleDeadline) => {
      if (cancelled) return
      let processed = 0
      while (cursor < queue.length && processed < MAX_GROUPS_PER_TICK) {
        const group = queue[cursor]
        cursor += 1
        if (doneRef.current.has(group.id)) continue
        pending.push([group.id, analyzeGroup(group)] as const)
        processed += 1
        if (
          deadline &&
          processed >= MIN_GROUPS_PER_TICK &&
          deadline.timeRemaining() < 4
        ) {
          break
        }
      }
      if (cursor < queue.length) {
        handle = requestIdle(tick)
        return
      }
      flush()
    }

    handle = requestIdle(tick)
    return () => {
      cancelled = true
      if (handle !== null) cancelIdle(handle)
    }
  }, [key, validate])

  // The selected group is what the detail panel/Facet counts are about; do it
  // before the idle queue reaches it. With no explicit selection the page shows
  // the first visible group, so validate that one too.
  React.useEffect(() => {
    if (!key) return
    const target =
      (activeId ? groupsRef.current.find((item) => item.id === activeId) : null) ??
      groupsRef.current.find((item) => !item.draft)
    if (target) validate([target])
  }, [activeId, key, validate])

  const groups = React.useMemo(
    () =>
      baseGroups.map((group) => {
        const issues = current.get(group.id)
        if (!issues) return group
        const cached = validatedGroups.get(group)
        if (cached?.issues === issues) return cached.group
        const next = { ...group, issues, issuesReady: true }
        validatedGroups.set(group, { issues, group: next })
        return next
      }),
    [baseGroups, current]
  )

  const pending = React.useMemo(
    () => baseGroups.reduce((count, group) => (group.draft || current.has(group.id) ? count : count + 1), 0),
    [baseGroups, current]
  )

  return { groups, pending }
}
