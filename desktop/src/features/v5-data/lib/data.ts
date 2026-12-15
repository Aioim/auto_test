/**
 * Pure view-model helpers for the V5 data browser.
 */

import type {
  SemanticDataBinding,
  SemanticDataGroup,
} from "@/features/structure/client"

export interface UiDataGroup extends SemanticDataGroup {
  file: string
}

export function dataGroupFile(group: SemanticDataGroup): string {
  return group.source.uri.replace(/^file:/, "")
}

export function bindingNodeId(binding: SemanticDataBinding): string {
  return [binding.testFile, binding.className, binding.testName]
    .filter((part) => typeof part === "string" && part.trim().length > 0)
    .join("::")
}

export function dataCellText(value: unknown): string {
  if (value === null || value === undefined) return ""
  if (typeof value === "string") return value
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value)
  }
  try {
    return JSON.stringify(value)
  } catch {
    return String(value)
  }
}

export function dataRowsForQuery(
  rows: unknown[][],
  query: string
): unknown[][] {
  const needle = query.trim().toLowerCase()
  if (!needle) return rows
  return rows.filter((row) =>
    row.some((value) => dataCellText(value).toLowerCase().includes(needle))
  )
}

export function dataGroupMatches(group: UiDataGroup, query: string): boolean {
  const needle = query.trim().toLowerCase()
  if (!needle) return true
  return [
    group.id,
    group.name,
    group.file,
    group.desc,
    group.form,
    ...Object.values(group.labels),
  ]
    .join("\n")
    .toLowerCase()
    .includes(needle)
}

export function dataIssueLabel(code: string): string {
  switch (code) {
    case "empty-group":
      return "空组"
    case "field-mismatch":
      return "字段不一致"
    case "unused-field":
      return "字段未被使用"
    case "param-mismatch":
      return "参数不匹配"
    case "plaintext-secret":
      return "明文凭据"
    case "missing-identity":
      return "缺少定位字段"
    default:
      return code
  }
}
