/**
 * 项目配置页的卡片外壳。
 *
 * 一块配置一个卡片：标题 + 一行说明 + 右侧动作 + 内容。说明文字只解释
 * 「这块配置是什么、什么时候会用到」，不复述字段名——字段名在内容里。
 */

import type { ReactNode } from "react"

import { cn } from "cn"

export type SectionCardProps = {
  title: string
  description?: ReactNode
  /** 右侧动作区；窄屏时折到标题下方，不压缩标题。 */
  actions?: ReactNode
  children: ReactNode
  className?: string
  bodyClassName?: string
}

export function SectionCard({
  title,
  description,
  actions,
  children,
  className,
  bodyClassName,
}: SectionCardProps) {
  return (
    <section
      className={cn(
        "overflow-hidden rounded-xl border border-border bg-background shadow-xs",
        className
      )}
    >
      <header className="flex flex-wrap items-start justify-between gap-x-3 gap-y-1.5 border-b border-border/70 px-4 py-2.5">
        <div className="min-w-0">
          <h2 className="m-0 text-[13px] leading-tight font-semibold text-foreground">
            {title}
          </h2>
          {description ? (
            <p className="mt-1 mb-0 text-[11px] leading-relaxed text-muted-foreground">
              {description}
            </p>
          ) : null}
        </div>
        {actions ? (
          <div className="flex shrink-0 flex-wrap items-center gap-1.5">{actions}</div>
        ) : null}
      </header>
      <div className={cn("px-4 py-3", bodyClassName)}>{children}</div>
    </section>
  )
}

export type FactRowProps = {
  label: string
  children: ReactNode
  /** 值是否允许折行（长路径）；默认单行截断。 */
  wrap?: boolean
  className?: string
}

/** 两列事实行：左侧标签、右侧值。只读、不参与交互。 */
export function FactRow({ label, children, wrap = false, className }: FactRowProps) {
  return (
    <div
      className={cn(
        "flex items-baseline justify-between gap-3 text-[12px]",
        className
      )}
    >
      <span className="shrink-0 text-muted-foreground/70">{label}</span>
      <span
        className={cn(
          "min-w-0 text-right text-foreground/90",
          wrap ? "break-all" : "truncate"
        )}
      >
        {children}
      </span>
    </div>
  )
}
