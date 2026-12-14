/**
 * 用例索引的派生层。
 *
 * 投影只存"事实"；可执行性、跳过归因、展示标题这些结论
 * 都在这里算，保证 tab、徽标、详情用的是同一套判定。
 */

import { gitStateOf, repoPathOfCase } from "../../git/lib/git-assets.ts"
import type { GitFileState } from "../../git/types"
import type {
  CaseAsset,
  CaseIndexMeta,
  CaseItem,
  CaseRow,
  CaseSkipInfo,
  CaseSuite,
  SkipKind,
} from "../types"

export interface CaseIndex {
  meta: CaseIndexMeta
  items: CaseItem[]
}

/**
 * Suite classification is metadata first (markers), then a conventional path
 * segment for repositories that encode the suite in the directory. Unknown
 * layouts remain "other" instead of being silently mislabeled as unit tests.
 */
export function suiteOf(row: Pick<CaseRow, "file" | "markers">): CaseSuite {
  const markers = new Set(row.markers)
  if (markers.has("e2e")) return "e2e"
  if (markers.has("api")) return "api"
  if (markers.has("unit")) return "unit"
  for (const segment of row.file.split("/")) {
    if (segment === "api" || segment === "e2e" || segment === "unit") {
      return segment
    }
  }
  return "other"
}

/**
 * 资产分类只使用索引里真实存在的事实：
 * - 有 feature/story → 业务标签；
 * - e2e 且没有业务标签 → 示例；
 * - 其余（没有业务标签、也不是 E2E）→ 框架自测。
 *
 * 这是"当前能证明的分类"，不是产品业务域。后续接入 case metadata 后可以覆盖。
 */
export function assetOf(
  row: Pick<CaseRow, "file" | "feature" | "story" | "markers">
): CaseAsset {
  if (row.feature || row.story) return "business"
  return suiteOf(row) === "e2e" ? "sample" : "framework"
}

/** 唯一用例定义：同一函数的多个参数实例共享这个 key。 */
export function definitionKey(
  row: Pick<CaseRow, "file" | "className" | "func">
): string {
  return `${row.file}::${row.className ?? ""}::${row.func}`
}

/** 列表第二行说明；没有 docstring 或与标题重复时返回 null。 */
function descriptionOf(row: CaseRow): string | null {
  const doc = row.doc?.trim()
  if (!doc || doc === row.title) return null
  return doc
}

function classifySkip(reason: string, markers: string[]): SkipKind {
  if (/浏览器|chromium|browser/i.test(reason)) return "browser"
  if (/api_base_url|api 环境/i.test(reason)) return "api-env"
  if (/视觉|opencv|cv2/i.test(reason)) return "visual"
  if (/数据库|database/i.test(reason)) return "db"
  if (/网络|公网|无法连接|network/i.test(reason)) return "network"
  if (markers.includes("env")) return "env"
  return "other"
}

/**
 * 跳过归因：静态 skipif 优先（可复现），否则看上次运行是否真的跳过。
 * 两者都没有时返回 null —— 只代表"没发现条件"，不代表一定能跑通。
 */
function skipInfoOf(row: CaseRow): CaseSkipInfo | null {
  if (row.skip) {
    return {
      kind: classifySkip(row.skip.reason, row.markers),
      reason: row.skip.reason,
      source: "static",
    }
  }
  if (row.lastRun?.state === "skipped") {
    return {
      kind: classifySkip(row.lastRun.message ?? "", row.markers),
      reason: row.lastRun.message ?? "上次运行被跳过",
      source: "run",
    }
  }
  return null
}

/** title 退化成函数名时去掉 test_ 前缀；否则保留 allure 标题。 */
function displayTitleOf(row: CaseRow): string {
  if (row.title !== row.func) return row.title
  return row.func.startsWith("test_") ? row.func.slice(5) : row.func
}

export function isNoMeta(row: CaseItem): boolean {
  return row.markers.length === 0 && !row.feature && !row.story
}

export function isFailed(row: CaseItem): boolean {
  return row.lastRun?.state === "failed" || row.lastRun?.state === "error"
}

export function isReady(row: CaseItem): boolean {
  return row.skipInfo === null
}

/** 构建页面索引的输入；行与 meta 必须来自同一次 cases 投影。 */
export interface CaseIndexInput {
  rows: CaseRow[]
  meta: CaseIndexMeta
  /** 运行时 Git 文件状态；缺省读模块内的运行时注册表。 */
  gitFiles?: Record<string, GitFileState>
}

/**
 * 从 cases 投影构建页面索引。
 *
 * 派生结论（可执行性、跳过归因、展示标题、Git 状态）全部在这里算一次，
 * 数据来源换了就整批重算，不缓存旧结论。
 */
export function createCaseIndex(input: CaseIndexInput): CaseIndex {
  const rows = input.rows
  const meta = input.meta
  const paramTotals = new Map<string, number>()
  for (const row of rows) {
    const key = definitionKey(row)
    paramTotals.set(key, (paramTotals.get(key) ?? 0) + 1)
  }

  const items: CaseItem[] = rows.map((row, index) => ({
    ...row,
    suite: suiteOf(row),
    asset: assetOf(row),
    description: descriptionOf(row),
    paramTotal: paramTotals.get(definitionKey(row)) ?? 1,
    skipInfo: skipInfoOf(row),
    displayTitle: displayTitleOf(row),
    git: gitStateOf(repoPathOfCase(row.file), input.gitFiles),
    order: index,
  }))
  return {
    meta: { ...meta },
    items,
  }
}

export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—"
  if (ms < 1) return "<1ms"
  if (ms < 1000) return `${Math.round(ms)}ms`
  return `${(ms / 1000).toFixed(2)}s`
}

/** `2026-12-06T13:40:44+08:00` → `12-06 13:40`。 */
export function formatGeneratedAt(iso: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(iso)
  if (!match) return iso
  return `${match[2]}-${match[3]} ${match[4]}:${match[5]}`
}

/** 参数化 id；空字符串 id 在 pytest 里表现为 `test_x[]`，要显式标注。 */
export function paramLabel(row: CaseItem): string | null {
  if (row.param === null) return null
  return row.param === "" ? "（空 id）" : row.param
}
