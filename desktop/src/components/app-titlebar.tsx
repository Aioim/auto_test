import {
  BellIcon,
  ChevronDownIcon,
  FolderIcon,
  SparklesIcon,
} from "lucide-react"

import { BrandMark } from "@/components/brand-mark"
import {
  WindowTitleBar,
  type TitleBarAction,
} from "@/components/window-title-bar"

export type AppTitlebarProps = {
  /** 当前可见页面的 AI 面板 id，供 aria-controls 与焦点归还使用。 */
  aiPanelId: string
  aiOpen: boolean
  onToggleAi: () => void
  onRepo: () => void
  onNotify: () => void
}

/**
 * 全局标题栏：品牌 / 项目 / 通知 / AI 助手。
 *
 * 两个页面共用同一个标题栏，切换左侧导航时不重建、不换布局；
 * 全局搜索已按产品要求移除（列表内搜索仍保留在工具栏）。
 */
export function AppTitlebar({
  aiPanelId,
  aiOpen,
  onToggleAi,
  onRepo,
  onNotify,
}: AppTitlebarProps) {
  const actions: TitleBarAction[] = [
    {
      id: "notifications",
      label: "通知",
      icon: BellIcon,
      onSelect: onNotify,
      indicator: true,
    },
    {
      id: "ai-panel",
      label: "AI 助手",
      icon: SparklesIcon,
      active: aiOpen,
      onSelect: onToggleAi,
      shortcut: "Ctrl J",
      controls: aiPanelId,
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
          <span className="mx-1 h-4 w-px bg-border" aria-hidden="true" />
          <button
            type="button"
            onClick={onRepo}
            title="切换项目"
            className="inline-flex h-6 items-center gap-1.5 rounded-md px-1.5 text-[13px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <FolderIcon className="size-3.5" aria-hidden="true" />
            auto_test
            <ChevronDownIcon
              className="size-3 text-muted-foreground/60"
              aria-hidden="true"
            />
          </button>
        </div>
      }
    />
  )
}
