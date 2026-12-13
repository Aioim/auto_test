import { SparklesIcon } from "lucide-react"

import { BrandMark } from "@/components/brand-mark"
import {
  WindowTitleBar,
  type TitleBarAction,
} from "@/components/window-title-bar"
import { ProjectSwitcher } from "@/features/projects/components/project-switcher"
import type { RecentProject } from "@/features/workspace/client"

export type AppTitlebarProps = {
  /** 当前可见页面的 AI 面板 id；项目配置页 / 运行中心没有面板，传 undefined 隐藏入口。 */
  aiPanelId?: string
  aiOpen: boolean
  onToggleAi?: () => void
  /** 打开项目配置页（项目下拉里的“管理项目配置”）。 */
  onOpenProjects: () => void
  /** 最近项目列表；读取与打开都在 App，标题栏只负责展示与回调。 */
  projects: RecentProject[]
  currentProject: string | null
  onSelectProject: (path: string, name: string) => void
  onAddProject: () => void
}

/**
 * 全局标题栏：品牌 / 项目 / 通知 / AI 助手。
 *
 * 各页面共用同一个标题栏，切换左侧导航时不重建、不换布局；
 * 项目名称处是下拉：切换当前项目、添加项目、进入项目配置页。
 * 全局搜索已按产品要求移除（列表内搜索仍保留在工具栏）。
 */
export function AppTitlebar({
  aiPanelId,
  aiOpen,
  onToggleAi,
  onOpenProjects,
  projects,
  currentProject,
  onSelectProject,
  onAddProject,
}: AppTitlebarProps) {
  // 没有通知中心：标题栏只保留 AI 面板入口，不摆一个永远亮着的铃铛。
  const actions: TitleBarAction[] = []

  if (onToggleAi && aiPanelId) {
    actions.push({
      id: "ai-panel",
      label: "AI 助手",
      icon: SparklesIcon,
      active: aiOpen,
      onSelect: onToggleAi,
      shortcut: "Ctrl J",
      controls: aiPanelId,
    })
  }

  return (
    <WindowTitleBar
      showSidebarToggle={false}
      actions={actions}
      leading={
        <div className="case-brand-leading">
          <BrandMark />
          <span className="case-brand-name items-baseline gap-1 text-xs font-semibold tracking-tight">
            AutoTest
            <span className="font-normal text-muted-foreground">Studio</span>
          </span>
          <span className="case-brand-beta h-[18px] items-center rounded border border-border bg-background px-1 text-xs font-semibold tracking-widest text-muted-foreground">
            BETA
          </span>
          <span className="mx-1 h-4 w-px bg-border" aria-hidden="true" />
          <ProjectSwitcher
            recent={projects}
            current={currentProject}
            onSelectProject={onSelectProject}
            onAddProject={onAddProject}
            onOpenProjects={onOpenProjects}
          />
        </div>
      }
    />
  )
}
