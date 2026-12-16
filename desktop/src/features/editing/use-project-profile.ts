/**
 * 当前项目的引擎 profile（`readonly / runner / authoring / full`）。
 *
 * 直接取 `workspace.open` 返回的 `engine.profile`：工作区状态在切换项目时会
 * 先清空旧引擎，因此不需要额外请求 `project.info`，也不需要按时间缓存。
 * 项目没有可用引擎时为 `null`，调用方按只读处理。
 */

import type { EngineProfile } from "@/lib/engine-profile"
import { useWorkspaceState } from "@/features/workspace/store"

export interface ProjectProfileState {
  profile: EngineProfile | null
}

export function useProjectProfile(): ProjectProfileState {
  const { engine } = useWorkspaceState()
  return { profile: engine?.profile ?? null }
}
