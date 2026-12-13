import type { DataTreeEntry } from "../types"

/** One rendered row of the data file tree. */
export interface DataTreeRow {
  key: string
  kind: "all" | "dir" | "file"
  name: string
  /** 0 = 全部数据，目录/文件按层级 +1。 */
  depth: number
  /** `aria-level`：全部数据是 1，顶层目录/文件是 2。 */
  level: number
  entry: DataTreeEntry | null
  expanded: boolean
  childCount: number
}

/**
 * 把「展开状态下可见的树」压平成一行行列表，供左侧栏虚拟滚动使用。
 *
 * 1 万个 YAML 以前会渲染 1 万行 DOM（每行 6–8 个节点），首屏和每次选中都要
 * 付出整棵树的创建/协调成本；压平后组件只挂视口内的十几行。
 */
export function flattenDataTree(
  entries: DataTreeEntry[],
  expanded: ReadonlySet<string>
): DataTreeRow[] {
  const rows: DataTreeRow[] = [
    {
      key: "all",
      kind: "all",
      name: "全部数据",
      depth: 0,
      level: 1,
      entry: null,
      expanded: false,
      childCount: 0,
    },
  ]

  const walk = (list: DataTreeEntry[], depth: number) => {
    for (const entry of list) {
      if (entry.kind === "dir") {
        const isExpanded = expanded.has(entry.key)
        rows.push({
          key: entry.key,
          kind: "dir",
          name: entry.name,
          depth,
          level: depth + 2,
          entry,
          expanded: isExpanded,
          childCount: entry.children.length,
        })
        if (isExpanded) walk(entry.children, depth + 1)
        continue
      }
      rows.push({
        key: entry.key,
        kind: "file",
        name: entry.name,
        depth,
        level: depth + 2,
        entry,
        expanded: false,
        childCount: 0,
      })
    }
  }

  walk(entries, 0)
  return rows
}

