/**
 * 「关窗 / 退出前把编辑器里没落盘的内容写回」的登记表。
 *
 * 自动保存有 800ms 防抖：用户敲完最后几个字立刻关窗，组件不会卸载、清理函数
 * 不会跑，那几个字就丢了。编辑器挂载时登记自己的 flush，主窗口在关闭请求里
 * 依次等待（有超时，写不完也放行）。
 *
 * 纯模块（不依赖 React），便于单测。
 */

export type EditFlusher = () => Promise<boolean>

export type FlushAllResult = "idle" | "flushed" | "blocked" | "timeout"

const flushers = new Set<EditFlusher>()

/** 登记一个编辑器；返回注销函数。 */
export function registerEditFlusher(flush: EditFlusher): () => void {
  flushers.add(flush)
  return () => {
    flushers.delete(flush)
  }
}

export function pendingEditors(): number {
  return flushers.size
}

/**
 * 等所有已登记编辑器写回。
 *
 * `timeoutMs` 到点就返回 `"timeout"`（不抛错）；有编辑器明确写失败（冲突 /
 * 磁盘错误）返回 `"blocked"`——调用方可以据此拦住关闭，让用户先处理。
 * 单个编辑器失败不影响其它编辑器。
 */
export async function flushAllEditors(timeoutMs = 2500): Promise<FlushAllResult> {
  const current = [...flushers]
  if (!current.length) return "idle"

  let timer: ReturnType<typeof setTimeout> | undefined
  const timeout = new Promise<"timeout">((resolve) => {
    timer = setTimeout(() => resolve("timeout"), timeoutMs)
  })
  try {
    const work = Promise.allSettled(current.map((flush) => flush())).then(
      (results) =>
        results.every(
          (result) => result.status === "fulfilled" && result.value === true
        )
          ? ("flushed" as const)
          : ("blocked" as const)
    )
    return await Promise.race<FlushAllResult>([work, timeout])
  } finally {
    if (timer !== undefined) clearTimeout(timer)
  }
}
