/**
 * 体检结果卡：`project.validate` 的逐项检查。
 *
 * 体检会真实探测工具链（`python --version` 等），因此只由用户显式触发，进页面
 * 不自动跑——和运行前体检同一原则，避免每次切页都 spawn 进程。
 */

import {
  CircleCheckIcon,
  CircleXIcon,
  LoaderCircleIcon,
  ShieldCheckIcon,
  TriangleAlertIcon,
} from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"

import { cn } from "cn"

import {
  groupChecks,
  summarizeChecks,
  type CheckKind,
  type CheckTone,
  type ProjectCheck,
} from "../lib/project-view"
import { Callout } from "./callout"
import { SectionCard } from "./section-card"

const GROUP_LABEL: Record<CheckKind, string> = {
  project: "项目",
  engine: "引擎",
  tool: "工具链",
  root: "根目录",
  git: "Git",
  other: "其他",
}

const TONE_ICON = {
  ok: CircleCheckIcon,
  warn: TriangleAlertIcon,
  error: CircleXIcon,
} as const

const TONE_TEXT: Record<CheckTone, string> = {
  ok: "text-success",
  warn: "text-warning",
  error: "text-destructive",
}

export type ValidationCardProps = {
  /** null 表示还没体检过。 */
  checks: ProjectCheck[] | null
  /** 体检结论（`project.validate.valid`）；没体检过为 null。 */
  valid: boolean | null
  busy: boolean
  /** 体检本身失败（通道错误等），与「检查项不通过」是两回事。 */
  error: string | null
  /** 上次体检的本地时刻，用完即弃，不落盘。 */
  checkedAt: string | null
  onValidate: () => void
  disabled?: boolean
}

export function ValidationCard({
  checks,
  valid,
  busy,
  error,
  checkedAt,
  onValidate,
  disabled = false,
}: ValidationCardProps) {
  const summary = checks ? summarizeChecks(checks) : null
  const groups = checks ? groupChecks(checks) : []

  return (
    <SectionCard
      title="体检"
      description="逐项检查引擎、解释器、工具链、根目录、旧项目文件与 Git；只读检查，不改动任何文件。"
      actions={
        <Button
          type="button"
          size="xs"
          variant={checks ? "ghost" : "outline"}
          disabled={disabled || busy}
          onClick={onValidate}
        >
          {busy ? (
            <LoaderCircleIcon className="size-3 animate-spin" aria-hidden="true" />
          ) : (
            <ShieldCheckIcon className="size-3" aria-hidden="true" />
          )}
          {busy ? "体检中…" : checks ? "重新体检" : "运行体检"}
        </Button>
      }
    >
      <div className="space-y-2.5">
        {error ? (
          <Callout tone="error" title="体检没有完成">
            {error}
          </Callout>
        ) : null}

        {!checks ? (
          <p className="m-0 text-[11px] leading-relaxed text-muted-foreground">
            还没有体检。点「运行体检」会真实探测工具链并逐个检查根目录是否可读，
            需要几秒；结果只保留在本次会话里。
          </p>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge
                variant={summary?.tone === "error" ? "destructive" : "outline"}
                className={cn(
                  "font-normal",
                  summary?.tone === "ok" &&
                    "border-success-border bg-success-soft text-success",
                  summary?.tone === "warn" &&
                    "border-warning-border bg-warning-soft text-warning"
                )}
              >
                {summary?.tone === "ok"
                  ? "全部通过"
                  : summary?.tone === "warn"
                    ? "有提示"
                    : "有问题"}
              </Badge>
              <span className="text-[11px] text-muted-foreground tabular-nums">
                {summary?.total ?? 0} 项 · 通过 {summary?.ok ?? 0} · 提示{" "}
                {summary?.warn ?? 0} · 错误 {summary?.error ?? 0}
              </span>
              {valid === false ? (
                <span className="text-[11px] text-destructive">整体结论：不通过</span>
              ) : null}
              {checkedAt ? (
                <span className="ml-auto text-[10px] text-muted-foreground/60">
                  {checkedAt}
                </span>
              ) : null}
            </div>

            {groups.map((group) => (
              <div key={group.kind}>
                <p className="mt-2 mb-1 text-[11px] font-medium text-foreground/80">
                  {GROUP_LABEL[group.kind]}
                </p>
                <ul className="m-0 space-y-0.5 p-0">
                  {group.checks.map((check) => {
                    const Icon = TONE_ICON[check.tone]
                    return (
                      <li key={check.name} className="flex items-start gap-1.5 py-0.5">
                        <Icon
                          className={cn("mt-0.5 size-3 shrink-0", TONE_TEXT[check.tone])}
                          aria-hidden="true"
                        />
                        <code
                          className="w-[112px] shrink-0 truncate font-mono text-[10.5px] text-muted-foreground/70"
                          title={check.name}
                        >
                          {check.name}
                        </code>
                        <span
                          className="min-w-0 flex-1 text-[11.5px] break-words text-foreground/85"
                          title={check.detail ?? undefined}
                        >
                          {check.message}
                        </span>
                      </li>
                    )
                  })}
                </ul>
              </div>
            ))}
          </>
        )}
      </div>
    </SectionCard>
  )
}
