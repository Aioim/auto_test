/**
 * 用例模块树：全部用例 → 目录（api / e2e / unit）→ 文件。
 *
 * 节点与计数都来自索引聚合（lib/case-filters.ts 的 treeOf），不写死目录。
 * 保留 WAI-ARIA tree 的 roving tabindex 与方向键行为。
 */

import * as React from "react"
import { cn } from "cn"
import {
  ChevronDownIcon,
  ChevronRightIcon,
  FileCodeIcon,
  FolderIcon,
  LayersIcon,
} from "lucide-react"

import { moveTreeFocus, treeItemOf } from "@/lib/tree-nav"
import { GitDot } from "../../git/components/git-badge"
import { gitStateLabel, gitStateTooltip } from "../../git/lib/git-assets"
import type { TreeDirNode } from "../types"

export type CaseModuleTreeProps = {
  tree: TreeDirNode[]
  total: number
  scope: string | null
  expanded: ReadonlySet<string>
  onSelectScope: (path: string | null) => void
  onToggleDir: (path: string) => void
}

const rowBase =
  "flex min-h-7 w-full cursor-pointer items-center gap-1.5 rounded px-1.5 text-left text-xs text-muted-foreground select-none transition-colors hover:bg-muted/70 hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/40 focus-visible:outline-none"

const rowActive = "bg-muted font-medium text-foreground shadow-[inset_0_0_0_1px_var(--border)]"

export function CaseModuleTree({
  tree,
  total,
  scope,
  expanded,
  onSelectScope,
  onToggleDir,
}: CaseModuleTreeProps) {
  const treeRef = React.useRef<HTMLDivElement>(null)

  // roving tabindex：整棵树只有一个 Tab 停靠点，其余行用方向键到达。
  const [focusPath, setFocusPath] = React.useState<string>(scope ?? "all")
  const [seenScope, setSeenScope] = React.useState<string | null>(scope)
  if (seenScope !== scope) {
    setSeenScope(scope)
    setFocusPath(scope ?? "all")
  }

  const rendered = React.useMemo(() => {
    const paths = new Set<string>(["all"])
    for (const dir of tree) {
      paths.add(dir.path)
      if (expanded.has(dir.path)) {
        for (const file of dir.files) paths.add(file.path)
      }
    }
    return paths
  }, [tree, expanded])

  const tabStop = rendered.has(focusPath) ? focusPath : "all"
  const rowTabIndex = (path: string) => (path === tabStop ? 0 : -1)

  const dirPaths = React.useMemo(
    () => new Set(tree.map((dir) => dir.path)),
    [tree]
  )

  const onTreeKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const row = treeItemOf(event.target)
    const path = row?.dataset.scope
    if (!row || !path) return

    if (
      event.key === "ArrowDown" ||
      event.key === "ArrowUp" ||
      event.key === "Home" ||
      event.key === "End"
    ) {
      event.preventDefault()
      const next = moveTreeFocus(treeRef.current, row, event.key)
      if (next?.dataset.scope) setFocusPath(next.dataset.scope)
      return
    }

    if (path !== "all" && dirPaths.has(path)) {
      if (event.key === "ArrowRight") {
        event.preventDefault()
        if (!expanded.has(path)) onToggleDir(path)
        return
      }
      if (event.key === "ArrowLeft") {
        event.preventDefault()
        if (expanded.has(path)) onToggleDir(path)
        return
      }
    }

    if (event.key === "Enter" || event.key === " ") {
      if ((event.target as HTMLElement).closest("button")) return
      event.preventDefault()
      onSelectScope(path === "all" ? null : path)
    }
  }

  return (
    <aside
      className="case-module-pane flex min-h-0 flex-none flex-col border-r border-border bg-muted/10"
      aria-label="用例模块"
    >
      <div className="flex h-[30px] flex-none items-center gap-1.5 border-b border-border bg-muted/30 px-2.5 text-xs font-semibold tracking-widest text-muted-foreground">
        用例模块
        <span className="ml-auto inline-flex h-5 items-center rounded border border-border bg-background px-1 font-mono text-xs font-medium tracking-normal text-muted-foreground/60">
          tests/
        </span>
      </div>

      <div
        role="tree"
        aria-label="用例模块树"
        ref={treeRef}
        onKeyDown={onTreeKeyDown}
        className="min-h-0 flex-1 overflow-y-auto px-1.5 pt-1.5 pb-2"
      >
        <div
          role="treeitem"
          tabIndex={rowTabIndex("all")}
          data-scope="all"
          aria-level={1}
          aria-selected={scope === null}
          onClick={() => onSelectScope(null)}
          onFocus={() => setFocusPath("all")}
          title="engine/tests/**"
          className={cn(rowBase, scope === null && rowActive)}
        >
          <LayersIcon
            className="size-3 shrink-0 text-muted-foreground/70"
            aria-hidden="true"
          />
          <span className="truncate">全部用例</span>
          <span className="ml-auto text-xs tabular-nums text-muted-foreground/60">
            {total}
          </span>
        </div>

        {tree.map((dir) => {
          const isExpanded = expanded.has(dir.path)
          return (
            <React.Fragment key={dir.path}>
              <div
                role="treeitem"
                tabIndex={rowTabIndex(dir.path)}
                data-scope={dir.path}
                aria-level={1}
                aria-selected={scope === dir.path}
                aria-expanded={isExpanded}
                onClick={() => onSelectScope(dir.path)}
                onFocus={() => setFocusPath(dir.path)}
                title={dir.path}
                className={cn(
                  rowBase,
                  "pl-[10px] font-medium text-foreground/80",
                  scope === dir.path && rowActive
                )}
              >
                <button
                  type="button"
                  tabIndex={-1}
                  aria-label={`${isExpanded ? "折叠" : "展开"} ${dir.label}`}
                  onClick={(event) => {
                    event.stopPropagation()
                    onToggleDir(dir.path)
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
                <span className="truncate">{dir.label}</span>
                <span className="ml-auto text-xs tabular-nums text-muted-foreground/60">
                  {dir.count}
                </span>
              </div>

              {isExpanded
                ? dir.files.map((file) => (
                    <div
                      key={file.path}
                      role="treeitem"
                      tabIndex={rowTabIndex(file.path)}
                      data-scope={file.path}
                      aria-level={2}
                      aria-selected={scope === file.path}
                      onClick={() => onSelectScope(file.path)}
                      onFocus={() => setFocusPath(file.path)}
                      title={`${file.path} · ${gitStateLabel(file.git)}`}
                      className={cn(
                        rowBase,
                        "pl-[30px]",
                        scope === file.path && rowActive
                      )}
                    >
                      <FileCodeIcon
                        className="size-3 shrink-0 text-muted-foreground/70"
                        aria-hidden="true"
                      />
                      <span className="truncate">{file.label}</span>
                      <span title={gitStateTooltip(file.git)}>
                        <GitDot state={file.git} />
                      </span>
                      <span className="ml-auto text-xs tabular-nums text-muted-foreground/60">
                        {file.count}
                      </span>
                    </div>
                  ))
                : null}
            </React.Fragment>
          )
        })}
      </div>
    </aside>
  )
}
