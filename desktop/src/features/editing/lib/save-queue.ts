/**
 * 保存队列：同一时刻只有一个写请求，排队时只保留最新一版。
 *
 * 抽成纯类是为了能单测（`tests/save-queue.test.ts`）：编辑器的异步竞态
 * （保存中又输入、切文件时旧 buffer 还在写、冲突后丢弃排队内容）都在这里
 * 收敛，不再散落在组件的一堆 ref 里。
 */

export type SaveJob = {
  path: string
  text: string
  /** 冲突横幅里的「覆盖保存」：不等 `expectedVersion`，直接写。 */
  force: boolean
  /** 「去掉只读并重试」：只对 `E_IO` 的只读证据有意义。 */
  clearReadOnly: boolean
  /** 等这次写盘结果的调用方（`flush()` / 关窗前 flushAllEditors）。 */
  done?: (ok: boolean) => void
}

type QueuedJob = SaveJob & { id: number }

export class SaveQueue {
  private pending: QueuedJob | null = null
  private running = false
  private nextId = 0
  private readonly write: (job: SaveJob) => Promise<void>
  private readonly onError: (error: unknown, job: SaveJob) => void

  constructor(
    write: (job: SaveJob) => Promise<void>,
    onError: (error: unknown, job: SaveJob) => void
  ) {
    this.write = write
    this.onError = onError
  }

  /** 是否有在途或排队的写请求。 */
  get busy(): boolean {
    return this.running || this.pending !== null
  }

  enqueue(job: SaveJob): void {
    const queued: QueuedJob = { ...job, id: (this.nextId += 1) }
    // 排队只留最新一版：被顶掉的等待者不能永远悬着。
    if (this.pending) this.pending.done?.(false)
    this.pending = queued
    void this.drain()
  }

  private async drain(): Promise<void> {
    if (this.running) return
    this.running = true
    try {
      while (this.pending) {
        const job = this.pending
        this.pending = null
        try {
          await this.write(job)
          job.done?.(true)
        } catch (error) {
          job.done?.(false)
          // 冲突 / 写失败后丢掉排队的旧内容：等用户覆盖、放弃或重试。
          // 等待期间 `enqueue` 可能又放了新任务进来；CFA 不跟踪这种跨 await
          // 的写入，所以显式收窄。
          const dropped = this.pending as QueuedJob | null
          dropped?.done?.(false)
          this.pending = null
          this.onError(error, job)
          break
        }
      }
    } finally {
      this.running = false
      if (this.pending) void this.drain()
    }
  }
}
