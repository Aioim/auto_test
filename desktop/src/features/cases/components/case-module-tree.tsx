/**
 * 用例模块树：全部用例 → 项目里的真实目录（可嵌套）→ 文件。
 *
 * 节点与计数都来自索引聚合（lib/case-filters.ts 的 treeOf），不写死目录。
 * 保留 WAI-ARIA tree 的 roving tabindex 与方向键行为。
 *
 * 文件行可能上万，所以先压平再虚拟滚动：只挂视口内的行，方向键按行号移动、
 * 滚动后再聚焦，不依赖目标行已经在 DOM 里。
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

import { rowWindow, nextRowIndex } from "@/lib/row-window"
import { PaneResizer } from "@/components/pane-resizer"
import { GitDot } from "../../git/components/git-badge"
import { gitStateLabel, gitStateTooltip } from "../../git/lib/git-assets"
import { flattenCaseTree, type CaseTreeRow } from "../lib/case-tree-rows"
import type { CaseTreeEntry } from "../types"

export type CaseModuleTreeProps = {
  tree: CaseTreeEntry[]
  /** testCase 根的相对路径；用于标题旁的来源徽标。 */
  roots: string[]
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

/** Row height of `min-h-7` + the row's line box; measured once mounted. */
const DEFAULT_ROW_HEIGHT = 28
const OVERSCAN = 8
/** Padding lives in the spacers so row N is exactly at `N * rowHeight`. */
const PADDING_TOP = 6
const PADDING_BOTTOM = 8

const rowBase =
  "flex min-h-7 w-full cursor-pointer items-center gap-1.5 rounded px-1.5 text-left text-xs text-muted-foreground select-none transition-colors hover:bg-muted/70 hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/40 focus-visible:outline-none"

const rowActive = "bg-muted font-medium text-foreground shadow-[inset_0_0_0_1px_var(--border)]"

const indent = (depth: number) => ({ paddingLeft: 6 + depth * 18 })

function rootBadge(paths: string[]): string | null {
  if (!paths.length) return null
  if (paths.length > 1) return `${paths.length} 个用例根`
  const path = paths[0]
  if (!path || path === ".") return "项目根"
  const leaf = path.split("/").filter(Boolean).pop()
  return leaf ? `${leaf}/` : path
}

