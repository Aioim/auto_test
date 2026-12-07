/**
 * 数据文件树：全部数据 → 目录 → YAML 文件。
 *
 * 文件是最后层级，负责过滤数据组列表；group 只在中间列表里选中，
 * 不在树里重复渲染。与用例模块树共用 roving tabindex / 方向键行为，
 * 并支持拖拽调宽与收起。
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

import { PaneResizer } from "@/components/pane-resizer"
import { moveTreeFocus, treeItemOf } from "@/lib/tree-nav"
import { GitDot } from "../../git/components/git-badge"
import { gitStateLabel, gitStateTooltip } from "../../git/lib/git-assets"
import type { DataTreeEntry } from "../types"

export type DataFileTreeProps = {
  entries: DataTreeEntry[]
  file: string | null
  expanded: ReadonlySet<string>
  onToggle: (key: string) => void
  onSelectFile: (file: string) => void
  total: number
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

const rowActive =
  "bg-muted font-medium text-foreground shadow-[inset_0_0_0_1px_var(--border)]"

const indent = (depth: number) => ({ paddingLeft: 6 + depth * 18 })

export function DataFileTree({
  entries,
  file,
  expanded,
  onToggle,
  onSelectFile,
  total,
  width,
  collapsed,
  onWidthChange,
  onToggleCollapsed,
}: DataFileTreeProps) {
  const treeRef = React.useRef<HTMLDivElement>(null)
  const asideRef = React.useRef<HTMLElement>(null)

  const currentWidth = width ?? DEFAULT_MODULE_WIDTH
  const clampWidth = (value: number) =>
    Math.max(MIN_MODULE_WIDTH, Math.min(MAX_MODULE_WIDTH, Math.round(value)))

  const activeKey = file ? `file:${file}` : "all"

  const [focusKey, setFocusKey] = React.useState<string>(activeKey)
  const [seenKey, setSeenKey] = React.useState(activeKey)
  if (seenKey !== activeKey) {
    setSeenKey(activeKey)
    setFocusKey(activeKey)
  }

  // 收起 / 展开后焦点跟到新控件上，键盘用户不会掉到 body。
  const previousCollapsed = React.useRef(collapsed)
  React.useEffect(() => {
    if (previousCollapsed.current === collapsed) return
    previousCollapsed.current = collapsed
    const selector = collapsed
      ? ".cat-module-rail"
      : '[aria-label="收起数据文件"]'
    asideRef.current?.querySelector<HTMLElement>(selector)?.focus()
  }, [collapsed])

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
      if (key === "all") onSelectFile("")
      else if (key.startsWith("dir:")) onToggle(key)
      else if (key.startsWith("file:")) onSelectFile(key.slice("file:".length))
      return
    }

    if (!key.startsWith("dir:")) return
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
  const renderedKeys = new Set<string>(["all"])
  const collect = (list: DataTreeEntry[]) => {
    list.forEach((entry) => {
      renderedKeys.add(entry.key)
      if (entry.kind === "dir" && expanded.has(entry.key)) collect(entry.children)
    })
  }
  collect(entries)
  const tabStopKey = renderedKeys.has(focusKey) ? focusKey : "all"
  const rowTabIndex = (key: string) => (key === tabStopKey ? 0 : -1)
  const allActive = !file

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

      return (
        <div
          key={entry.key}
          role="treeitem"
          tabIndex={rowTabIndex(entry.key)}
          data-tree-key={entry.key}
          aria-level={depth + 2}
          aria-selected={file === entry.file}
          onClick={() => onSelectFile(entry.file)}
          onFocus={() => setFocusKey(entry.key)}
          title={`${entry.path} · ${gitStateLabel(entry.git)}`}
          style={indent(depth)}
          className={cn(
            rowBase,
            "font-medium text-foreground/80",
            file === entry.file && rowActive
          )}
        >
          <span className="size-[15px] shrink-0" aria-hidden="true" />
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
      )
    })

  return (
    <aside
      ref={asideRef}
      className={cn(
        "cat-module-pane relative flex min-h-0 flex-none flex-col border-r border-border bg-muted/10",
        collapsed && "cat-module-pane--collapsed"
      )}
      style={!collapsed && width ? { width } : undefined}
      aria-label="数据文件"
    >
      {collapsed ? (
        <button
          type="button"
          aria-label="展开数据文件"
          title="展开数据文件"
          aria-expanded={false}
          onClick={onToggleCollapsed}
          className="cat-module-rail focus-visible:ring-2 focus-visible:ring-ring/40 focus-visible:outline-none"
        >
          <PanelLeftOpenIcon className="size-3.5" aria-hidden="true" />
          <span className="cat-module-rail-label">数据文件</span>
          <span className="mt-auto mb-1.5 text-[10px] tabular-nums text-muted-foreground/60">
            {total}
          </span>
        </button>
      ) : (
        <>
          <div className="pane-head">
            <span className="pane-title">数据文件</span>
            <span className="cat-module-badge ml-auto inline-flex h-5 shrink-0 items-center rounded border border-border bg-background px-1 font-mono text-xs font-medium tracking-normal text-muted-foreground/60">
              test_cases/
            </span>
            <button
              type="button"
              aria-label="收起数据文件"
              title="收起数据文件"
              aria-expanded={true}
              onClick={onToggleCollapsed}
              className="grid size-5 shrink-0 place-items-center rounded text-muted-foreground/70 hover:bg-border/60 hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/40 focus-visible:outline-none"
            >
              <PanelLeftCloseIcon className="size-3.5" aria-hidden="true" />
            </button>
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
              tabIndex={rowTabIndex("all")}
              data-tree-key="all"
              aria-level={1}
              aria-selected={allActive}
              onClick={() => onSelectFile("")}
              onFocus={() => setFocusKey("all")}
              title="test_data/test_cases 下的全部数据组"
              className={cn(rowBase, allActive && rowActive)}
            >
              <LayersIcon
                className="size-3 shrink-0 text-muted-foreground/70"
                aria-hidden="true"
              />
              <span className="truncate">全部数据</span>
              <span className="ml-auto text-xs tabular-nums text-muted-foreground/60">
                {total}
              </span>
            </div>

            {renderEntries(entries, 0)}
          </div>

          <PaneResizer
            label="调整数据文件宽度"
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
