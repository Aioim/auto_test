import * as React from "react"
import { cn } from "cn"
import {
  ChevronDownIcon,
  ChevronRightIcon,
  CodeIcon,
  FileCodeIcon,
  FolderIcon,
} from "lucide-react"

import { moveTreeFocus, treeItemOf } from "@/lib/tree-nav"
import { GitDot } from "../../git/components/git-badge"
import { gitStateLabel, gitStateTooltip } from "../../git/lib/git-assets"
import type { DataGroup, DataTreeEntry } from "../types"

export type DataFileTreeProps = {
  entries: DataTreeEntry[]
  file: string | null
  groupId: string | null
  expanded: ReadonlySet<string>
  onToggle: (key: string) => void
  onSelectFile: (file: string) => void
  onSelectGroup: (group: DataGroup) => void
}

const rowBase =
  "flex min-h-7 w-full cursor-pointer items-center gap-1.5 rounded px-1.5 text-left text-xs text-muted-foreground select-none transition-colors hover:bg-muted/70 hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/40 focus-visible:outline-none"

const indent = (depth: number) => ({ paddingLeft: 6 + depth * 18 })

/** 按真实目录渲染：全部数据 → 目录 → YAML 文件 → group。 */
export function DataFileTree({
  entries,
  file,
  groupId,
  expanded,
  onToggle,
  onSelectFile,
  onSelectGroup,
}: DataFileTreeProps) {
  const treeRef = React.useRef<HTMLDivElement>(null)
  const ALL_KEY = "all"
  const activeKey = groupId ? `group:${groupId}` : file ? `file:${file}` : ALL_KEY

  const [focusKey, setFocusKey] = React.useState<string>(activeKey)
  const [seenKey, setSeenKey] = React.useState<string>(activeKey)
  if (seenKey !== activeKey) {
    setSeenKey(activeKey)
    setFocusKey(activeKey)
  }

  const groupById = React.useMemo(() => {
    const map = new Map<string, DataGroup>()
    const walk = (list: DataTreeEntry[]) => {
      list.forEach((entry) => {
        if (entry.kind === "file") {
          entry.groups.forEach((group) => map.set(group.id, group))
        } else {
          walk(entry.children)
        }
      })
    }
    walk(entries)
    return map
  }, [entries])

  const onTreeKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const row = treeItemOf(event.target)
    const key = row?.dataset.treeKey
    if (!row || !key) return

    if (
      event.key === "ArrowDown" ||
      event.key === "ArrowUp" ||
      event.key === "Home" ||
      event.key === "End"
    ) {
      event.preventDefault()
      const next = moveTreeFocus(treeRef.current, row, event.key)
      if (next?.dataset.treeKey) setFocusKey(next.dataset.treeKey)
      return
    }

    if (event.key === "Enter" || event.key === " ") {
      if ((event.target as HTMLElement).closest("button")) return
      event.preventDefault()
      if (key === ALL_KEY) onSelectFile("")
      else if (key.startsWith("dir:")) onToggle(key)
      else if (key.startsWith("file:")) onSelectFile(key.slice("file:".length))
      else if (key.startsWith("group:")) {
        const group = groupById.get(key.slice("group:".length))
        if (group) onSelectGroup(group)
      }
      return
    }

    const toggleKey = key.startsWith("dir:") || key.startsWith("file:")
    if (!toggleKey) return
    if (event.key === "ArrowRight") {
      event.preventDefault()
      if (!expanded.has(key)) onToggle(key)
      return
    }
    if (event.key === "ArrowLeft") {
      event.preventDefault()
      if (expanded.has(key)) onToggle(key)
    }
  }

  // 停靠点可能因折叠而消失，回退到「全部数据」，保证树始终有一个 Tab 入口。
  const renderedKeys = new Set<string>([ALL_KEY])
  const collect = (list: DataTreeEntry[]) => {
    list.forEach((entry) => {
      renderedKeys.add(entry.key)
      if (entry.kind === "dir") {
        if (expanded.has(entry.key)) collect(entry.children)
      } else if (expanded.has(entry.key)) {
        entry.groups.forEach((group) => renderedKeys.add(`group:${group.id}`))
      }
    })
  }
  collect(entries)
  const tabStopKey = renderedKeys.has(focusKey) ? focusKey : ALL_KEY
  const rowTabIndex = (key: string) => (key === tabStopKey ? 0 : -1)
  const allActive = !file && !groupId

  const renderEntries = (
    list: DataTreeEntry[],
    depth: number
  ): React.ReactNode =>
    list.map((entry) => {
      if (entry.kind === "dir") {
        const isExpanded = expanded.has(entry.key)
        return (
          <React.Fragment key={entry.key}>
            <div
              role="treeitem"
              tabIndex={rowTabIndex(entry.key)}
              data-tree-key={entry.key}
              aria-level={depth + 2}
              aria-expanded={isExpanded}
              aria-selected={false}
              onClick={() => onToggle(entry.key)}
              onFocus={() => setFocusKey(entry.key)}
              title={entry.path}
              style={indent(depth)}
              className={cn(rowBase, "font-medium text-foreground/80")}
            >
              <button
                type="button"
                tabIndex={-1}
                aria-label={`${isExpanded ? "折叠" : "展开"} ${entry.name}`}
                onClick={(event) => {
                  event.stopPropagation()
                  onToggle(entry.key)
                }}
                className="grid size-[15px] shrink-0 place-items-center rounded text-muted-foreground/70 hover:bg-border/60 hover:text-foreground"
              >
                {isExpanded ? (
                  <ChevronDownIcon className="size-2.5" aria-hidden="true" />
                ) : (
                  <ChevronRightIcon className="size-2.5" aria-hidden="true" />
                )}
              </button>
              <FolderIcon
                className="size-3 shrink-0 text-muted-foreground/70"
                aria-hidden="true"
              />
              <span className="truncate">{entry.name}/</span>
              <span className="ml-auto text-xs tabular-nums text-muted-foreground/60">
                {entry.groups}
              </span>
            </div>
            {isExpanded ? renderEntries(entry.children, depth + 1) : null}
          </React.Fragment>
        )
      }

      const isExpanded = expanded.has(entry.key)
      return (
        <React.Fragment key={entry.key}>
          <div
            role="treeitem"
            tabIndex={rowTabIndex(entry.key)}
            data-tree-key={entry.key}
            aria-level={depth + 2}
            aria-expanded={isExpanded}
            aria-selected={file === entry.file && !groupId}
            onClick={() => onSelectFile(entry.file)}
            onFocus={() => setFocusKey(entry.key)}
            title={`${entry.path} · ${gitStateLabel(entry.git)}`}
            style={indent(depth)}
            className={cn(
              rowBase,
              "font-medium text-foreground/80",
              file === entry.file &&
                !groupId &&
                "bg-muted text-foreground shadow-[inset_0_0_0_1px_var(--border)]"
            )}
          >
            <button
              type="button"
              tabIndex={-1}
              aria-label={`${isExpanded ? "折叠" : "展开"} ${entry.name}`}
              onClick={(event) => {
                event.stopPropagation()
                onToggle(entry.key)
              }}
              className="grid size-[15px] shrink-0 place-items-center rounded text-muted-foreground/70 hover:bg-border/60 hover:text-foreground"
            >
              {isExpanded ? (
                <ChevronDownIcon className="size-2.5" aria-hidden="true" />
              ) : (
                <ChevronRightIcon className="size-2.5" aria-hidden="true" />
              )}
            </button>
            <FileCodeIcon
              className="size-3 shrink-0 text-muted-foreground/70"
              aria-hidden="true"
            />
            <span className="truncate">{entry.name}</span>
            <span title={gitStateTooltip(entry.git)}>
              <GitDot state={entry.git} />
            </span>
            <span className="ml-auto text-xs tabular-nums text-muted-foreground/60">
              {entry.groups.length}
            </span>
          </div>

          {isExpanded
            ? entry.groups.map((group) => (
                <div
                  key={group.id}
                  role="treeitem"
                  tabIndex={rowTabIndex(`group:${group.id}`)}
                  data-tree-key={`group:${group.id}`}
                  aria-level={depth + 3}
                  aria-selected={groupId === group.id}
                  onClick={() => onSelectGroup(group)}
                  onFocus={() => setFocusKey(`group:${group.id}`)}
                  title={`${group.file}#${group.group}`}
                  style={indent(depth + 1)}
                  className={cn(
                    rowBase,
                    groupId === group.id &&
                      "bg-muted font-medium text-foreground shadow-[inset_0_0_0_1px_var(--border)]"
                  )}
                >
                  <CodeIcon
                    className="size-3 shrink-0 text-muted-foreground/70"
                    aria-hidden="true"
                  />
                  <span className="truncate">{group.group}</span>
                  <span className="ml-auto text-xs tabular-nums text-muted-foreground/60">
                    {group.rows.length}
                  </span>
                </div>
              ))
            : null}
        </React.Fragment>
      )
    })

  return (
    <aside
      className="flex min-h-0 w-[200px] flex-none flex-col border-r border-border bg-muted/10"
      aria-label="数据文件"
    >
      <div className="flex h-[30px] flex-none items-center gap-1.5 border-b border-border bg-muted/30 px-2.5 text-xs font-semibold tracking-widest text-muted-foreground">
        数据文件
        <span className="ml-auto inline-flex h-5 items-center rounded border border-border bg-background px-1 font-mono text-xs font-medium tracking-normal text-muted-foreground/60">
          test_cases/
        </span>
      </div>

      <div
        ref={treeRef}
        role="tree"
        aria-label="数据文件树"
        className="min-h-0 flex-1 overflow-y-auto px-1.5 pt-1.5 pb-2"
        onKeyDown={onTreeKeyDown}
      >
        <div
          role="treeitem"
          tabIndex={rowTabIndex(ALL_KEY)}
          data-tree-key={ALL_KEY}
          aria-level={1}
          aria-selected={allActive}
          onClick={() => onSelectFile("")}
          onFocus={() => setFocusKey(ALL_KEY)}
          title="test_data/test_cases 下的全部数据组"
          className={cn(
            rowBase,
            allActive &&
              "bg-muted font-medium text-foreground shadow-[inset_0_0_0_1px_var(--border)]"
          )}
        >
          <FolderIcon
            className="size-3 shrink-0 text-muted-foreground/70"
            aria-hidden="true"
          />
          <span className="truncate">全部数据</span>
          <span className="ml-auto text-xs tabular-nums text-muted-foreground/60">
            {groupById.size}
          </span>
        </div>

        {renderEntries(entries, 0)}
      </div>
    </aside>
  )
}
