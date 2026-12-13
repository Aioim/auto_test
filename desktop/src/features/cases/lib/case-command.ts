/**
 * pytest 命令构造。
 *
 * 页面不执行用例（真实执行需要 sidecar），所以"运行"的落地形态是**复制可执行的
 * 命令**。项目根与解释器来自 `workspace.open`（`projectRoot` / `python`），不再
 * 假设 `cd engine; .venv\Scripts\python` 这种 v1 仓库布局。
 *
 * 命令始终使用精确 nodeid：不按文件/目录降级，避免"选了 1 条、实际跑了 539 条"。
 */

import { workspaceProjectRoot, workspacePython } from "../../workspace/client"
import type { CaseItem } from "../types"

/** 单个 nodeid 的命令；用于行操作与详情页。 */
export function nodeidCommand(item: CaseItem): string {
  return commandFor([item.id])
}

function commandFor(nodeids: string[]): string {
  const root = workspaceProjectRoot()
  const python = workspacePython()
  const runner = python ? `"${python}" -m pytest` : "python -m pytest"
  const targets = nodeids.map((nodeid) => `"${nodeid}"`).join(" ")
  const head = root ? `cd "${root}"` : "cd <项目根>"
  return `${head}\n${runner} ${targets}`
}
