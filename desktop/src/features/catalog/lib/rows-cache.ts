/**
 * 按需参数行缓存。
 *
 * data 投影不再携带 rows（2 万行约 2.5MB，且每次 cases 变化都会重建/深拷贝/
 * 序列化）。只有需要参数值的地方才通过 `data.rows` 取：复制 YAML、YAML 源
 * 兜底、以及按 group 的详情操作。缓存按 data 投影版本失效，避免把旧行带到
 * 新投影上。
 */

import { dataRows } from "@/features/workspace/client"
import { getWorkspaceState } from "@/features/workspace/store"

import type { DataGroup, ParamRow } from "../types"
import { toRows } from "./data-index"

const BATCH_SIZE = 64

let cacheVersion: string | null = null
const rowsCache = new Map<string, ParamRow[]>()

function currentVersion(): string {
  return getWorkspaceState().data?.version ?? ""
}

function groupNameOf(id: string): string {
  const index = id.indexOf("#")
  return index >= 0 ? id.slice(index + 1) : id
}

function chunks<T>(items: T[], size: number): T[][] {
  const result: T[][] = []
  for (let index = 0; index < items.length; index += size) {
    result.push(items.slice(index, index + size))
  }
  return result
}

function ensureVersion(): void {
  const version = currentVersion()
  if (version === cacheVersion) return
  rowsCache.clear()
  cacheVersion = version
}

/**
 * Rows for the given groups. Cached by group id; a changed data projection
 * clears the cache first. Missing groups are fetched in batches.
 */
export async function ensureRows(
  groups: Pick<DataGroup, "id" | "group">[]
): Promise<Map<string, ParamRow[]>> {
  ensureVersion()
  const missing = groups.filter((group) => !rowsCache.has(group.id))
  for (const batch of chunks(
    missing.map((group) => group.id),
    BATCH_SIZE
  )) {
    const payload = await dataRows(batch)
    for (const [id, rows] of Object.entries(payload.groups)) {
      rowsCache.set(id, toRows(groupNameOf(id), rows))
    }
  }
  return new Map(groups.map((group) => [group.id, rowsCache.get(group.id) ?? []]))
}

/** Rows for one group; used by YAML copy and the source-panel fallback. */
export async function ensureGroupRows(group: DataGroup): Promise<ParamRow[]> {
  if (group.draft) return group.rows
  const map = await ensureRows([group])
  return map.get(group.id) ?? group.rows
}
