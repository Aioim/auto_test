/** 用例页的小型展示件：勾选框、marker 徽标、运行结果。 */

import { cn } from "cn"
import {
  CheckIcon,
  MinusIcon,
  TriangleAlertIcon,
  XIcon,
} from "lucide-react"

import {
  ASSET_LABEL,
  DEFAULT_MARKER_TONE,
  MARKER_TONE,
  STATE_LABEL,
} from "../data/case-labels"
import type { CaseAsset, CaseRun } from "../types"

export function MarkerChip({
  name,
  compact = false,
}: {
  name: string
  compact?: boolean
}) {
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center rounded border font-medium whitespace-nowrap",
        compact ? "h-4 px-1 text-[10px]" : "h-[17px] px-1.5 text-[10px]",
        MARKER_TONE[name] ?? DEFAULT_MARKER_TONE
      )}
    >
      {name}
    </span>
  )
}

const ASSET_TONE: Record<CaseAsset, string> = {
  business: "border-violet-border bg-violet-soft text-violet",
  sample: "border-border bg-muted/50 text-muted-foreground",
  framework: "border-border bg-muted/30 text-muted-foreground/80",
}

/** 资产分类徽标：只表达索引里能证明的分类依据。 */
export function AssetBadge({ kind }: { kind: CaseAsset }) {
  return (
    <span
      className={cn(
        "inline-flex h-[17px] shrink-0 items-center rounded border px-1.5 text-[10px] font-medium whitespace-nowrap",
        ASSET_TONE[kind]
      )}
      title={
        kind === "business"
          ? "有 allure feature/story；不代表已验证业务覆盖"
          : kind === "sample"
            ? "E2E 且没有 feature/story 的用例"
            : "其余用例（未标记业务标签且不属于 E2E）"
      }
    >
      {ASSET_LABEL[kind]}
    </span>
  )
}

/** 运行结果徽标：通过 / 失败 / 跳过 / 错误。 */
export function OutcomeBadge({ run }: { run: CaseRun }) {
  const Icon =
    run.state === "passed"
      ? CheckIcon
      : run.state === "failed"
        ? XIcon
        : run.state === "error"
          ? TriangleAlertIcon
          : MinusIcon

  return (
    <span
      className={cn(
        "inline-flex h-[19px] items-center gap-1 rounded-full border px-1.5 text-[10px] leading-none font-medium whitespace-nowrap",
        run.state === "passed"
          ? "border-success-border bg-success-soft text-success"
          : run.state === "failed" || run.state === "error"
            ? "border-critical-border bg-critical-soft text-critical"
            : "border-border bg-muted/50 text-muted-foreground"
      )}
    >
      <Icon className="size-2.5" strokeWidth={2.4} aria-hidden="true" />
      {STATE_LABEL[run.state]}
    </span>
  )
}

export function SelectionCheckbox({
  checked,
  indeterminate = false,
  label,
  onToggle,
}: {
  checked: boolean
  indeterminate?: boolean
  label: string
  onToggle: () => void
}) {
  const mixed = !checked && indeterminate
  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={mixed ? "mixed" : checked}
      aria-label={label}
      onClick={(event) => {
        event.stopPropagation()
        onToggle()
      }}
      className={cn(
        "inline-grid size-3.5 shrink-0 place-items-center rounded-[4px] border transition-colors focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none",
        checked || mixed
          ? "border-foreground bg-foreground text-background"
          : "border-border bg-background hover:border-muted-foreground"
      )}
    >
      {checked ? (
        <CheckIcon className="size-2.5" strokeWidth={2.6} aria-hidden="true" />
      ) : mixed ? (
        <MinusIcon className="size-2.5" strokeWidth={2.6} aria-hidden="true" />
      ) : null}
    </button>
  )
}