export function CaseModuleTree({
  tree,
  roots,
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
  const badge = rootBadge(roots)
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

  const rows = React.useMemo(
    () => flattenCaseTree(tree, expanded),
    [tree, expanded]
  )
  const indexOfKey = React.useMemo(() => {
    const map = new Map<string, number>()
    rows.forEach((row, index) => map.set(row.key, index))
    return map
  }, [rows])

  // roving tabindex：整棵树只有一个 Tab 停靠点，其余行用方向键到达。
  const [focusPath, setFocusPath] = React.useState<string>(scope ?? "all")
  const [seenScope, setSeenScope] = React.useState<string | null>(scope)
  if (seenScope !== scope) {
    setSeenScope(scope)
    setFocusPath(scope ?? "all")
  }

  const [viewport, setViewport] = React.useState({ top: 0, height: 0 })
  const [rowHeight, setRowHeight] = React.useState(DEFAULT_ROW_HEIGHT)
  const [pendingFocusPath, setPendingFocusPath] = React.useState<string | null>(
    null
  )

  // 滚动 / 尺寸变化只更新窗口；行高首次渲染后实测，避免 CSS 改动把占位高度算错。
  React.useEffect(() => {
    const scroller = treeRef.current
    if (!scroller) return
    let frame = 0
    const sync = () => {
      frame = 0
      setViewport((previous) =>
        previous.top === scroller.scrollTop &&
        previous.height === scroller.clientHeight
          ? previous
          : { top: scroller.scrollTop, height: scroller.clientHeight }
      )
      const row = scroller.querySelector<HTMLElement>("[data-tree-row]")
      const measured = row?.getBoundingClientRect().height ?? 0
      if (measured > 1) {
        setRowHeight((previous) =>
          Math.abs(previous - measured) > 0.5 ? measured : previous
        )
      }
    }
    frame = window.requestAnimationFrame(sync)
    const onScroll = () => {
      if (frame) return
      frame = window.requestAnimationFrame(sync)
    }
    scroller.addEventListener("scroll", onScroll, { passive: true })
    const observer = new ResizeObserver(sync)
    observer.observe(scroller)
    return () => {
      if (frame) window.cancelAnimationFrame(frame)
      scroller.removeEventListener("scroll", onScroll)
      observer.disconnect()
    }
    // 收起时滚动区整体卸载，展开后要重新绑定观察者与滚动监听。
  }, [collapsed])

  const rowCount = rows.length
  const pendingIndex = pendingFocusPath
    ? (indexOfKey.get(pendingFocusPath) ?? -1)
    : -1
  const { start, end } = rowWindow({
    total: rowCount,
    scrollTop: viewport.top,
    viewportHeight: viewport.height,
    rowHeight,
    overscan: OVERSCAN,
    pendingIndex,
  })
  const shown = rows.slice(start, end)
  const renderedKeys = new Set(shown.map((row) => row.key))
  const tabStop = renderedKeys.has(focusPath) ? focusPath : (shown[0]?.key ?? "all")
  const rowTabIndex = (path: string) => (path === tabStop ? 0 : -1)

  const scrollToIndex = React.useCallback(
    (index: number) => {
      const scroller = treeRef.current
      if (!scroller || index < 0) return
      const top = index * rowHeight
      const bottom = top + rowHeight
      if (top < scroller.scrollTop) {
        scroller.scrollTop = Math.max(0, top - 1)
      } else if (bottom > scroller.scrollTop + scroller.clientHeight) {
        scroller.scrollTop = bottom - scroller.clientHeight + 1
      }
    },
    [rowHeight]
  )

  const focusRow = React.useCallback(
    (index: number) => {
      if (index < 0 || index >= rows.length) return
      scrollToIndex(index)
      setPendingFocusPath(rows[index].key)
    },
    [rows, scrollToIndex]
  )

  React.useEffect(() => {
    if (!pendingFocusPath) return
    const row = treeRef.current?.querySelector<HTMLElement>(
      `[data-scope="${CSS.escape(pendingFocusPath)}"]`
    )
    if (!row) return
    row.focus()
    queueMicrotask(() => setPendingFocusPath(null))
  }, [end, pendingFocusPath, start])

  // 选中范围变化（点击 / 从别处跳转）时把该行滚进视口；虚拟滚动下不能靠
  // 行是否已挂载来判断。切页刷新时 scope 可能指向已消失的文件，忽略即可。
  const lastScopedRef = React.useRef<string | null>(null)
  React.useEffect(() => {
    if (!scope) {
      lastScopedRef.current = null
      return
    }
    if (lastScopedRef.current === scope) return
    const index = indexOfKey.get(scope)
    if (index === undefined) return
    lastScopedRef.current = scope
    scrollToIndex(index)
  }, [scope, indexOfKey, scrollToIndex])

  const onTreeKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const target = (event.target as HTMLElement).closest<HTMLElement>(
      "[data-scope]"
    )
    const path = target?.dataset.scope
    if (!target || !path) return
    const index = indexOfKey.get(path) ?? -1

    if (
      event.key === "ArrowDown" ||
      event.key === "ArrowUp" ||
      event.key === "Home" ||
      event.key === "End"
    ) {
      event.preventDefault()
      focusRow(nextRowIndex(event.key, index, rowCount))
      return
    }

    if (path !== "all" && rows[index]?.kind === "dir") {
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

  const renderRow = (row: CaseTreeRow) => {
    const rowTab = rowTabIndex(row.key)
    if (row.kind === "all") {
      return (
        <div
          key="all"
          role="treeitem"
          tabIndex={rowTab}
          data-scope="all"
          data-tree-row="true"
          aria-level={1}
          aria-selected={scope === null}
          onClick={() => onSelectScope(null)}
          onFocus={() => setFocusPath("all")}
          title="全部用例（项目相对路径）"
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
      )
    }

    const entry = row.entry
    if (!entry) return null
    if (entry.kind === "dir") {
      return (
        <div
          key={row.key}
          role="treeitem"
          tabIndex={rowTab}
          data-scope={row.key}
          data-tree-row="true"
          aria-level={row.level}
          aria-selected={scope === entry.path}
          aria-expanded={row.expanded}
          onClick={() => onSelectScope(entry.path)}
          onFocus={() => setFocusPath(entry.path)}
          title={entry.path}
          style={indent(row.depth)}
          className={cn(
            rowBase,
            "font-medium text-foreground/80",
            scope === entry.path && rowActive
          )}
        >
          <button
            type="button"
            tabIndex={-1}
            aria-label={`${row.expanded ? "折叠" : "展开"} ${entry.label}`}
            onClick={(event) => {
              event.stopPropagation()
              onToggleDir(entry.path)
            }}
            className="grid size-[15px] shrink-0 place-items-center rounded text-muted-foreground/70 hover:bg-border/60 hover:text-foreground"
          >
            {row.expanded ? (
              <ChevronDownIcon className="size-2.5" aria-hidden="true" />
            ) : (
              <ChevronRightIcon className="size-2.5" aria-hidden="true" />
            )}
          </button>
          <FolderIcon
            className="size-3 shrink-0 text-muted-foreground/70"
            aria-hidden="true"
          />
          <span className="truncate">{entry.label}</span>
          <span className="ml-auto text-xs tabular-nums text-muted-foreground/60">
            {entry.count}
          </span>
        </div>
      )
    }

    return (
      <div
        key={row.key}
        role="treeitem"
        tabIndex={rowTab}
        data-scope={entry.path}
        data-tree-row="true"
        aria-level={row.level}
        aria-selected={scope === entry.path}
        onClick={() => onSelectScope(entry.path)}
        onFocus={() => setFocusPath(entry.path)}
        title={`${entry.path} · ${gitStateLabel(entry.git)}`}
        style={indent(row.depth)}
        className={cn(rowBase, scope === entry.path && rowActive)}
      >
        <span className="size-[15px] shrink-0" aria-hidden="true" />
        <FileCodeIcon
          className="size-3 shrink-0 text-muted-foreground/70"
          aria-hidden="true"
        />
        <span className="truncate">{entry.label}</span>
        <span title={gitStateTooltip(entry.git)}>
          <GitDot state={entry.git} />
        </span>
        <span className="ml-auto text-xs tabular-nums text-muted-foreground/60">
          {entry.count}
        </span>
      </div>
    )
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
            {badge ? (
              <span
                className="ml-auto inline-flex h-5 shrink-0 items-center rounded border border-border bg-background px-1 font-mono text-xs font-medium tracking-normal text-muted-foreground/60"
                title={roots.join("\n")}
              >
                {badge}
              </span>
            ) : null}
            <button
              type="button"
              aria-label="收起用例模块"
              title="收起用例模块"
              aria-expanded={true}
              onClick={toggleCollapsed}
              className={cn(
                "grid size-5 shrink-0 place-items-center rounded text-muted-foreground/70 hover:bg-border/60 hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/40 focus-visible:outline-none",
                !badge && "ml-auto"
              )}
            >
              <PanelLeftCloseIcon className="size-3.5" aria-hidden="true" />
            </button>
          </div>

          <div
            ref={treeRef}
            role="tree"
            aria-label="用例模块树"
            onKeyDown={onTreeKeyDown}
            className="min-h-0 flex-1 overflow-y-auto px-1.5"
          >
            <div
              aria-hidden="true"
              style={{ height: start * rowHeight + PADDING_TOP }}
            />
            {shown.map(renderRow)}
            <div
              aria-hidden="true"
              style={{
                height:
                  (rowCount > end ? (rowCount - end) * rowHeight : 0) +
                  PADDING_BOTTOM,
              }}
            />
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
