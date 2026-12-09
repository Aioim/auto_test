/**
 * 测试数据 → 用例的反向定位。
 *
 * 数据页只知道 marker 指向的测试函数 `(file, class, func)`；用例页以 pytest
 * nodeid 为行。运行时用例来自 workspace store，store 每次提交后调用
 * `setActiveCaseRows` 更新这里的注册表，避免组件层层传 rows。
 */

import type { CaseRow } from "../types"

function keyOf(
  file: string,
  className: string | null,
  func: string
): string {
  return `${file}::${className ?? ""}::${func}`
}

let activeRows: readonly CaseRow[] = []
let cache: Map<string, string> | null = null

/** 由 workspace store 调用：替换当前用例行并清空反向索引缓存。 */
export function setActiveCaseRows(rows: readonly CaseRow[]): void {
  activeRows = rows
  cache = null
}

export function resetActiveCaseRows(): void {
  activeRows = []
  cache = null
}

function lookup(): Map<string, string> {
  if (cache) return cache
  const map = new Map<string, string>()
  for (const row of activeRows) {
    const key = keyOf(row.file, row.className, row.func)
    // 行按文件顺序排列，参数实例紧邻，第一个即定义所在行。
    if (!map.has(key)) map.set(key, row.id)
  }
  cache = map
  return map
}

/** `@pytest.mark.yaml_data` 指向的测试函数 → 用例 id；找不到返回 null。 */
export function caseIdOfTest(
  file: string,
  className: string | null,
  func: string
): string | null {
  return lookup().get(keyOf(file, className || null, func)) ?? null
}
