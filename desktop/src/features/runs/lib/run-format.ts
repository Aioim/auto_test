/**
 * 运行记录的展示格式化。
 *
 * 纯函数、不读全局状态：页面、侧栏「最近运行」与弹层共用同一套文案，
 * 避免同一份结果在三个位置出现三种措辞。
 */

import type { Run, RunCase, RunCaseStatus, RunStatus, RunStep } from "../types"

function parse(value: string | null | undefined): Date | null {
  if (!value) return null
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? null : date
}

function two(value: number): string {
  return String(value).padStart(2, "0")
}
/** `2026-12-06T19:16:48+08:00` → `2026-12-06 19:16:48`。 */
export function formatDateTime(value: string | null | undefined): string {
  const date = parse(value)
  if (!date) return "—"
  return `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(
    date.getDate()
  )} ${two(date.getHours())}:${two(date.getMinutes())}:${two(date.getSeconds())}`
}

/** 列表用短格式：今天 / 昨天 / 月-日 + 时分。 */
export function formatRunTime(value: string | null | undefined, now = new Date()): string {
  const date = parse(value)
  if (!date) return "—"
  const time = `${two(date.getHours())}:${two(date.getMinutes())}`
  const sameDay =
    date.getFullYear() === now.getFullYear() &&
    date.getMonth() === now.getMonth() &&
    date.getDate() === now.getDate()
  if (sameDay) return `今天 ${time}`

  const yesterday = new Date(now)
  yesterday.setDate(now.getDate() - 1)
  const isYesterday =
    date.getFullYear() === yesterday.getFullYear() &&
    date.getMonth() === yesterday.getMonth() &&
    date.getDate() === yesterday.getDate()
  if (isYesterday) return `昨天 ${time}`

  const day = `${two(date.getMonth() + 1)}-${two(date.getDate())}`
  return date.getFullYear() === now.getFullYear()
    ? `${day} ${time}`
    : `${date.getFullYear()}-${day} ${time}`
}

/** 毫秒 → `820ms` / `1.4s` / `1m 05s` / `1h 02m`。 */
export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || Number.isNaN(ms)) return "—"
  const value = Math.max(0, Math.round(ms))
  if (value < 1000) return `${value}ms`
  if (value < 60_000) return `${(value / 1000).toFixed(1)}s`
  const minutes = Math.floor(value / 60_000)
  const seconds = Math.round((value % 60_000) / 1000)
  if (minutes < 60) return `${minutes}m ${two(seconds)}s`
  return `${Math.floor(minutes / 60)}h ${two(minutes % 60)}m`
}

export function formatBytes(bytes: number): string {
  if (!bytes) return "0 B"
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

/**
 * 通过率统一保留 2 位小数：`66.666…` → `66.67`。
 *
 * 没有用例或数据异常时返回 `0.00`，避免页面上出现 `NaN%` / `Infinity%`；
 * 调用方负责补 `%`，百分比条仍用原始数值控制宽度。
 */
export function formatPassRate(rate: number | null | undefined): string {
  if (rate === null || rate === undefined || !Number.isFinite(rate)) return "0.00"
  return rate.toFixed(2)
}

export const RUN_STATUS_LABEL: Record<RunStatus, string> = {
  passed: "已通过",
  failed: "有失败",
  running: "进行中",
  canceled: "已取消",
  unknown: "未知",
}

export type Tone = "ok" | "bad" | "warn" | "info" | "muted"

export function runTone(run: Run): Tone {
  if (run.status === "failed") return "bad"
  if (run.status === "running") return "info"
  if (run.status === "passed") return run.counts.failed > 0 ? "bad" : "ok"
  return "muted"
}

export const CASE_STATUS_LABEL: Record<RunCaseStatus, string> = {
  passed: "通过",
  failed: "失败",
  broken: "错误",
  skipped: "跳过",
  unknown: "未知",
}

export function caseTone(status: RunCaseStatus): Tone {
  if (status === "passed") return "ok"
  if (status === "failed" || status === "broken") return "bad"
  if (status === "skipped") return "warn"
  return "muted"
}

/** 跳过原因去掉 `Skipped:` 前缀与文件位置，只留人能读的那一句。 */
export function skipReason(message: string | null): string {
  if (!message) return "未记录跳过原因"
  return message.replace(/^Skipped:\s*/i, "").trim()
}

/** 失败信息取第一段：账本 trace 是整段调用栈，列表只需要结论。 */
export function shortMessage(message: string | null, limit = 120): string {
  if (!message) return ""
  const line = message.split("\n").find((item) => item.trim()) ?? ""
  return line.length > limit ? `${line.slice(0, limit)}…` : line
}

/** 一个运行涉及的根目录：`tests/unit/test_x.py` → `tests/unit`。 */
export function rootsOf(run: Run): string[] {
  const roots = new Set<string>()
  for (const item of run.cases) {
    const parts = item.file.split("/")
    if (parts[0] === "tests" && parts.length >= 2) {
      roots.add(`${parts[0]}/${parts[1]}`)
    } else if (parts.length > 1) {
      roots.add(parts.slice(0, -1).join("/"))
    } else {
      roots.add("tests")
    }
  }
  return [...roots]
}

/**
 * 重跑命令。
 *
 * 账本记录了引擎真实执行的 argv（`run.command`），直接用它；导入或 Executor
 * 模式的运行没有 argv，返回空串，由页面显示「未记录」而不是编造一条命令。
 */
export function rerunCommand(run: Run): string {
  return run.command ?? ""
}

/** 按跳过原因聚合，页面「需要关注」用它。 */
export function skipGroups(run: Run): { message: string; count: number }[] {
  const groups = new Map<string, number>()
  for (const item of run.cases) {
    if (item.status !== "skipped") continue
    const reason = skipReason(item.message)
    groups.set(reason, (groups.get(reason) ?? 0) + 1)
  }
  return [...groups.entries()]
    .map(([message, count]) => ({ message, count }))
    .sort((left, right) => right.count - left.count)
}

export function slowestCases(run: Run, limit = 6): RunCase[] {
  return [...run.cases]
    .filter((item) => item.durationMs > 0)
    .sort((left, right) => right.durationMs - left.durationMs)
    .slice(0, limit)
}

/** 步骤总数（含嵌套）：详情标题里的「N 步」用。 */
export function countSteps(steps: RunStep[]): number {
  return steps.reduce((total, step) => total + 1 + countSteps(step.steps), 0)
}

/** `519 / 536 通过`，侧栏最近运行用。 */
export function runSummaryLine(run: Run): string {
  return `${run.counts.passed}/${run.counts.total} 通过 · ${formatDuration(run.durationMs)}`
}
