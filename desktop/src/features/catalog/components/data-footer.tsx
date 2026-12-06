import { ShieldCheckIcon } from "lucide-react"

import { SOURCE_LABEL, sourceOf } from "../data/data-sources"
import type { DataSourceFilter } from "../types"

export type DataFooterProps = {
  env: DataSourceFilter
  checkedLabel: string
  total: number
  rows: number
  visibleCount: number
  visibleRows: number
  orphanCount: number
  filtered: boolean
  onReport: () => void
  onExport: () => void
}

export function DataFooter({
  env,
  checkedLabel,
  total,
  rows,
  visibleCount,
  visibleRows,
  orphanCount,
  filtered,
  onReport,
  onExport,
}: DataFooterProps) {
  return (
    <div className="cat-foot">
      <div className="cat-foot-source">
        <ShieldCheckIcon aria-hidden="true" />
        <b>{SOURCE_LABEL[env]}</b>
        <span className="cat-hide-narrow">来源</span>
        <code>{env === "all" ? "按组来源" : sourceOf(env).host}</code>
        <span className="cat-sep">·</span>
        <span className="cat-foot-checked" title={checkedLabel}>
          {checkedLabel}
        </span>
        <button type="button" className="cat-link-btn" onClick={onReport}>
          查看校验报告
        </button>
      </div>
      <div className="cat-foot-summary">
        <span>
          {filtered ? (
            <>
              <b>{visibleCount}</b> / {total} 个数据组 · <b>{visibleRows}</b> /{" "}
              {rows} 条参数
            </>
          ) : (
            <>
              <b>{total}</b> 个数据组 · {rows} 条参数 · {orphanCount} 个未绑定
            </>
          )}
        </span>
        <button
          type="button"
          className="cat-link-btn"
          title="复制当前可见数据组的索引 JSON（不含参数值）"
          onClick={onExport}
        >
          复制索引 JSON
        </button>
      </div>
    </div>
  )
}
