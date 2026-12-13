/**
 * 用例列表整页门：还没到「看列表」这一步时的提示与出口。
 *
 * 文案与动作来自 `lib/case-empty.ts`（纯函数），这里只管图标、排版与回调绑定；
 * 缺回调的动作不渲染，避免给出点了没反应的按钮。
 */

import { InfoIcon, LoaderCircleIcon, TriangleAlertIcon } from "lucide-react"

import { Button } from "@/components/ui/button"

import type { CaseGateActionKind, CaseGateNotice } from "../lib/case-empty"

export type CasesGateProps = {
  notice: CaseGateNotice
  mode: "pending" | "failed" | "untrusted" | "no-engine" | "no-cases"
  onRetry?: () => void
  onOpenProjects?: () => void
}

const HANDLERS: Record<CaseGateActionKind, keyof CasesGateProps> = {
  retry: "onRetry",
  projects: "onOpenProjects",
}

export function CasesGate({
  notice,
  mode,
  onRetry,
  onOpenProjects,
}: CasesGateProps) {
  const handlers: Record<CaseGateActionKind, (() => void) | undefined> = {
    retry: onRetry,
    projects: onOpenProjects,
  }
  const actions = notice.actions.filter(
    (action) => HANDLERS[action.kind] && handlers[action.kind]
  )
  const failed = mode === "failed"
  const warn = mode === "untrusted"

  return (
    <div
      role={failed ? "alert" : "status"}
      aria-live="polite"
      className="absolute inset-0 z-20 flex flex-col items-center justify-center gap-2 bg-background/95 px-6 text-center text-xs text-muted-foreground"
    >
      {mode === "pending" ? (
        <LoaderCircleIcon
          className="size-5 animate-spin text-muted-foreground/70"
          aria-hidden="true"
        />
      ) : failed ? (
        <TriangleAlertIcon className="size-5 text-destructive" aria-hidden="true" />
      ) : warn ? (
        <TriangleAlertIcon
          className="size-5 text-amber-600 dark:text-amber-400"
          aria-hidden="true"
        />
      ) : (
        <InfoIcon className="size-5 text-muted-foreground/70" aria-hidden="true" />
      )}
      <strong className="font-medium text-foreground/80">{notice.title}</strong>
      <span className="max-w-[54ch]">{notice.body}</span>
      {notice.path ? (
        <code
          className="max-w-full truncate rounded bg-muted/60 px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground/80"
          title={notice.path}
        >
          {notice.path}
        </code>
      ) : null}
      {notice.note ? (
        <span className="max-w-[54ch] text-muted-foreground/70">{notice.note}</span>
      ) : null}
      {actions.length > 0 ? (
        <div className="mt-1 flex items-center gap-1.5">
          {actions.map((action) => (
            <Button
              key={action.kind}
              type="button"
              variant="outline"
              size="sm"
              className="h-7 text-xs"
              onClick={handlers[action.kind]}
            >
              {action.label}
            </Button>
          ))}
        </div>
      ) : null}
    </div>
  )
}
