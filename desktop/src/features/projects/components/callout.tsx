/**
 * 页面内的提示条。
 *
 * 四种语义固定：ok（已就绪）/ warn（可继续但有隐患）/ error（必须处理）/
 * info（说明）。颜色只用 index.css 里的 success / warning / destructive token，
 * 不在页面里手写十六进制，深浅色主题自动跟随。
 */

import type { ReactNode } from "react"

import {
  CircleCheckIcon,
  CircleXIcon,
  InfoIcon,
  TriangleAlertIcon,
  type LucideIcon,
} from "lucide-react"

import { cn } from "cn"

export type CalloutTone = "ok" | "warn" | "error" | "info"

const TONE_BOX: Record<CalloutTone, string> = {
  ok: "border-success-border bg-success-soft",
  warn: "border-warning-border bg-warning-soft",
  error: "border-destructive/30 bg-destructive/10",
  info: "border-border bg-muted/40",
}

const TONE_TEXT: Record<CalloutTone, string> = {
  ok: "text-success",
  warn: "text-warning",
  error: "text-destructive",
  info: "text-muted-foreground",
}

const TONE_ICON: Record<CalloutTone, LucideIcon> = {
  ok: CircleCheckIcon,
  warn: TriangleAlertIcon,
  error: CircleXIcon,
  info: InfoIcon,
}

export type CalloutProps = {
  tone?: CalloutTone
  title?: ReactNode
  children?: ReactNode
  /** 右下角的操作（按钮组），提示条本身不承担主行动。 */
  action?: ReactNode
  className?: string
}

export function Callout({ tone = "info", title, children, action, className }: CalloutProps) {
  const Icon = TONE_ICON[tone]
  return (
    <div
      className={cn(
        "flex items-start gap-2 rounded-lg border px-2.5 py-2",
        TONE_BOX[tone],
        className
      )}
    >
      <Icon
        className={cn("mt-px size-3.5 shrink-0", TONE_TEXT[tone])}
        aria-hidden="true"
      />
      <div className="min-w-0 flex-1">
        {title ? (
          <p className={cn("m-0 text-[12px] font-medium", TONE_TEXT[tone])}>{title}</p>
        ) : null}
        {children ? (
          <div className="text-[11.5px] leading-relaxed text-foreground/80">{children}</div>
        ) : null}
      </div>
      {action ? <div className="shrink-0 self-center">{action}</div> : null}
    </div>
  )
}
