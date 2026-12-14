import * as React from "react"
import type { LucideIcon } from "lucide-react"
import { PanelLeftIcon } from "lucide-react"

import { Button } from "@/components/ui/button"
import { useSidebar } from "@/components/ui/sidebar"
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip"
import {
  initializeWindowChrome,
  retryWindowChrome,
  type WindowChromeMode,
} from "@/lib/window-chrome"

/** 与 32px 标题栏同高、直角，贴近原生窗口按钮。 */
const WINDOW_TITLEBAR_BUTTON_CLASS = "size-8 rounded-none relative"

/**
 * 标题栏按钮的声明式描述。
 *
 * 新增按钮只需往 `WindowTitleBar` 的 `actions` 数组里加一项；
 * 窗口的最小化 / 最大化 / 关闭由 tauri-plugin-decoration 绘制，不在 React 里实现。
 */
export type TitleBarAction = {
  /** 唯一 id，用于 React key 与调试 */
  id: string
  /** 无障碍名称，同时作为 tooltip 文案 */
  label: string
  icon: LucideIcon
  onSelect?: () => void
  /** 激活态：例如 AI 面板已展开、设置已打开 */
  active?: boolean
  /** tooltip 里展示的快捷键，如 "Ctrl J" */
  shortcut?: string
  /** 按钮控制的元素 id，用于 aria-controls */
  controls?: string
  /** 右上角红点，用于通知等未读提示 */
  indicator?: boolean
  /** 暂不可用：保留按钮位置与 tooltip，但不响应点击 */
  disabled?: boolean
}

function TitleBarButton({ action }: { action: TitleBarAction }) {
  const Icon = action.icon
  const disabled = action.disabled === true

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          aria-label={action.label}
          aria-pressed={action.active}
          aria-disabled={disabled || undefined}
          aria-controls={action.controls}
          onClick={disabled ? undefined : action.onSelect}
          className={`${WINDOW_TITLEBAR_BUTTON_CLASS} text-sidebar-foreground/70 hover:bg-sidebar-accent hover:text-sidebar-foreground aria-pressed:bg-sidebar-accent aria-pressed:text-foreground aria-disabled:opacity-45 aria-disabled:hover:bg-transparent aria-disabled:hover:text-sidebar-foreground/70`}
        >
          <Icon className="size-4" aria-hidden="true" />
          {action.indicator ? (
            <span
              aria-hidden="true"
              className="pointer-events-none absolute top-1.5 right-1.5 size-1.5 rounded-full bg-red-500 shadow-[0_0_0_1.5px_var(--sidebar)]"
            />
          ) : null}
        </Button>
      </TooltipTrigger>
      <TooltipContent side="bottom">
        {action.label}
        {disabled ? (
          <span className="text-background/70">（当前页面暂不可用）</span>
        ) : null}
        {action.shortcut ? (
          <kbd
            data-slot="kbd"
            className="rounded-sm bg-background/20 px-1 font-sans text-xs text-background/90"
          >
            {action.shortcut}
          </kbd>
        ) : null}
      </TooltipContent>
    </Tooltip>
  )
}

export type WindowTitleBarProps = {
  /** 标题栏文案，通常放应用名或当前页面名；省略时只渲染 leading / actions */
  title?: string
  /** 侧栏开关之后、标题之前的自定义内容（品牌、项目切换、页面标识等） */
  leading?: React.ReactNode
  /** 右侧按钮区；追加按钮只改这里 */
  actions?: TitleBarAction[]
  /** 右侧按钮区之前的自定义内容（例如全局搜索框） */
  beforeActions?: React.ReactNode
  /** 右侧自定义内容（下拉菜单、头像等），排在 actions 之后 */
  children?: React.ReactNode
  /** 是否在标题栏左侧渲染导航开合按钮；用例页开关已移到侧栏底部 */
  showSidebarToggle?: boolean
}

/**
 * 应用内窗口标题栏。
 *
 * 窗口保留原生装饰启动，前端挂载后调用 `initializeWindowChrome()` 激活
 * `tauri-plugin-decoration`：插件移除原生边框并绘制平台窗口控件（Windows 的
 * 最小化 / 最大化 / 关闭、macOS 的红绿灯），本组件只负责左侧导航、标题、
 * 拖动区与业务按钮。
 *
 * 只有空白拖动区带 `data-tauri-drag-region`，按钮不参与拖动；双击由插件处理为最大化。
 *
 * 两条标题栏的来历：激活失败时 Rust 会把原生标题栏还原并返回 `native`，此时本组件
 * 绝不能继续渲染自绘标题栏，否则系统标题栏与应用条会同时出现。因此只有
 * `mode === "custom"` 才渲染；`native` 先自动重试（偶发超时重启即可恢复），
 * 仍失败则整条让位给系统标题栏。
 */
