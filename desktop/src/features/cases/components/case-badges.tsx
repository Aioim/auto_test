/** 用例页的小型展示件：勾选框、marker 徽标、运行结果。 */

import { cn } from "cn"
import {
  CheckIcon,
  CircleSlashIcon,
  ClockIcon,
  MinusIcon,
  TriangleAlertIcon,
  XIcon,
} from "lucide-react"

import {
  ASSET_LABEL,
  DEFAULT_MARKER_TONE,
  MARKER_TONE,
  SKIP_KIND_LABEL,
  STATE_LABEL,
} from "../data/case-labels"
import { formatDuration, formatGeneratedAt } from "../lib/case-health"
import type { CaseAsset, CaseRun, CaseSkipInfo } from "../types"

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
            ? "e2e 示例/演示资产"
            : "unit + API Client 离线测试"
      }
    >
      {ASSET_LABEL[kind]}
    </span>
  )
}

export function MarkerList({
  markers,
  max = 2,
}: {
  markers: string[]
  max?: number
}) {
  if (!markers.length) {
    return (
      <span
        className="text-xs text-muted-foreground/50"
        title="没有 marker：-m 选不中，报告里也只有函数名"
      >
        —
      </span>
    )
  }
  const shown = markers.slice(0, max)
  const rest = markers.length - shown.length
  return (
    <div className="flex items-center gap-1 overflow-hidden">
      {shown.map((marker) => (
        <MarkerChip key={marker} name={marker} compact />
      ))}
      {rest > 0 ? (
        <span
          className="text-[10px] text-muted-foreground/70"
          title={markers.join("、")}
        >
          +{rest}
        </span>
      ) : null}
    </div>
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

/**
 * 列表的「执行状态」单元格。
 * 跳过优先展示**归因标签**（同因多行时可读），完整原因放 tooltip。
 */
export function RunCell({
  run,
  skipInfo,
  snapshotAt,
}: {
  run: CaseRun | null
  skipInfo: CaseSkipInfo | null
  snapshotAt?: string | null
}) {
  if (skipInfo) {
    return (
      <span
        className="inline-flex min-w-0 items-center gap-1 text-xs leading-none text-warning"
        title={skipInfo.reason}
      >
        <CircleSlashIcon className="size-2.5 shrink-0" strokeWidth={2.2} aria-hidden="true" />
        <span className="truncate">{SKIP_KIND_LABEL[skipInfo.kind]}</span>
      </span>
    )
  }

  if (!run) {
    return (
      <span
        className="inline-flex items-center gap-1 text-xs leading-none text-muted-foreground/60"
        title="索引快照未包含这条用例；e2e 默认不执行"
      >
        <ClockIcon className="size-2.5" strokeWidth={2.2} aria-hidden="true" />
        未纳入
      </span>
    )
  }

  const title = run.message
    ? `${STATE_LABEL[run.state]} · ${run.message}`
    : `${STATE_LABEL[run.state]}${snapshotAt ? ` · 索引快照 ${formatGeneratedAt(snapshotAt)}` : ""}`

  return (
    <span
      className="inline-flex items-center gap-1.5 overflow-hidden text-xs leading-none"
      title={title}
    >
      <OutcomeBadge run={run} />
      <span className="text-muted-foreground/70 tabular-nums">
        {formatDuration(run.durationMs)}
      </span>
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
