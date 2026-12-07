import { cn } from "cn"
import {
  FileCodeIcon,
  Link2OffIcon,
  ShieldAlertIcon,
} from "lucide-react"

import { SOURCE_NAME } from "../data/data-sources"
import type {
  DataSourceFilter,
  DataSourceKey,
  GroupForm,
} from "../types"

export function SourceChips({
  sources,
  active,
}: {
  sources: DataSourceKey[]
  active: DataSourceFilter
}) {
  return (
    <span className="inline-flex min-w-0 items-center gap-1">
      {sources.map((source) => (
        <span
          key={source}
          className={cn(
            "inline-flex h-[17px] items-center rounded border px-1 font-mono text-[10px] leading-none whitespace-nowrap",
            source === "prod"
              ? "border-warning-border bg-warning-soft text-warning"
              : "border-border bg-muted/40 text-muted-foreground",
            active === source && "border-foreground text-foreground"
          )}
          title={`${source} · ${SOURCE_NAME[source]}数据`}
        >
          {source}
        </span>
      ))}
    </span>
  )
}

export function FormTag({ form }: { form: GroupForm }) {
  return (
    <span
      className={cn(
        "inline-flex h-[17px] items-center gap-1 rounded border border-border bg-muted/40 px-1 font-mono text-[10px] leading-none text-muted-foreground",
        form === "mapping" && "border-violet-border text-violet"
      )}
    >
      <FileCodeIcon className="size-2.5" aria-hidden="true" />
      {form}
    </span>
  )
}

export function OrphanTag() {
  return (
    <span className="inline-flex h-[18px] items-center gap-1 rounded border border-dashed border-border px-1 text-[10px] leading-none whitespace-nowrap text-muted-foreground/70">
      <Link2OffIcon className="size-2.5" aria-hidden="true" />
      未引用
    </span>
  )
}

export function SecretTag({ title }: { title?: string }) {
  return (
    <span
      className="inline-flex h-[17px] items-center gap-1 rounded border border-critical-border bg-critical-soft px-1 text-[10px] leading-none whitespace-nowrap text-critical"
      title={title ?? "含明文凭据，展示时默认遮罩"}
    >
      <ShieldAlertIcon className="size-2.5" aria-hidden="true" />
      凭据
    </span>
  )
}
