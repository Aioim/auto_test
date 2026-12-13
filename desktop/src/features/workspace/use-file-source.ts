/** React 侧的按需文件读取 hook。 */

import * as React from "react"

import { readText } from "./client"
import { FileSourceCache, type FileRoot } from "./file-source"
import type { FileContent } from "./types"

const fileSourceCache = new FileSourceCache((root, path) => readText(path, root))

/** 工作区切换时清空缓存：缓存按内容缓存，不跨项目复用。 */
export function resetFileSourceCache(namespace = ""): void {
  fileSourceCache.setNamespace(namespace)
  fileSourceCache.clear()
}

export type FileSourceStatus = "idle" | "loading" | "ready" | "error"

export interface UseFileSourceResult {
  status: FileSourceStatus
  content: FileContent | null
  error: string | null
  reload: () => void
}

/**
 * 读取一个文件的全文。
 *
 * `reloadKey` 是该域的投影版本（`cases` / `data` 的 version）：推送到来后
 * 版本变化会重新读取，因此面板不会停在旧内容。传 `null` 表示无需跟随。
 */
export function useFileSource(
  root: FileRoot,
  path: string | null,
  reloadKey?: string | number | null
): UseFileSourceResult {
  const [status, setStatus] = React.useState<FileSourceStatus>(path ? "loading" : "idle")
  const [content, setContent] = React.useState<FileContent | null>(null)
  const [error, setError] = React.useState<string | null>(null)
  const [nonce, setNonce] = React.useState(0)
  // 上一次实际发起读取时的（路径, 版本）：`reloadKey` 变了说明投影已经有了
  // 新内容，此时必须先清掉缓存，否则 `load()` 会直接命中旧条目——版本号变了
  // 却读到旧文本，面板永远停在旧内容上。
  const lastLoad = React.useRef<{ path: string | null; key: unknown } | null>(
    null
  )

  React.useEffect(() => {
    if (!path) {
      setStatus("idle")
      setContent(null)
      setError(null)
      lastLoad.current = { path, key: reloadKey }
      return
    }
    const previous = lastLoad.current
    // 版本变了就必须重读，不管路径是否切换过：缓存的是「某个版本下的内容」。
    if (previous && previous.key !== reloadKey) {
      fileSourceCache.invalidate(root, path)
    }
    lastLoad.current = { path, key: reloadKey }
    let cancelled = false
    setStatus("loading")
    setError(null)
    void fileSourceCache
      .load(root, path)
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
  }, [root, path, reloadKey, nonce])

  const reload = React.useCallback(() => {
    // Drop the cached text (and any in-flight read): without this, retry hit
    // the old content until the file version happened to change.
    if (path) fileSourceCache.invalidate(root, path)
    setNonce((value) => value + 1)
  }, [root, path])

  return { status, content, error, reload }
}

/**
 * 按需读取一次文件全文，和 `useFileSource` 共用同一个缓存条目。
 *
 * 编辑器和面板里的只读片段读的是同一份文件：走同一个缓存，一次挂载只发一次
 * `fs.readText`。`fresh` 只给「重新读取 / 放弃我的改动」用。
 */
export function loadFileContent(
  path: string,
  options: { fresh?: boolean } = {}
): Promise<FileContent> {
  if (options.fresh) fileSourceCache.invalidate(undefined, path)
  return fileSourceCache.load(undefined, path)
}
