/**
 * 运行环境卡（只读）。
 *
 * 只支持 pytest：引擎随应用发布，打开项目自动使用，不需要绑定、注册或确认
 * 信任。这张卡只回答「能不能运行、用哪个解释器、引擎是什么版本」；项目没有
 * 引擎时说明只读原因。
 */

import { CircleCheckIcon, CircleXIcon } from "lucide-react"

import { Badge } from "@/components/ui/badge"

import { PROFILE_HINT, PROFILE_LABEL } from "@/lib/engine-profile"
import type { ProjectEngineInfo } from "@/features/workspace/client"
import type { RuntimeState } from "../lib/project-view"
import { RUNTIME_HINT } from "../lib/project-view"

import { Callout } from "./callout"
import { FactRow, SectionCard } from "./section-card"

export type RuntimeCardProps = {
  state: RuntimeState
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

export function RuntimeCard({ state, engine, python }: RuntimeCardProps) {
  if (state !== "ready" || !engine) {
    const hintState: RuntimeState = state === "ready" ? "no-engine" : state
    const title =
      hintState === "no-engine"
        ? "内置引擎不可用"
        : hintState === "no-project"
          ? "没有打开项目"
          : "只读打开"
    return (
      <SectionCard
        title="运行环境"
        description="应用内置 pytest 引擎；项目配置了根或包含 pytest 用例时自动可用。"
      >
        <Callout tone={hintState === "no-engine" ? "error" : "warn"} title={title}>
          {RUNTIME_HINT[hintState]}
        </Callout>
      </SectionCard>
    )
  }

  return (
    <SectionCard
      title="运行环境"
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
      </div>
    </SectionCard>
  )
}
