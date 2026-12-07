/**
 * 测试数据 → 用例的反向定位。
 *
 * 数据页只知道 marker 指向的测试函数 `(file, class, func)`；用例页以 pytest nodeid
 * 为行，一个函数可能有多个参数实例。这里统一取「第一个参数实例」：它就是函数定义
 * 在列表里的位置，跳过去看到的是该用例本身，而不是某个特定参数行。
 *
 * 索引是生成文件（539 行），按 `(file, class, func)` 建一次 Map 缓存；
 * 查不到（函数已删除、或收集期没跑到）返回 null，调用方据此降级为不可点。
 */

import { CASE_ROWS } from "../data/case-index"

function keyOf(
  file: string,
  className: string | null,
  func: string
): string {
  return `${file}::${className ?? ""}::${func}`
}

let cache: Map<string, string> | null = null

function lookup(): Map<string, string> {
  if (cache) return cache
  const map = new Map<string, string>()
  for (const row of CASE_ROWS) {
    const key = keyOf(row.file, row.className, row.func)
    // CASE_ROWS 按文件顺序排列，参数实例紧邻，第一个即定义所在行。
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
