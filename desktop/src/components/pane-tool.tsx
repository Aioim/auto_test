/**
 * 面板标题栏（`.pane-head`）里的图标按钮。
 *
 * 用例代码面板和 YAML 源面板本来各写了一份，结果同一颗「自动换行」在两边长得
 * 不一样：用例页开启时有绿色状态点，数据页只有一层底色；窄列时数据页还会把
 * 换行按钮藏掉。同类操作必须是同一颗按钮，所以按钮本体只留这一份实现：
 * 谁用谁传 `label` / `active` / `dot`，样式和交互不再各写一遍。
 */

import * as React from "react"
import { cn } from "cn"

export type PaneToolProps = {
  label: string
  /** 当前处于「已开启」状态（如遮罩中、换行中），给一层底色。 */
  active?: boolean
  pressed?: boolean
  /** 开启时在图标右上角叠一个绿色状态点；关闭时不显示。 */
  dot?: boolean
  onClick: () => void
  className?: string
  children: React.ReactNode
}

export function PaneTool({
  label,
  active = false,
  pressed,
  dot = false,
  onClick,
  className,
  children,
}: PaneToolProps) {
  return (
    <button
      type="button"
      aria-label={label}
      aria-pressed={pressed}
      title={label}
      onClick={onClick}
      className={cn(
        "grid size-6 shrink-0 place-items-center rounded text-muted-foreground/70 transition-colors hover:bg-muted hover:text-foreground",
        active && "bg-muted text-foreground",
        className
      )}
    >
      <span className="relative inline-flex items-center justify-center">
        {children}
        {dot && pressed ? (
          <span
            className="pointer-events-none absolute -top-0.5 -right-0.5 size-1.5 rounded-full bg-emerald-500 ring-1 ring-background"
            aria-hidden="true"
          />
        ) : null}
      </span>
    </button>
  )
}
