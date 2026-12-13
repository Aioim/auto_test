/**
 * 运行引擎卡（只读）。
 *
 * 只支持 pytest：引擎是应用内置的，用户不需要注册、选择或确认信任。
 * 这张卡只回答「项目有没有绑定运行引擎、能做什么、用的哪个解释器」；
 * 引擎不可用时给出原因，管理入口已随「引擎」页删除。
 */

import { CircleCheckIcon, CircleXIcon } from "lucide-react"

import { Badge } from "@/components/ui/badge"

import { PROFILE_HINT, PROFILE_LABEL } from "@/lib/engine-profile"
import type { ProjectEngineInfo } from "@/features/workspace/client"
import type { EngineBindingState } from "../lib/project-view"
import { BINDING_HINT } from "../lib/project-view"

import { Callout } from "./callout"
import { FactRow, SectionCard } from "./section-card"

export type EngineBindingCardProps = {
  binding: EngineBindingState
  engine: ProjectEngineInfo | null
  /** 项目当前解析到的解释器（`project.python`）。 */
  python?: string | null
}

function Capability({ label, ok }: { label: string; ok: boolean }) {
  const Icon = ok ? CircleCheckIcon : CircleXIcon
  return (
    <span
      className={
        ok
          ? "inline-flex items-center gap-1 text-[11px] text-success"
          : "inline-flex items-center gap-1 text-[11px] text-muted-foreground/60"
      }
    >
      <Icon className="size-3" aria-hidden="true" />
      {label}
    </span>
  )
}

export function EngineBindingCard({
  binding,
  engine,
  python,
}: EngineBindingCardProps) {
  if (binding !== "bound" || !engine) {
    const state: EngineBindingState = binding === "bound" ? "unresolved" : binding
    return (
      <SectionCard
        title="运行引擎"
        description="pytest 项目打开时自动使用内置引擎；非 pytest 目录按只读打开。"
      >
        <Callout
          tone={state === "unresolved" ? "error" : "warn"}
          title={state === "unresolved" ? "内置引擎未解析" : "项目未绑定运行引擎"}
        >
          {BINDING_HINT[state]}
        </Callout>
      </SectionCard>
    )
  }

  return (
    <SectionCard
      title="运行引擎"
      description="应用内置的 pytest 引擎；运行、用例分析与编辑共用同一个项目解释器。"
    >
      <div className="space-y-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="min-w-0 truncate text-sm font-semibold text-foreground">
            {engine.name}
          </span>
          <Badge variant="outline" className="font-normal">
            {engine.version}
          </Badge>
          <Badge variant="outline" className="font-normal">
            内置
          </Badge>
          <Badge
            variant="outline"
            className={
              engine.profile === "full" || engine.profile === "authoring"
                ? "border-success-border bg-success-soft font-normal text-success"
                : "font-normal"
            }
          >
            {PROFILE_LABEL[engine.profile]}
          </Badge>
        </div>

        <p className="m-0 text-[11px] leading-relaxed text-muted-foreground">
          {PROFILE_HINT[engine.profile]}
        </p>

        <div className="grid gap-x-6 gap-y-1 sm:grid-cols-2">
          <FactRow label="运行">
            <Capability
              label={engine.runnable ? "可以运行" : "不可运行"}
              ok={engine.runnable}
            />
          </FactRow>
          <FactRow label="编辑">
            <Capability
              label={engine.editable ? "可以保存" : "只读"}
              ok={engine.editable}
            />
          </FactRow>
          <FactRow label="解释器">
            <span className="truncate font-mono text-[11px]" title={python ?? ""}>
              {python || "自动选择"}
            </span>
          </FactRow>
          <FactRow label="引擎根">
            <span className="truncate font-mono text-[11px]" title={engine.root}>
              {engine.root}
            </span>
          </FactRow>
        </div>

        {!engine.trusted ? (
          <Callout tone="warn" title="内置引擎未受信任">
            内置引擎由应用随包信任；当前状态异常，请重启应用（或重新打开项目）。
            在恢复信任前项目保持只读。
          </Callout>
        ) : null}
      </div>
    </SectionCard>
  )
}