export function WindowTitleBar({
  title,
  leading,
  actions,
  beforeActions,
  children,
  showSidebarToggle = true,
}: WindowTitleBarProps) {
  const { state, toggleSidebar } = useSidebar()
  const [mode, setMode] = React.useState<WindowChromeMode | "loading" | "failed">(
    "loading"
  )
  const [fullscreen, setFullscreen] = React.useState(false)

  React.useEffect(() => {
    let disposed = false
    let observer: MutationObserver | undefined
    let retryTimer: number | undefined

    const watchFullscreen = (controls: Element) => {
      const updateFullscreen = () => {
        setFullscreen(controls.hasAttribute("data-tauri-decoration-fullscreen"))
      }
      updateFullscreen()
      observer = new MutationObserver(updateFullscreen)
      observer.observe(controls, {
        attributes: true,
        attributeFilter: ["data-tauri-decoration-fullscreen"],
      })
    }

    const settle = (next: WindowChromeMode) => {
      setMode(next)
      if (next !== "custom") return
      const controls = document.querySelector(
        "[data-tauri-plugin-decoration-root]"
      )
      if (controls) watchFullscreen(controls)
    }

    // 两个页面常驻挂载、各有一个标题栏；initializeWindowChrome 内部做了模块级去重，
    // StrictMode 重放 effect 也不会重复激活。
    const activate = async () => {
      for (let attempt = 0; attempt < 2; attempt += 1) {
        const next = await (attempt === 0
          ? initializeWindowChrome()
          : retryWindowChrome())
        if (disposed) return
        if (next !== "native" || attempt === 1) {
          settle(next)
          return
        }
        // 回退原生：多半是首帧抖动导致激活超时，等一拍再试一次。
        await new Promise<void>((resolve) => {
          retryTimer = window.setTimeout(resolve, 600)
        })
        if (disposed) return
      }
    }

    void activate().catch(() => {
      if (!disposed) setMode("failed")
    })

    return () => {
      disposed = true
      observer?.disconnect()
      if (retryTimer !== undefined) window.clearTimeout(retryTimer)
    }
  }, [])

  if (mode === "failed") {
    return (
      <p
        role="alert"
        className="shrink-0 border-b border-sidebar-border bg-sidebar px-3 py-1 text-xs text-destructive"
      >
        窗口界面初始化失败，请重新打开应用。
      </p>
    )
  }

  // 纯浏览器预览（vite dev / 截图回归）没有原生窗口边框，照常渲染自绘条；
  // 只有真正回退到原生标题栏（native）或还在激活中（loading）才让位。
  if (mode !== "custom" && mode !== "browser") return null

  if (fullscreen) return null

  const collapsed = state === "collapsed"

  return (
    <header
      aria-label="窗口标题栏"
      className="window-chrome flex shrink-0 items-center bg-sidebar text-sidebar-foreground print:hidden"
    >
      <div className="flex min-w-0 items-center gap-1">
        {showSidebarToggle ? (
          <Button
            variant="ghost"
            size="icon-sm"
            className={WINDOW_TITLEBAR_BUTTON_CLASS}
            aria-label={collapsed ? "展开导航" : "收起导航"}
            title={collapsed ? "展开导航" : "收起导航"}
            onClick={toggleSidebar}
          >
            <PanelLeftIcon className="size-4" aria-hidden="true" />
          </Button>
        ) : null}
        {leading}
        {title ? (
          <span className="truncate text-xs font-medium">{title}</span>
        ) : null}
      </div>

      {/* 只有空白区可拖动：按钮区不参与拖动，双击标题区由窗口装饰处理为最大化。 */}
      <div data-tauri-drag-region className="min-w-0 flex-1 self-stretch" />

      <div className="flex h-full items-center">
        {beforeActions}
        {actions?.map((action) => (
          <TitleBarButton key={action.id} action={action} />
        ))}
        {children}
      </div>
    </header>
  )
}
