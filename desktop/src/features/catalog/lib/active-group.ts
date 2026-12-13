/**
 * 当前选中的数据组解析（纯函数，便于单测）。
 *
 * 数据组的 id 是 `file#group`：在 YAML 面板里改 group 名、或某个文件暂时解析
 * 失败时，投影推送会让 `groups.find(id)` 落空。直接退回「列表首条」会让
 * 正在编辑的面板被换到另一个文件（编辑会话被卸载），所以这里按
 * 「同一文件 + 同一位置」把改名后的新组接过来；如果整份文件暂时从投影里
 * 消失（例如刚写坏的 YAML 解析失败），就保持原选中不动——否则用户失去在
 * 应用内修好这份文件的入口。
 *
 * `last` 记的是「上一次为这个 activeId 解析出来的对象」：连续改名时 activeId
 * 仍停在最初那个 id，但 last 已经换成改名后的组，于是可以一路跟下去。
 */

import type { DataGroup } from "../types"

export type ActiveGroupMemory = {
  /** 解析出 `group` 时的 activeId（不是 `group.id`，改名后两者会不同）。 */
  id: string
  group: DataGroup
}

export function resolveActiveGroup(
  groups: readonly DataGroup[],
  /** 页面记录的选中 id；`null` 表示没有选中（例如刷新后主动清空）。 */
  activeId: string | null,
  /** 上一次为这个 activeId 解析出来的对象（用来跟随改名 / 解析失败）。 */
  last: ActiveGroupMemory | null,
  /** 兜底：当前筛选下的第一条。 */
  fallback: DataGroup | null
): DataGroup | null {
  if (!activeId) return fallback

  const found = groups.find((group) => group.id === activeId)
  if (found) return found

  // 只有「上一次解析的就是这个 id」时才跟随：否则可能是刷新后清空、或
  // 用户根本没选中过，不能凭 last 复活一个已不存在的组。
  if (last && last.id === activeId) {
    const previous = last.group
    const successor = groups.find(
      (group) =>
        group.file === previous.file &&
        group.path === previous.path &&
        group.position === previous.position
    )
    if (successor) return successor
    if (!groups.some((group) => group.file === previous.file)) return previous
  }

  return fallback
}
