/**
 * Close/exit flush registry for editors.
 *
 * V5 editors auto-save after a short debounce; if the window closes during the
 * last few keystrokes, this registry lets the close handler wait for a final
 * flush. The module is intentionally React-free so it can be unit-tested.
 */

export type EditFlusher = () => Promise<boolean>

export type FlushAllResult = "idle" | "flushed" | "blocked" | "timeout"

const flushers = new Set<EditFlusher>()

export function registerEditFlusher(flush: EditFlusher): () => void {
  flushers.add(flush)
  return () => {
    flushers.delete(flush)
  }
}

export function pendingEditors(): number {
  return flushers.size
}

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
