/**
 * 用例源码的读取与定位。
 *
 * `case-sources.ts` 里存的是索引快照：文件原文 + 每个用例定义的行号范围。
 * 代码面板与详情共用这一层，保证高亮的范围与行号一致；参数化用例的多个实例
 * 会落到同一段函数上。
 */

import { CASE_DEF_RANGES, CASE_SOURCES } from "../data/case-sources"
import type { CaseItem } from "../types"
import { definitionKey } from "./case-health"

/** 运行时快照的源码；未刷新过时就是打包进 bundle 的那份。 */
let activeSources: Record<string, string> = CASE_SOURCES
let activeRanges: Record<string, readonly [number, number]> = CASE_DEF_RANGES

/**
 * 用运行时快照替换源码与行号范围（`reload_snapshot` 成功后调用）。
 *
 * 源码与行号必须来自同一批扫描：索引换新而源码留旧，代码面板的高亮会整段错位。
 */
export function setActiveCaseSources(
  sources: Record<string, string>,
  ranges: Record<string, [number, number]>
): void {
  activeSources = sources
  activeRanges = ranges
}

/** 丢弃运行时源码，回到打包进 bundle 的编译期快照。 */
export function resetActiveCaseSources(): void {
  activeSources = CASE_SOURCES
  activeRanges = CASE_DEF_RANGES
}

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
  const raw = activeSources[item.file]
  if (!raw) return null

  const text = raw.replace(/\r\n?/g, "\n").replace(/\n$/, "")
  const lines = text.split("\n")
  const total = Math.max(1, lines.length)

  const range = activeRanges[definitionKey(item)]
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
