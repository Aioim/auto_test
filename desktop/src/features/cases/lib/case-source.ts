/**
 * 用例源码的读取与定位。
 *
 * `case-sources.ts` 里存的是索引快照：文件原文 + 每个用例定义的行号范围。详情 Sheet
 * 和列表内展开共用这一层，保证两处高亮的范围与行号一致；参数化用例的多个实例会落到
 * 同一段函数上。
 */

import { CASE_DEF_RANGES, CASE_SOURCES } from "../data/case-sources"
import type { CaseItem } from "../types"
import { definitionKey } from "./case-health"

export interface CaseSource {
  text: string
  lines: string[]
  /** 用例定义首行（含装饰器），1-based。 */
  start: number
  /** 用例定义末行，1-based。 */
  end: number
  /** 用例函数源码（含装饰器），复制用。 */
  body: string
}

export function caseSourceOf(item: CaseItem): CaseSource | null {
  const raw = CASE_SOURCES[item.file]
  if (!raw) return null

  const text = raw.replace(/\r\n?/g, "\n").replace(/\n$/, "")
  const lines = text.split("\n")
  const total = Math.max(1, lines.length)

  const range = CASE_DEF_RANGES[definitionKey(item)]
  const fallbackStart = Math.max(1, item.line - item.decorators.length)
  const start = Math.min(Math.max(range?.[0] ?? fallbackStart, 1), total)
  const end = Math.min(
    Math.max(range?.[1] ?? start + Math.max(item.defLine.length, 1) - 1, start),
    total
  )

  return {
    text,
    lines,
    start,
    end,
    body: lines.slice(start - 1, end).join("\n"),
  }
}
