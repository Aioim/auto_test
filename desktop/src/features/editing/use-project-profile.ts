/**
 * 当前项目的引擎 profile（`readonly / runner / authoring / full`）。
 *
 * 页面门控只认这一个值：`project.info` 由宿主算出，前端不重算能力。
 * 项目未绑定引擎时为 `null`，调用方按只读处理。
 *
 * 缓存按 `workspaceId` 分桶：切项目后不能继续用上一个项目的 profile
 * （之前只按时间缓存，切换后 5 秒内的门控是错的）。
 */

import * as React from "react"

import type { EngineProfile } from "@/lib/engine-profile"
import { getProjectInfo } from "@/features/workspace/client"
import { useWorkspaceState } from "@/features/workspace/store"

export interface ProjectProfileState {
  profile: EngineProfile | null
  engineId: string | null
  trusted: boolean
  loading: boolean
  refresh: () => void
}

interface CacheEntry {
  workspaceId: string | null
  at: number
  value: Omit<ProjectProfileState, "loading" | "refresh">
}

const CACHE_TTL_MS = 5_000
let cache: CacheEntry | null = null

/** 多个面板同时挂载时只发一次 `project.info`（面板可能在列表里重复出现）。 */
function cachedProfile(
  workspaceId: string | null
): Promise<Omit<ProjectProfileState, "loading" | "refresh">> {
  if (
    cache !== null &&
    cache.workspaceId === workspaceId &&
    Date.now() - cache.at < CACHE_TTL_MS
  ) {
    return Promise.resolve(cache.value)
  }
  return getProjectInfo().then((info) => {
    const profile =
      info.project?.engine?.profile ?? info.engine?.profile ?? null
    const value = {
      profile: profile as EngineProfile | null,
      engineId: info.engine?.id ?? null,
      trusted: info.engine?.trusted ?? false,
    }
    cache = { workspaceId, at: Date.now(), value }
    return value
  })
}

export function invalidateProjectProfile(): void {
  cache = null
}

export function useProjectProfile(): ProjectProfileState {
  const { workspaceId } = useWorkspaceState()
  const [profile, setProfile] = React.useState<EngineProfile | null>(null)
  const [engineId, setEngineId] = React.useState<string | null>(null)
  const [trusted, setTrusted] = React.useState(false)
  const [loading, setLoading] = React.useState(true)
  const [nonce, setNonce] = React.useState(0)

  React.useEffect(() => {
    let cancelled = false
    setLoading(true)
    void cachedProfile(workspaceId)
      .then((info) => {
        if (cancelled) return
        setProfile(info.profile)
        setEngineId(info.engineId)
        setTrusted(info.trusted)
      })
      .catch(() => {
        if (cancelled) return
        setProfile(null)
        setEngineId(null)
        setTrusted(false)
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [nonce, workspaceId])

  const refresh = React.useCallback(() => {
    invalidateProjectProfile()
    setNonce((value) => value + 1)
  }, [])

  return { profile, engineId, trusted, loading, refresh }
}
