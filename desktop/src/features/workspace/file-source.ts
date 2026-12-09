/**
 * 文件内容按需读取与缓存。
 *
 * 基线里只有用例行/YAML group，没有源码全文；代码面板与 YAML 面板打开时
 * 才通过 `fs.readText` 取回，并按内容版本缓存。文件在磁盘上变化（cases/delta
 * 里的 sourceHash 变了）时，hook 会重新读取。
 */

import type { FileContent } from "./types"

export type FileRoot = "engine" | "project"

export type FileSourceLoader = (root: FileRoot, path: string) => Promise<FileContent>

export interface FileSourceResult {
  content: FileContent | null
  error: string | null
}

interface Entry {
  content: FileContent
  usedAt: number
}

interface Pending {
  /** Semantic version the in-flight read was started for, if known. */
  version: string | null
  promise: Promise<FileContent>
  token: number
}

const MAX_ENTRIES = 64
const MAX_BYTES = 8 * 1024 * 1024

export class FileSourceCache {
  private readonly entries = new Map<string, Entry>()
  private readonly inflight = new Map<string, Pending>()
  private readonly tokens = new Map<string, number>()
  private readonly loader: FileSourceLoader
  private bytes = 0
  private clock = 0
  private ticket = 0

  constructor(loader: FileSourceLoader) {
    this.loader = loader
  }

  private key(root: FileRoot, path: string): string {
    return `${root}:${path}`
  }

  peek(root: FileRoot, path: string, expectedVersion?: string | null): FileContent | null {
    const entry = this.entries.get(this.key(root, path))
    if (!entry) return null
    if (expectedVersion && entry.content.version !== expectedVersion) return null
    entry.usedAt = ++this.clock
    return entry.content
  }

  async load(
    root: FileRoot,
    path: string,
    expectedVersion?: string | null
  ): Promise<FileContent> {
    if (!path) throw new Error("路径为空")
    const cached = this.peek(root, path, expectedVersion)
    if (cached) return cached
    const key = this.key(root, path)
    const pending = this.inflight.get(key)
    // Reuse only a read started for the same content version. Reusing a v1
    // request for a v2 file made "reload after edit" return stale text.
    if (pending && (!expectedVersion || pending.version === expectedVersion)) {
      return pending.promise
    }
    const token = ++this.ticket
    const task = this.loader(root, path)
      .then((content) => {
        // A newer read for the same path wins; do not let an older response
        // overwrite the cache after it has been superseded.
        if (this.tokens.get(key) === token) {
          this.store(key, content)
          this.tokens.delete(key)
        }
        return content
      })
      .finally(() => {
        if (this.inflight.get(key)?.token === token) this.inflight.delete(key)
      })
    this.tokens.set(key, token)
    this.inflight.set(key, { version: expectedVersion ?? null, promise: task, token })
    return task
  }

  invalidate(root: FileRoot, path: string): void {
    const key = this.key(root, path)
    this.tokens.delete(key)
    this.inflight.delete(key)
    const entry = this.entries.get(key)
    if (entry) {
      this.bytes -= entry.content.size
      this.entries.delete(key)
    }
  }

  clear(): void {
    this.entries.clear()
    this.inflight.clear()
    this.tokens.clear()
    this.bytes = 0
  }

  size(): number {
    return this.entries.size
  }

  private store(key: string, content: FileContent): void {
    const existing = this.entries.get(key)
    if (existing) this.bytes -= existing.content.size
    this.entries.set(key, { content, usedAt: ++this.clock })
    this.bytes += content.size
    while (this.entries.size > MAX_ENTRIES || this.bytes > MAX_BYTES) {
      let oldestKey: string | null = null
      let oldest = Number.POSITIVE_INFINITY
      for (const [candidate, entry] of this.entries) {
        if (entry.usedAt < oldest) {
          oldest = entry.usedAt
          oldestKey = candidate
        }
      }
      if (!oldestKey) break
      const evicted = this.entries.get(oldestKey)
      if (evicted) this.bytes -= evicted.content.size
      this.entries.delete(oldestKey)
    }
  }
}
