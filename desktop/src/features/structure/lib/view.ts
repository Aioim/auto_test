/**
 * Pure view helpers for the V5 structure page.
 */

import type {
  CaseState,
  Component,
  ResultSource,
  Role,
  RunState,
  Side,
  TestScope,
  Workspace,
} from "../client.ts"

export const ROLE_LABELS: Record<Role, string> = {
  business: "业务代码",
  "test-project": "测试项目",
  "test-framework": "测试框架",
  shared: "共享库",
  infra: "基础设施",
  container: "聚合容器",
  unknown: "未识别",
}

export const SIDE_LABELS: Record<Side, string> = {
  frontend: "前端",
  backend: "后端",
  desktop: "桌面",
  mobile: "移动",
  fullstack: "全栈",
  shared: "共享",
  unknown: "未知",
}

export const ROLE_TONES: Record<Role, string> = {
  business:
    "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
  "test-project":
    "border-sky-500/30 bg-sky-500/10 text-sky-700 dark:text-sky-300",
  "test-framework":
    "border-violet-500/30 bg-violet-500/10 text-violet-700 dark:text-violet-300",
  shared:
    "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300",
  infra:
    "border-orange-500/30 bg-orange-500/10 text-orange-700 dark:text-orange-300",
  container:
    "border-slate-500/30 bg-slate-500/10 text-slate-600 dark:text-slate-300",
  unknown:
    "border-zinc-500/30 bg-zinc-500/10 text-zinc-600 dark:text-zinc-300",
}

export function roleLabel(role: Role): string {
  return ROLE_LABELS[role] ?? "未识别"
}

export function sideLabel(side: Side): string {
  return SIDE_LABELS[side] ?? side
}

export function runnerLabel(runner: string): string {
  switch (runner) {
    case "pytest":
      return "pytest"
    case "playwright":
      return "Playwright"
    case "cypress":
      return "Cypress"
    case "jest":
      return "Jest"
    case "vitest":
      return "Vitest"
    case "junit":
      return "JUnit"
    case "testng":
      return "TestNG"
    case "go-test":
      return "Go test"
    case "dotnet-test":
      return ".NET test"
    case "cargo-test":
      return "Cargo test"
    default:
      return runner
  }
}

export function componentPathLabel(path: string): string {
  return path === "." ? "工作区根" : path
}

export function isAncestorPath(parent: string, child: string): boolean {
  if (parent === ".") return child !== "."
  return child === parent || child.startsWith(`${parent}/`)
}

/**
 * Indentation depth derived from real nested component boundaries (not raw
 * directory depth), so `apps/web` is not indented simply because it has three
 * path segments.
 */
export function componentDepth(
  component: Component,
  components: Component[]
): number {
  if (component.path === ".") return 0
  return components.filter(
    (other) =>
      other.id !== component.id &&
      other.path !== component.path &&
      isAncestorPath(other.path, component.path)
  ).length
}

export function sortComponents(components: Component[]): Component[] {
  return [...components].sort((left, right) => {
    if (left.path === right.path) return left.id.localeCompare(right.id)
    if (left.path === ".") return -1
    if (right.path === ".") return 1
    return left.path.localeCompare(right.path)
  })
}

export function sortScopes(scopes: TestScope[]): TestScope[] {
  return [...scopes].sort((left, right) => {
    const runner = left.runner.localeCompare(right.runner)
    if (runner !== 0) return runner
    return left.root.localeCompare(right.root)
  })
}

export function workspaceCounts(workspace: Workspace): {
  components: number
  scopes: number
  runnable: number
  missing: number
} {
  let scopes = 0
  let runnable = 0
  let missing = 0
  for (const component of workspace.components) {
    if (component.status === "missing") missing += 1
    scopes += component.testScopes.length
    runnable += component.testScopes.filter((scope) => scope.supported).length
  }
  return {
    components: workspace.components.length,
    scopes,
    runnable,
    missing,
  }
}

export function confidenceLabel(confidence: number): string {
  if (!Number.isFinite(confidence)) return "—"
  return `${Math.round(Math.max(0, Math.min(1, confidence)) * 100)}%`
}

export function formatScannedAt(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString()
}

export const RUN_STATE_LABELS: Record<RunState, string> = {
  queued: "排队中",
  running: "运行中",
  passed: "通过",
  failed: "失败",
  "no-tests": "无测试",
  canceled: "已取消",
  "timed-out": "超时",
  interrupted: "中断",
  error: "错误",
}

export const RUN_STATE_TONES: Record<RunState, string> = {
  queued:
    "border-slate-500/30 bg-slate-500/10 text-slate-600 dark:text-slate-300",
  running: "border-blue-500/30 bg-blue-500/10 text-blue-700 dark:text-blue-300",
  passed:
    "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
  failed:
    "border-red-500/30 bg-red-500/10 text-red-700 dark:text-red-300",
  "no-tests":
    "border-zinc-500/30 bg-zinc-500/10 text-zinc-600 dark:text-zinc-300",
  canceled:
    "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300",
  "timed-out":
    "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300",
  interrupted:
    "border-orange-500/30 bg-orange-500/10 text-orange-700 dark:text-orange-300",
  error: "border-red-500/30 bg-red-500/10 text-red-700 dark:text-red-300",
}

export const CASE_STATE_LABELS: Record<CaseState, string> = {
  passed: "通过",
  failed: "失败",
  skipped: "跳过",
  xfailed: "预期失败",
  xpassed: "意外通过",
  error: "错误",
  unknown: "未知",
}

export function runnerStateLabel(state: RunState): string {
  return RUN_STATE_LABELS[state] ?? state
}

export function resultSourceLabel(source: ResultSource): string {
  switch (source) {
    case "events":
      return "事件流"
    case "junit":
      return "JUnit 降级"
    case "pending":
      return "等待结果"
    default:
      return "无结果源"
  }
}

export function formatDuration(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return "—"
  if (ms < 1000) return `${Math.round(ms)} ms`
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`
  const minutes = Math.floor(ms / 60_000)
  const seconds = Math.round((ms % 60_000) / 1000)
  return `${minutes}m ${seconds}s`
}
