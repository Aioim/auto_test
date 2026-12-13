/**
 * 最近项目（sidecar 状态文件），替代 localStorage 的 `autotest.project-config.v2`。
 *
 * 应用启动时用它决定要打开哪个项目：`current` 就是上次打开的项目根。
 * 读取失败时 `current` 同样是 null，但 `error` 非空——「没有项目」和
 * 「读不到项目」必须由外壳分开显示，否则会拿通道故障去要求用户新增项目。
 */

import * as React from "react"

import {
  recentProjects,
  toWorkspaceFailure,
  type RecentProject,
} from "./client"
import type { WorkspaceFailure } from "./types"

export interface RecentProjectsState {
  recent: RecentProject[]
  current: string | null
  loading: boolean
  /** 读取最近项目失败的原因；null 表示读取成功（可能只是没有项目）。 */
  error: WorkspaceFailure | null
  refresh: () => void
}

export function useRecentProjects(): RecentProjectsState {
  const [recent, setRecent] = React.useState<RecentProject[]>([])
  const [current, setCurrent] = React.useState<string | null>(null)
  const [error, setError] = React.useState<WorkspaceFailure | null>(null)
  const [loading, setLoading] = React.useState(true)
  const [nonce, setNonce] = React.useState(0)

  React.useEffect(() => {
    let cancelled = false
    setLoading(true)
    void recentProjects()
      .then((result) => {
        if (cancelled) return
        setRecent(result.recent)
        setCurrent(result.current)
        setError(null)
      })
      .catch((reason: unknown) => {
        if (cancelled) return
        setRecent([])
        setCurrent(null)
        setError(toWorkspaceFailure(reason))
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [nonce])

  const refresh = React.useCallback(() => setNonce((value) => value + 1), [])

  return { recent, current, loading, error, refresh }
}
