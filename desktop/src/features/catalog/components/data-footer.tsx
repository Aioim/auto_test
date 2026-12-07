import { CopyIcon } from "lucide-react"

export type DataFooterProps = {
  total: number
  rows: number
  visibleCount: number
  visibleRows: number
  filtered: boolean
  onExport: () => void
}

/** 列表页脚：只保留范围与导出；来源 / 校验 / Git 快照在页头快照弹层里。 */
export function DataFooter({
  total,
  rows,
  visibleCount,
  visibleRows,
  filtered,
  onExport,
}: DataFooterProps) {
  return (
    <div className="flex h-8 flex-none items-center gap-2 border-t border-border bg-muted/20 px-3 text-xs text-muted-foreground">
      <span className="case-footer-range min-w-0 truncate tabular-nums text-muted-foreground/70">
        {filtered ? (
          <>
            <b className="font-medium text-foreground/80">{visibleCount}</b> /{" "}
            {total} 个数据组 ·{" "}
            <b className="font-medium text-foreground/80">{visibleRows}</b> /{" "}
            {rows} 条参数
          </>
        ) : (
          <>
            <b className="font-medium text-foreground/80">{total}</b> 个数据组 ·{" "}
            {rows} 条参数
          </>
        )}
      </span>
      <button
        type="button"
        onClick={onExport}
        title="复制当前可见数据组的索引 JSON（不含参数值）"
        className="text-button ml-auto inline-flex shrink-0 items-center gap-1 text-xs text-muted-foreground transition-colors hover:text-foreground"
      >
        <CopyIcon className="size-3" aria-hidden="true" />
        复制索引 JSON
      </button>
    </div>
  )
}
