import type { CaseTreeEntry } from "../types"

/** One row of the case module tree. */
export interface CaseTreeRow {
  /** "all" or the entry path. */
  key: string
  kind: "all" | "dir" | "file"
  /** 0 = all; top-level entries are depth 0. */
  depth: number
  /** `aria-level`: 全部用例 is 1, top-level entries are 2. */
  level: number
  label: string
  count: number
  entry: CaseTreeEntry | null
  expanded: boolean
}

/**
 * Flatten the visible case module tree for the virtualized sidebar.
 *
 * Directories may be nested and files can appear at any level, including the
 * project root. The row count is still small enough to window because only
 * expanded directories contribute children.
 */
export function flattenCaseTree(
  entries: CaseTreeEntry[],
  expanded: ReadonlySet<string>
): CaseTreeRow[] {
  const rows: CaseTreeRow[] = [
    {
      key: "all",
      kind: "all",
      depth: 0,
      level: 1,
      label: "全部用例",
      count: 0,
      entry: null,
      expanded: false,
    },
  ]

  const walk = (list: CaseTreeEntry[], depth: number) => {
    for (const entry of list) {
      if (entry.kind === "dir") {
        const isExpanded = expanded.has(entry.path)
        rows.push({
          key: entry.path,
          kind: "dir",
          depth,
          level: depth + 2,
          label: entry.label,
          count: entry.count,
          entry,
          expanded: isExpanded,
        })
        if (isExpanded) walk(entry.children, depth + 1)
        continue
      }
      rows.push({
        key: entry.path,
        kind: "file",
        depth,
        level: depth + 2,
        label: entry.label,
        count: entry.count,
        entry,
        expanded: false,
      })
    }
  }

  walk(entries, 0)
  return rows
}

/** Every directory path in the tree, used to expand new/initial directories. */
export function allCaseDirKeys(entries: CaseTreeEntry[]): string[] {
  const keys: string[] = []
  const walk = (list: CaseTreeEntry[]) => {
    for (const entry of list) {
      if (entry.kind !== "dir") continue
      keys.push(entry.path)
      walk(entry.children)
    }
  }
  walk(entries)
  return keys
}
