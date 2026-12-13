import type { TreeDirNode, TreeFileNode } from "../types"

/** 用例模块树的一行：全部用例 / 目录 / 文件。 */
export interface CaseTreeRow {
  /** "all" / 目录 path / 文件 path。 */
  key: string
  kind: "all" | "dir" | "file"
  /** `aria-level`：全部用例与顶层目录是 1，文件是 2。 */
  level: number
  label: string
  count: number
  dir: TreeDirNode | null
  file: TreeFileNode | null
  expanded: boolean
}

/**
 * 把「展开状态下可见的模块树」压平成行列表，供左侧栏虚拟滚动使用。
 *
 * 目录只有一层，但文件可能上万（每个 test 文件一行），全量渲染会
 * 变成上万行 DOM；压平后组件只挂视口内的十几行。
 */
export function flattenCaseTree(
  tree: TreeDirNode[],
  expanded: ReadonlySet<string>
): CaseTreeRow[] {
  const rows: CaseTreeRow[] = [
    {
      key: "all",
      kind: "all",
      level: 1,
      label: "全部用例",
      count: 0,
      dir: null,
      file: null,
      expanded: false,
    },
  ]

  for (const dir of tree) {
    const isExpanded = expanded.has(dir.path)
    rows.push({
      key: dir.path,
      kind: "dir",
      level: 1,
      label: dir.label,
      count: dir.count,
      dir,
      file: null,
      expanded: isExpanded,
    })
    if (!isExpanded) continue
    for (const file of dir.files) {
      rows.push({
        key: file.path,
        kind: "file",
        level: 2,
        label: file.label,
        count: file.count,
        dir: null,
        file,
        expanded: false,
      })
    }
  }
  return rows
}
