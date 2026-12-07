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
  PanelLeftCloseIcon,
  PanelLeftOpenIcon,
} from "lucide-react"

import { moveTreeFocus, treeItemOf } from "@/lib/tree-nav"
import { GitDot } from "../../git/components/git-badge"
import { gitStateLabel, gitStateTooltip } from "../../git/lib/git-assets"
import type { TreeDirNode } from "../types"
import { PaneResizer } from "@/components/pane-resizer"

export type CaseModuleTreeProps = {
  tree: TreeDirNode[]
  total: number
  scope: string | null
  expanded: ReadonlySet<string>
  onSelectScope: (path: string | null) => void
  onToggleDir: (path: string) => void
  /** 用户拖拽后的宽度；null 表示沿用 CSS 里的默认宽度。 */
  width: number | null
  collapsed: boolean
  onWidthChange: (width: number | null) => void
  onToggleCollapsed: () => void
}

const MIN_MODULE_WIDTH = 160
const MAX_MODULE_WIDTH = 320
const DEFAULT_MODULE_WIDTH = 196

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
  width,
  collapsed,
  onWidthChange,
  onToggleCollapsed,
}: CaseModuleTreeProps) {
  const treeRef = React.useRef<HTMLDivElement>(null)
  const asideRef = React.useRef<HTMLElement>(null)

  const currentWidth = width ?? DEFAULT_MODULE_WIDTH
  const clampWidth = (value: number) =>
    Math.max(MIN_MODULE_WIDTH, Math.min(MAX_MODULE_WIDTH, Math.round(value)))

  // 收起 / 展开时按钮会被替换，焦点跟到新出现的控件上，键盘用户不会掉到 body。
  // 用 effect 而不是 rAF：等 React 提交完再找新按钮，避免拿到旧的 DOM。
  const previousCollapsed = React.useRef(collapsed)
  React.useEffect(() => {
    if (previousCollapsed.current === collapsed) return
    previousCollapsed.current = collapsed
    const selector = collapsed
      ? ".case-module-rail"
      : '[aria-label="收起用例模块"]'
    asideRef.current?.querySelector<HTMLElement>(selector)?.focus()
  }, [collapsed])

  const toggleCollapsed = () => {
    onToggleCollapsed()
  }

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
      ref={asideRef}
      className={cn(
        "case-module-pane relative flex min-h-0 flex-none flex-col border-r border-border bg-muted/10",
        collapsed && "case-module-pane--collapsed"
      )}
      style={!collapsed && width ? { width } : undefined}
      aria-label="用例模块"
    >
      {collapsed ? (
        <button
          type="button"
          aria-label="展开用例模块"
          title="展开用例模块"
          aria-expanded={false}
          onClick={toggleCollapsed}
          className="case-module-rail focus-visible:ring-2 focus-visible:ring-ring/40 focus-visible:outline-none"
        >
          <PanelLeftOpenIcon className="size-3.5" aria-hidden="true" />
          <span className="case-module-rail-label">用例模块</span>
          <span className="mt-auto mb-1.5 text-[10px] tabular-nums text-muted-foreground/60">
            {total}
          </span>
        </button>
      ) : (
        <>
          <div className="pane-head">
            <span className="pane-title">用例模块</span>
            <span className="ml-auto inline-flex h-5 shrink-0 items-center rounded border border-border bg-background px-1 font-mono text-xs font-medium tracking-normal text-muted-foreground/60">
              tests/
            </span>
            <button
              type="button"
              aria-label="收起用例模块"
              title="收起用例模块"
              aria-expanded={true}
              onClick={toggleCollapsed}
              className="grid size-5 shrink-0 place-items-center rounded text-muted-foreground/70 hover:bg-border/60 hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/40 focus-visible:outline-none"
            >
              <PanelLeftCloseIcon className="size-3.5" aria-hidden="true" />
            </button>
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

          <PaneResizer
            label="调整用例模块宽度"
            targetRef={asideRef}
            min={MIN_MODULE_WIDTH}
            value={currentWidth}
            onResize={(next) => onWidthChange(clampWidth(next))}
            onReset={() => onWidthChange(null)}
          />
        </>
      )}
    </aside>
  )
}
