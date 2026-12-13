/**
 * 文件内容按需读取与缓存。
 *
 * 基线里只有用例行/YAML group，没有源码全文；代码面板与 YAML 面板打开时
 * 才通过 `fs.readText` 取回。缓存按工作区命名空间分桶：切换项目时整体清空，
 * 避免同一个相对路径读到上一个项目的源码；内容是否刷新由调用方传入的
 * `reloadKey`（该域的投影版本）决定，不再伪造一个不存在的内容 hash。
 */

import type { FileContent } from "./types"

/**
 * 根 id；`undefined` 表示按项目相对路径解析（推荐），
 * 显式传字符串时按该根的相对路径读取。
 */
export type FileRoot = string | undefined

export type FileSourceLoader = (root: FileRoot, path: string) => Promise<FileContent>

const MAX_ENTRIES = 64
const MAX_BYTES = 8 * 1024 * 1024

interface Entry {
  content: FileContent
  usedAt: number
}

interface Pending {
  promise: Promise<FileContent>
  token: number
}

export class FileSourceCache {
  private readonly entries = new Map<string, Entry>()
  private readonly inflight = new Map<string, Pending>()
  private readonly tokens = new Map<string, number>()
  private readonly loader: FileSourceLoader
  private namespace = ""
  private bytes = 0
  private clock = 0
  private ticket = 0

  constructor(loader: FileSourceLoader) {
    this.loader = loader
  }

  /** 切换到另一个工作区/根作用域；命名空间变化时丢弃所有缓存。 */
  setNamespace(namespace: string): void {
    if (namespace === this.namespace) return
    this.namespace = namespace
    this.clear()
  }

  private key(root: FileRoot, path: string): string {
    return `${this.namespace}\u0000${root ?? ""}\u0000${path}`
  }

  peek(root: FileRoot, path: string): FileContent | null {
    const entry = this.entries.get(this.key(root, path))
    if (!entry) return null
    entry.usedAt = ++this.clock
    return entry.content
  }

  async load(root: FileRoot, path: string): Promise<FileContent> {
    if (!path) throw new Error("路径为空")
    const cached = this.peek(root, path)
    if (cached) return cached
    const key = this.key(root, path)
    const pending = this.inflight.get(key)
    if (pending) return pending.promise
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
    this.inflight.set(key, { promise: task, token })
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
