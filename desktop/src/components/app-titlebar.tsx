import { PlayIcon, SparklesIcon } from "lucide-react"

import { BrandMark } from "@/components/brand-mark"
import {
  WindowTitleBar,
  type TitleBarAction,
} from "@/components/window-title-bar"

export type AppTitlebarProps = {
  /** 当前可见页面的 AI 面板 id；项目配置页 / 运行中心没有面板，传 undefined 时按钮置灰。 */
  aiPanelId?: string
  aiOpen: boolean
  onToggleAi?: () => void
  /** 当前是否在运行中心，用于标题栏入口的高亮状态。 */
  runsActive: boolean
  onOpenRuns: () => void
}

/**
 * 全局标题栏：品牌 / 运行中心 / AI 助手。
 *
 * 各页面共用同一个标题栏，切换左侧导航时不重建、不换布局；
 * 项目切换在左侧导航顶部（见 `AppSidebar`），标题栏不再重复占位。
 * 全局搜索已按产品要求移除（列表内搜索仍保留在工具栏）。
 *
 * 运行中心与 AI 入口固定在右侧窗口控件（最小化）左边，四个页面都渲染；
 * 当前页面没有 AI 面板时保留入口但置灰，避免按钮随页面切换忽隐忽现。
 */
export function AppTitlebar({
  aiPanelId,
  aiOpen,
  onToggleAi,
  runsActive,
  onOpenRuns,
}: AppTitlebarProps) {
  const aiAvailable = Boolean(aiPanelId && onToggleAi)
  // 没有通知中心：只保留运行中心与 AI 入口，不摆一个永远亮着的铃铛。
  const actions: TitleBarAction[] = [
    {
      id: "runs",
      label: "运行中心",
      icon: PlayIcon,
      active: runsActive,
      onSelect: onOpenRuns,
    },
    {
      id: "ai-panel",
      label: "AI 助手",
      icon: SparklesIcon,
      active: aiAvailable && aiOpen,
      onSelect: aiAvailable ? onToggleAi : undefined,
      disabled: !aiAvailable,
      shortcut: aiAvailable ? "Ctrl J" : undefined,
      controls: aiAvailable ? aiPanelId : undefined,
    },
  ]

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
        </div>
      }
    />
  )
}
