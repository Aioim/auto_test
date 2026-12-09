/** React 侧的按需文件读取 hook。 */

import * as React from "react"

import { readText } from "./client"
import { FileSourceCache, type FileRoot } from "./file-source"
import type { FileContent } from "./types"

const fileSourceCache = new FileSourceCache(readText)

export type FileSourceStatus = "idle" | "loading" | "ready" | "error"

export interface UseFileSourceResult {
  status: FileSourceStatus
  content: FileContent | null
  error: string | null
  reload: () => void
}

/**
 * 读取一个文件的全文；`expectedVersion` 是语义单元的内容 hash。
 *
 * 版本变化（文件被编辑且增量已到达）会触发重新读取；失败保留错误信息，
 * 由面板显示并允许重试，不静默回退到旧内容。
 */
export function useFileSource(
  root: FileRoot,
  path: string | null,
  expectedVersion?: string | null
): UseFileSourceResult {
  const [status, setStatus] = React.useState<FileSourceStatus>(path ? "loading" : "idle")
  const [content, setContent] = React.useState<FileContent | null>(null)
  const [error, setError] = React.useState<string | null>(null)
  const [nonce, setNonce] = React.useState(0)

  React.useEffect(() => {
    if (!path) {
      setStatus("idle")
      setContent(null)
      setError(null)
      return
    }
    let cancelled = false
    setStatus("loading")
    setError(null)
    void fileSourceCache
      .load(root, path, expectedVersion ?? null)
      .then((next) => {
        if (cancelled) return
        setContent(next)
        setStatus("ready")
      })
      .catch((reason: unknown) => {
        if (cancelled) return
        setContent(null)
        setStatus("error")
        setError(reason instanceof Error ? reason.message : "读取失败")
      })
    return () => {
      cancelled = true
    }
  }, [root, path, expectedVersion, nonce])

  const reload = React.useCallback(() => {
    // Drop the cached text (and any in-flight read): without this, retry hit
    // the old content until the semantic version happened to change.
    if (path) fileSourceCache.invalidate(root, path)
    setNonce((value) => value + 1)
  }, [root, path])

  return { status, content, error, reload }
}
