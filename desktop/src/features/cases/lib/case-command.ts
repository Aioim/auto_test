/**
 * pytest 命令构造。
 *
 * 用例页本身可以运行单条/选中用例；这里生成的命令用于复制到终端复现。
 * 项目根与解释器来自 `workspace.open`（`projectRoot` / `python`），不再假设
 * `cd engine; .venv\Scripts\python` 这种 v1 仓库布局。
 *
 * 命令始终使用精确 nodeid：不按文件/目录降级，避免扩大运行范围。
 */

import { workspaceProjectRoot, workspacePython } from "../../workspace/client"
import type { CaseItem } from "../types"

/** 单个 nodeid 的命令；用于行操作与详情页。 */
export function nodeidCommand(item: CaseItem): string {
  return commandFor([quoteNodeid(item.id)])
}

/** 直接复制的 pytest 参数命令，例如 `--lf`。不会经过 nodeid 引号处理。 */
export function pytestCommand(args: string[]): string {
  return commandFor(args)
}

function quoteNodeid(nodeid: string): string {
  return `"${nodeid}"`
}

function commandFor(args: string[]): string {
  const root = workspaceProjectRoot()
  const python = workspacePython()
  const runner = python ? `"${python}" -m pytest` : "python -m pytest"
  const head = root ? `cd "${root}"` : "cd <项目根>"
  return `${head}\n${runner} ${args.join(" ")}`
}
