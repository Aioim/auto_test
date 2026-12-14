/**
 * 新建用例表单的纯逻辑。
 *
 * 字段来自引擎清单（`authoring.create[].fields`），这里只做三件事：给默认值、
 * 找出缺的必填项、按 `target` 拼出路径预览。真正的路径校验与写入在宿主。
 */

import type { CreateField, CreateTemplate } from "../../editing/client"

export type CreateValues = Record<string, string>

/** 带 default 的字段预填，其余留空（required 由提交时校验）。 */
export function initialValues(template: CreateTemplate): CreateValues {
  const values: CreateValues = {}
  for (const field of template.fields) {
    values[field.name] = field.default == null ? "" : String(field.default)
  }
  return values
}

/** 按声明顺序返回缺失的必填字段名。 */
export function missingRequired(
  template: CreateTemplate,
  values: CreateValues
): string[] {
  return template.fields
    .filter((field) => field.required && !(values[field.name] ?? "").trim())
    .map((field) => field.name)
}

/**
 * 目标路径预览：`{name}` 用当前值替换；还没填的占位原样保留，好让用户看到
 * 清单要求什么。多出来的花括号不是错误，只是不替换。
 */
export function previewTarget(
  template: CreateTemplate,
  values: CreateValues
): string {
  return template.target.replace(/\{([a-zA-Z0-9_]+)\}/g, (match, name: string) => {
    const value = (values[name] ?? "").trim()
    return value || match
  })
}

/** 可写入的根：只有一个时直接选中，多个交给用户选。 */
export function defaultRoot(template: CreateTemplate): string | null {
  const writable = template.roots.filter((item) => item.writable)
  return writable.length === 1 ? writable[0].id : null
}

/** 模板字段的展示标签：引擎没有提供 label 时退回字段名。 */
export function fieldLabel(field: CreateField): string {
  return field.label?.trim() || field.name
}
