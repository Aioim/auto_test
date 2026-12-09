/**
 * 用例源码的切片与定位。
 *
 * 文件全文由 workspace 的 `fs.readText` 按需读取；这里只做纯文本处理：
 * 统一换行、按定义区间切出当前用例、提供复制用文本。
 */

import type { CaseItem } from "../types"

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

/** 把原始文件内容切成 `CaseSource`；区间越界时收敛到文件范围。 */
export function caseSourceFromText(
  item: CaseItem,
  raw: string,
  range?: readonly [number, number] | null
): CaseSource {
  const text = raw.replace(/\r\n?/g, "\n").replace(/\n$/, "")
  const lines = text.split("\n")
  const total = Math.max(1, lines.length)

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
