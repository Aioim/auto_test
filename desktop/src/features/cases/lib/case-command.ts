/**
 * pytest 命令构造。
 *
 * 页面不执行用例（真实执行需要 sidecar），所以"运行"的落地形态是**复制可执行的命令**。
 * 批量命令始终使用精确 nodeid：不再按文件/目录降级，避免"选了 20 条、实际跑了 539 条"。
 * 命令过长会撞上 Windows 命令行上限，因此 UI 层限制单次最多 50 条。
 */

import type { CaseItem } from "../types"

const PYTEST = ".venv\\Scripts\\python -m pytest"

/** 单次批量复制的上限；超过时 UI 提示分批，而不是扩大执行范围。 */
export const MAX_BATCH_CASES = 50

/** 单个 nodeid 的命令；用于行操作与详情页。 */
export function nodeidCommand(item: CaseItem): string {
  return ["cd engine", `${PYTEST} "${item.id}"`].join("\n")
}

/** 批量命令：精确列出每个 nodeid，保证执行范围与勾选一致。 */
export function pytestCommand(items: CaseItem[]): string {
  if (!items.length) return ""

  const targets = items.map((item) => item.id)
  return ["cd engine", `${PYTEST} ${targets.map((target) => `"${target}"`).join(" ")}`].join(
    "\n"
  )
}
