import {
  CircleCheckIcon,
  CircleXIcon,
  FileCodeIcon,
  Link2OffIcon,
  ShieldAlertIcon,
  TriangleAlertIcon,
} from "lucide-react"

import { SOURCE_NAME } from "../data/data-sources"
import { issueLevelOf, issueCount } from "../lib/data-issues"
import type { DataSourceFilter, DataSourceKey, DataGroup, GroupForm } from "../types"

export function SourceChips({
  sources,
  active,
}: {
  sources: DataSourceKey[]
  active: DataSourceFilter
}) {
  return (
    <span className="cat-source-chips">
      {sources.map((source) => (
        <span
          key={source}
          className={`cat-source-chip${source === "prod" ? " prod" : ""}${
            active === source ? " on" : ""
          }`}
          title={`${source} · ${SOURCE_NAME[source]}数据`}
        >
          {source}
        </span>
      ))}
    </span>
  )
}

export function CheckChip({ group }: { group: DataGroup }) {
  const level = issueLevelOf(group)
  const count = issueCount(group)
  const title = group.issues.length
    ? group.issues.map((issue) => issue.message).join("\n")
    : "字段一致、参数覆盖、无明文凭据"

  if (!level) {
    return (
      <span className="cat-check-chip ok" title={title}>
        <CircleCheckIcon aria-hidden="true" />
        通过
      </span>
    )
  }

  if (level === "error") {
    return (
      <span className="cat-check-chip error" title={title}>
        <CircleXIcon aria-hidden="true" />
        {count} 个错误
      </span>
    )
  }

  return (
    <span className="cat-check-chip warn" title={title}>
      <TriangleAlertIcon aria-hidden="true" />
      {count} 个告警
    </span>
  )
}

export function FormTag({ form }: { form: GroupForm }) {
  return (
    <span className={`cat-form-tag ${form}`}>
      <FileCodeIcon aria-hidden="true" />
      {form}
    </span>
  )
}

export function OrphanTag() {
  return (
    <span className="cat-orphan-tag">
      <Link2OffIcon aria-hidden="true" />
      未引用
    </span>
  )
}

export function SecretTag({ title }: { title?: string }) {
  return (
    <span
      className="cat-secret-tag"
      title={title ?? "含明文凭据，展示时默认遮罩"}
    >
      <ShieldAlertIcon aria-hidden="true" />
      凭据
    </span>
  )
}

/** 表格里的紧凑版凭据标记：只占一个图标，完整说明在 hover 与详情里。 */
export function SecretMark({ title }: { title?: string }) {
  return (
    <span
      className="cat-secret-mark"
      title={title ?? "含明文凭据，展示时默认遮罩"}
    >
      <ShieldAlertIcon aria-hidden="true" />
      <span className="cat-sr-only">含明文凭据</span>
    </span>
  )
}
