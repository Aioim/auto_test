/**
 * 数据文件树：全部数据 → 目录 → YAML 文件。
 *
 * 文件是最后层级，负责过滤数据组列表；group 只在中间列表里选中，
 * 不在树里重复渲染。与用例模块树共用 roving tabindex / 方向键行为，
 * 并支持拖拽调宽与收起。
 *
 * 行数可能是上万级（目录展开后每个 YAML 一行），所以行列表先压平再虚拟滚动：
 * 只挂视口内的行，键盘上下/Home/End 按行号移动后滚动再聚焦，不依赖目标行
 * 已经在 DOM 里。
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
import { rowWindow, nextRowIndex } from "@/lib/row-window"
import { GitDot } from "../../git/components/git-badge"
import {
  activeDataRootPath,
  gitStateLabel,
  gitStateTooltip,
} from "../../git/lib/git-assets"
import { flattenDataTree, type DataTreeRow } from "../lib/tree-rows"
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

/** Row height of `min-h-7` + the row's line box; measured once mounted. */
const DEFAULT_ROW_HEIGHT = 28
const OVERSCAN = 8
/** Padding lives in the spacers so row N is exactly at `N * rowHeight`. */
const PADDING_TOP = 6
const PADDING_BOTTOM = 8

const rowBase =
  "flex min-h-7 w-full cursor-pointer items-center gap-1.5 rounded px-1.5 text-left text-xs text-muted-foreground select-none transition-colors hover:bg-muted/70 hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/40 focus-visible:outline-none"

const rowActive =
  "bg-muted font-medium text-foreground shadow-[inset_0_0_0_1px_var(--border)]"

const indent = (depth: number) => ({ paddingLeft: 6 + depth * 18 })

/** 数据根的叶子名（`test_data/test_cases` → `test_cases/`），不写死 v1 目录。 */
function dataRootLabel(): string {
  const leaf = activeDataRootPath().split("/").filter(Boolean).pop()
  return leaf ? `${leaf}/` : "data/"
}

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

  const rows = React.useMemo(
    () => flattenDataTree(entries, expanded),
    [entries, expanded]
  )
  const indexOfKey = React.useMemo(() => {
    const map = new Map<string, number>()
    rows.forEach((row, index) => map.set(row.key, index))
    return map
  }, [rows])

  const [viewport, setViewport] = React.useState({ top: 0, height: 0 })
  const [rowHeight, setRowHeight] = React.useState(DEFAULT_ROW_HEIGHT)
  const [pendingFocusKey, setPendingFocusKey] = React.useState<string | null>(
    null
  )

  // 滚动 / 尺寸变化只更新视口窗口；行高首次渲染后实测，避免 CSS 的
  // box-sizing / 行内边距改动把占位高度算错。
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
  const pendingIndex = pendingFocusKey
    ? (indexOfKey.get(pendingFocusKey) ?? -1)
    : -1
  // 只挂视口内的行；键盘刚移到的行即使不在窗口内也先纳入，渲染完再聚焦。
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
  const tabStopKey = renderedKeys.has(focusKey)
    ? focusKey
    : (shown[0]?.key ?? "all")
  const rowTabIndex = (key: string) => (key === tabStopKey ? 0 : -1)
  const allActive = !file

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
      setPendingFocusKey(rows[index].key)
    },
    [rows, scrollToIndex]
  )

  React.useEffect(() => {
    if (!pendingFocusKey) return
    const row = treeRef.current?.querySelector<HTMLElement>(
      `[data-tree-key="${CSS.escape(pendingFocusKey)}"]`
    )
    if (!row) return
    row.focus()
    queueMicrotask(() => setPendingFocusKey(null))
  }, [end, pendingFocusKey, start])

  // 从用例页「在测试数据中查看」跳过来时把目标文件滚进视口；目录可能还没展开，
  // 等 flatten 出这一行后再滚（所以只在命中时记录已处理）。
  const lastRevealedFile = React.useRef<string | null>(null)
  React.useEffect(() => {
    if (!file) {
      lastRevealedFile.current = null
      return
    }
    if (lastRevealedFile.current === file) return
    const index = indexOfKey.get(`file:${file}`)
    if (index === undefined) return
    lastRevealedFile.current = file
    scrollToIndex(index)
  }, [file, indexOfKey, scrollToIndex])

  const onTreeKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const target = (event.target as HTMLElement).closest<HTMLElement>(
      "[data-tree-key]"
    )
    const key = target?.dataset.treeKey ?? focusKey
    const index = indexOfKey.get(key) ?? -1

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

  const renderRow = (row: DataTreeRow) => {
    const rowTab = rowTabIndex(row.key)
    if (row.kind === "all") {
      return (
        <div
          key="all"
          role="treeitem"
          tabIndex={rowTab}
          data-tree-key="all"
          data-tree-row="true"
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
      )
    }

    if (row.kind === "dir") {
      const entry = row.entry
      if (!entry || entry.kind !== "dir") return null
      return (
        <div
          key={row.key}
          role="treeitem"
          tabIndex={rowTab}
          data-tree-key={row.key}
          data-tree-row="true"
          aria-level={row.level}
          aria-expanded={row.expanded}
          aria-selected={false}
          onClick={() => onToggle(row.key)}
          onFocus={() => setFocusKey(row.key)}
          title={entry.path}
          style={indent(row.depth)}
          className={cn(rowBase, "font-medium text-foreground/80")}
        >
          <button
            type="button"
            tabIndex={-1}
            aria-label={`${row.expanded ? "折叠" : "展开"} ${entry.name}`}
            onClick={(event) => {
              event.stopPropagation()
              onToggle(row.key)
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
          <span className="truncate">{entry.name}/</span>
          <span className="ml-auto text-xs tabular-nums text-muted-foreground/60">
            {entry.groups}
          </span>
        </div>
      )
    }

    const entry = row.entry
    if (!entry || entry.kind !== "file") return null
    return (
      <div
        key={row.key}
        role="treeitem"
        tabIndex={rowTab}
        data-tree-key={row.key}
        data-tree-row="true"
        aria-level={row.level}
        aria-selected={file === entry.file}
        onClick={() => onSelectFile(entry.file)}
        onFocus={() => setFocusKey(row.key)}
        title={`${entry.path} · ${gitStateLabel(entry.git)}`}
        style={indent(row.depth)}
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
  }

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
              {dataRootLabel()}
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
            className="min-h-0 flex-1 overflow-y-auto px-1.5"
            onKeyDown={onTreeKeyDown}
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
