/**
 * 用例管理页。
 *
 * 数据来自 `createCaseIndex()`（pytest 收集 + 最近一次运行的只读快照）；页面只负责
 * 过滤、选择、详情与复制命令。没有模拟执行、没有假分页、没有写文件的入口。
 */

import * as React from "react"
import { toast as sonnerToast } from "sonner"

import type { ShellRecentRun } from "@/components/app-sidebar"
import { CaseAiPanel } from "./components/case-ai-panel"
import { CaseDetailSheet } from "./components/case-detail-sheet"
import { CaseModuleTree } from "./components/case-module-tree"
import { CasePageHead } from "./components/case-page-head"
import { CaseTable } from "./components/case-table"
import { CaseToolbar } from "./components/case-toolbar"
import { buildFacts } from "./data/case-ai"
import { STATE_LABEL } from "./data/case-labels"
import { countGitFilters } from "../git/lib/git-assets"
import type { GitFilter } from "../git/types"
import { copyText } from "./lib/clipboard"
import { MAX_BATCH_CASES, nodeidCommand, pytestCommand } from "./lib/case-command"
import {
  applyCaseFilters,
  countsOf,
  markerOptions,
  skipKindOptions,
  sortCases,
  treeOf,
} from "./lib/case-filters"
import {
  createCaseIndex,
  formatDuration,
  formatGeneratedAt,
  isFailed,
} from "./lib/case-health"
import type {
  BoundFilter,
  CaseAction,
  CaseFilters,
  CaseQuick,
  CaseTab,
  DetailTab,
  SkipKind,
  SortKey,
} from "./types"
import "./case-page.css"

const PAGE_SIZE = 100

const INITIAL_FILTERS: CaseFilters = {
  tab: "all",
  quick: "none",
  q: "",
  scope: null,
  markers: [],
  skipKinds: [],
  bound: "any",
  git: [],
  sort: "order",
}

export type CaseManagementPageProps = {
  /** 页面常驻挂载，只有可见页响应快捷键、body class 与弹层。 */
  active: boolean
  aiOpen: boolean
  onAiOpenChange: (open: boolean) => void
  settingsOpen: boolean
  onOpenSettings: () => void
  /** 回填侧栏计数，保证导航数字与列表同源。 */
  onCountChange: (count: number) => void
  onRecentRunsChange: (runs: ShellRecentRun[]) => void
  /** 跳到测试数据页，可选定位到某个 YAML group。 */
  onOpenCatalog?: (target?: { file: string; group: string }) => void
}

export default function CaseManagementPage({
  active,
  aiOpen,
  onAiOpenChange,
  settingsOpen,
  onOpenSettings,
  onCountChange,
  onRecentRunsChange,
  onOpenCatalog,
}: CaseManagementPageProps) {
  const [index] = React.useState(() => createCaseIndex())
  const items = index.items

  const counts = React.useMemo(() => countsOf(items), [items])
  const tree = React.useMemo(() => treeOf(items), [items])
  const markers = React.useMemo(() => markerOptions(items), [items])
  const skipKinds = React.useMemo(() => skipKindOptions(items), [items])
  const facts = React.useMemo(() => buildFacts(items, index.meta), [items, index.meta])

  const [filters, setFilters] = React.useState<CaseFilters>(INITIAL_FILTERS)
  const [page, setPage] = React.useState(0)
  const [checked, setChecked] = React.useState<Set<string>>(() => new Set())
  // 列表内展开的源码行：按 nodeid 记录，翻页/筛选后仍保留。
  const [expandedSource, setExpandedSource] = React.useState<Set<string>>(
    () => new Set()
  )
  const [expanded, setExpanded] = React.useState<Set<string>>(
    () => new Set(tree.map((dir) => dir.path))
  )

  const [activeId, setActiveId] = React.useState<string | null>(null)
  const [detailOpen, setDetailOpen] = React.useState(false)
  const [detailTab, setDetailTab] = React.useState<DetailTab>("overview")

  const searchRef = React.useRef<HTMLInputElement>(null)
  const focusTimer = React.useRef<number | null>(null)

  const notify = React.useCallback(
    (message: string, kind?: "warn") => {
      if (kind === "warn") sonnerToast.warning(message)
      else sonnerToast.success(message)
    },
    []
  )

  const copy = React.useCallback(
    (text: string, message: string) => {
      void copyText(text).then((ok) => {
        if (ok) notify(message)
        else notify("复制失败，请手动选择文本", "warn")
      })
    },
    [notify]
  )

  const visible = React.useMemo(
    () => applyCaseFilters(items, filters),
    [items, filters]
  )
  // Git 计数跟随“除 Git 外的当前筛选”，这样勾选 Git 时数字不会跳，
  // 搜索 / 目录 / 标记变化时也能看到当前范围内各状态的分布。
  const gitScope = React.useMemo(
    () => applyCaseFilters(items, { ...filters, git: [] }),
    [items, filters]
  )
  const gitCounts = React.useMemo(
    () => countGitFilters(gitScope.map((item) => item.git)),
    [gitScope]
  )

  const pageCount = Math.max(1, Math.ceil(visible.length / PAGE_SIZE))
  const currentPage = Math.min(page, pageCount - 1)
  const pageRows = React.useMemo(
    () => visible.slice(currentPage * PAGE_SIZE, (currentPage + 1) * PAGE_SIZE),
    [visible, currentPage]
  )

  const activeCase = React.useMemo(
    () => items.find((item) => item.id === activeId) ?? null,
    [items, activeId]
  )
  const checkedCases = React.useMemo(
    () => items.filter((item) => checked.has(item.id)),
    [items, checked]
  )

  const visibleIdSet = React.useMemo(
    () => new Set(visible.map((item) => item.id)),
    [visible]
  )
  const hiddenChecked = React.useMemo(
    () => [...checked].filter((id) => !visibleIdSet.has(id)).length,
    [checked, visibleIdSet]
  )

  // 从 AI 面板打开的用例可能被当前筛选排除：此时用全量做翻页上下文。
  const navigationCases = React.useMemo(() => {
    if (activeCase && visibleIdSet.has(activeCase.id)) return visible
    return sortCases(items, filters.sort)
  }, [activeCase, visible, visibleIdSet, items, filters.sort])
  const activeIndex = activeCase
    ? navigationCases.findIndex((item) => item.id === activeCase.id)
    : -1

  const scopeLabel = React.useMemo(() => {
    if (!filters.scope) return "全部用例"
    for (const dir of tree) {
      if (dir.path === filters.scope) return dir.label
      const file = dir.files.find((entry) => entry.path === filters.scope)
      if (file) return file.label
    }
    return filters.scope
  }, [filters.scope, tree])

  const contextLabel = activeCase ? activeCase.displayTitle : scopeLabel

  const rangeText =
    visible.length === 0
      ? "0 / 0"
      : `${currentPage * PAGE_SIZE + 1}–${currentPage * PAGE_SIZE + pageRows.length} / ${visible.length}`
  const pageLabel = pageCount > 1 ? `第 ${currentPage + 1} / ${pageCount} 页` : ""

  const focusSearch = React.useCallback(() => {
    const input = searchRef.current
    if (!input) return
    input.focus()
    input.select()
  }, [])

  const focusRow = React.useCallback((id: string | null) => {
    if (!id) {
      searchRef.current?.focus()
      return
    }
    const row = document.querySelector<HTMLElement>(
      `tr[data-case-id="${CSS.escape(id)}"]`
    )
    ;(row ?? searchRef.current)?.focus()
  }, [])

  const syncActive = React.useCallback(
    (rows: readonly { id: string }[]) => {
      if (!activeId) return
      if (rows.some((item) => item.id === activeId)) return
      setDetailTab("overview")
      if (!rows.length) {
        setDetailOpen(false)
        setActiveId(null)
        return
      }
      setActiveId(rows[0].id)
    },
    [activeId]
  )

  const applyFilters = React.useCallback(
    (patch: Partial<CaseFilters>) => {
      const next = { ...filters, ...patch }
      setFilters(next)
      setPage(0)
      syncActive(applyCaseFilters(items, next))
    },
    [filters, items, syncActive]
  )

  const setQuick = React.useCallback(
    (quick: CaseQuick) => {
      applyFilters({ quick: filters.quick === quick ? "none" : quick })
    },
    [applyFilters, filters.quick]
  )

  const toggleMarker = (marker: string) => {
    applyFilters({
      markers: filters.markers.includes(marker)
        ? filters.markers.filter((item) => item !== marker)
        : [...filters.markers, marker],
    })
  }

  const toggleSkipKind = (kind: SkipKind) => {
    applyFilters({
      skipKinds: filters.skipKinds.includes(kind)
        ? filters.skipKinds.filter((item) => item !== kind)
        : [...filters.skipKinds, kind],
    })
  }

  const toggleGit = (filter: GitFilter) => {
    applyFilters({
      git: filters.git.includes(filter)
        ? filters.git.filter((item) => item !== filter)
        : [...filters.git, filter],
    })
  }

  const setBound = (bound: BoundFilter) => applyFilters({ bound })

  const clearFacets = () =>
    applyFilters({ markers: [], skipKinds: [], bound: "any", git: [], quick: "none" })

  const showUnsubmitted = React.useCallback(() => {
    // 保留搜索 / 目录 / tab 等上下文，只切换 Git 维度；
    // 否则从“已合入”空态点过来会把用户刚输入的搜索条件一起清掉。
    applyFilters({ git: ["unsubmitted"] })
  }, [applyFilters])

  const clearGit = React.useCallback(() => {
    applyFilters({ git: [] })
  }, [applyFilters])

  const clearAll = React.useCallback(() => {
    const next: CaseFilters = { ...INITIAL_FILTERS, sort: filters.sort }
    setFilters(next)
    setPage(0)
    syncActive(applyCaseFilters(items, next))
  }, [filters.sort, items, syncActive])

  const emptyState = React.useMemo(() => {
    if (filters.git.length === 1) {
      const filter = filters.git[0]
      if (filter === "merged") {
        return {
          title: "没有已合入的用例",
          hint: "当前筛选范围内还没有内容进入远端默认分支；engine/ 可能尚未提交。",
          actionLabel: "查看未提交",
          onAction: showUnsubmitted,
        }
      }
      if (filter === "committed") {
        return {
          title: "没有待合并的用例",
          hint: "当前筛选范围内的文件没有“已提交但未合入”的状态。",
          actionLabel: "查看未提交",
          onAction: showUnsubmitted,
        }
      }
      if (filter === "ignored") {
        return {
          title: "没有已忽略的用例",
          hint: "当前筛选范围内没有被 .gitignore 排除的用例文件。",
          actionLabel: "清除 Git 筛选",
          onAction: clearGit,
        }
      }
      return {
        title: "没有未提交的用例",
        hint: "当前筛选范围内的文件都已提交；可以清除 Git 筛选查看全部。",
        actionLabel: "清除 Git 筛选",
        onAction: clearGit,
      }
    }

    if (filters.quick === "needsMeta") {
      return {
        title: "没有待完善用例",
        hint: "当前范围内所有用例都有 marker 或 feature/story。",
        actionLabel: "清除快速视图",
        onAction: () => setQuick("none"),
      }
    }
    if (filters.quick === "attention") {
      return {
        title: "当前没有需关注用例",
        hint: "没有跳过、失败或未运行；可以清除快速视图查看全部。",
        actionLabel: "清除快速视图",
        onAction: () => setQuick("none"),
      }
    }
    if (filters.quick === "skipped") {
      return {
        title: "当前没有跳过用例",
        hint: "当前范围内没有静态 skipif 或上次运行跳过。",
        actionLabel: "清除快速视图",
        onAction: () => setQuick("none"),
      }
    }
    if (filters.quick === "unrun") {
      return {
        title: "当前没有未运行用例",
        hint: "索引快照已经覆盖当前范围内的全部用例。",
        actionLabel: "清除快速视图",
        onAction: () => setQuick("none"),
      }
    }
    if (filters.quick === "failed") {
      return {
        title: "当前没有失败用例",
        hint: "索引快照里没有 failed / error。",
        actionLabel: "清除快速视图",
        onAction: () => setQuick("none"),
      }
    }

    if (filters.tab === "business") {
      return {
        title: "没有带业务标签的用例",
        hint: "给用例补 allure feature/story 后，会出现在这里；当前索引里只有 17 条业务模板。",
        actionLabel: "查看全部用例",
        onAction: clearAll,
      }
    }
    if (filters.tab === "sample") {
      return {
        title: "没有示例用例",
        hint: "e2e 目录下没有未标记 feature/story 的演示用例。",
        actionLabel: "查看全部用例",
        onAction: clearAll,
      }
    }
    if (filters.tab === "framework") {
      return {
        title: "没有框架自测用例",
        hint: "当前范围没有 unit 或 API Client 离线测试。",
        actionLabel: "查看全部用例",
        onAction: clearAll,
      }
    }
    return undefined
  }, [
    clearAll,
    clearGit,
    filters.git,
    filters.quick,
    filters.tab,
    setQuick,
    showUnsubmitted,
  ])

  const selectScope = (path: string | null) => {
    applyFilters({ scope: path })
    if (path) {
      const dir = path.split("/").slice(0, 2).join("/")
      setExpanded((prev) => new Set(prev).add(dir))
    }
  }

  const toggleDir = (path: string) => {
    const isExpanded = expanded.has(path)
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(path)) next.delete(path)
      else next.add(path)
      return next
    })
    // 折叠时把落在该目录下的 scope 收回到目录本身，避免列表和树对不上。
    if (isExpanded && filters.scope?.startsWith(`${path}/`)) {
      applyFilters({ scope: path })
    }
  }

  const openCase = React.useCallback((id: string) => {
    setActiveId(id)
    setDetailTab("overview")
    setDetailOpen(true)
  }, [])

  const stepCase = (delta: number) => {
    if (activeIndex < 0) return
    const target = navigationCases[activeIndex + delta]
    if (!target) return
    setActiveId(target.id)
    if (focusTimer.current !== null) window.clearTimeout(focusTimer.current)
    focusTimer.current = window.setTimeout(() => {
      focusTimer.current = null
      const selector =
        delta > 0
          ? '[aria-label="下一条用例"]:not([disabled])'
          : '[aria-label="上一条用例"]:not([disabled])'
      const next =
        document.querySelector<HTMLButtonElement>(selector) ??
        document.querySelector<HTMLButtonElement>('[aria-label="关闭详情"]')
      next?.focus()
    }, 30)
  }

  const toggleChecked = (id: string) => {
    setChecked((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const toggleSource = React.useCallback((id: string) => {
    setExpandedSource((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }, [])

  const toggleAll = () => {
    const ids = pageRows.map((item) => item.id)
    const allSelected = ids.length > 0 && ids.every((id) => checked.has(id))
    setChecked((prev) => {
      const next = new Set(prev)
      if (allSelected) ids.forEach((id) => next.delete(id))
      else ids.forEach((id) => next.add(id))
      return next
    })
  }

  const copySelection = () => {
    if (checkedCases.length > MAX_BATCH_CASES) {
      notify(
        `一次最多复制 ${MAX_BATCH_CASES} 条用例的运行命令，请分批选择`,
        "warn"
      )
      return
    }
    const command = pytestCommand(checkedCases)
    if (!command) {
      notify("请先勾选用例", "warn")
      return
    }
    copy(command, `已复制 ${checkedCases.length} 条用例的运行命令`)
  }

  const rowAction = (id: string, action: CaseAction) => {
    const item = items.find((entry) => entry.id === id)
    if (!item) return
    switch (action) {
      case "copy-command":
        copy(nodeidCommand(item), "已复制运行命令")
        return
      case "copy-nodeid":
        copy(item.id, "已复制 nodeid")
        return
      case "copy-path":
        copy(`${item.file}:${item.line}`, "已复制 路径:行")
        return
      case "open-source":
        setActiveId(id)
        setDetailTab("source")
        setDetailOpen(true)
        return
      case "open-data":
        if (item.data) openCatalogAt(item.data.file, item.data.group)
        return
    }
  }

  const openCatalogAt = (file: string, group: string) => {
    setDetailOpen(false)
    if (onOpenCatalog) onOpenCatalog({ file, group })
    else notify(`打开测试数据 · ${file}#${group}`, "warn")
  }

  React.useEffect(() => {
    if (!active) return
    document.body.classList.toggle("case-sheet-open", detailOpen)
    return () => document.body.classList.remove("case-sheet-open")
  }, [active, detailOpen])

  // 源码页的 Sheet 更宽，toast 需要同步避让（见 case-page.css）。
  React.useEffect(() => {
    if (!active) return
    document.body.classList.toggle(
      "case-source-open",
      detailOpen && detailTab === "source"
    )
    return () => document.body.classList.remove("case-source-open")
  }, [active, detailOpen, detailTab])

  React.useEffect(() => {
    if (!active) return
    document.body.classList.toggle("case-ai-open", aiOpen)
    return () => document.body.classList.remove("case-ai-open")
  }, [active, aiOpen])

  // 外壳的侧栏计数与最近运行只消费页面数据，避免导航里再写死一份。
  React.useEffect(() => {
    onCountChange(index.meta.caseCount)
  }, [onCountChange, index.meta.caseCount])

  const recentRuns = React.useMemo<ShellRecentRun[]>(() => {
    const withRun = items.filter((item) => item.lastRun)
    const ranked = [...withRun].sort((left, right) => {
      const rank = (item: (typeof withRun)[number]) => (isFailed(item) ? 0 : 1)
      return (
        rank(left) - rank(right) ||
        (right.lastRun?.durationMs ?? 0) - (left.lastRun?.durationMs ?? 0)
      )
    })
    return ranked.slice(0, 3).map((item) => ({
      id: item.id,
      title: item.displayTitle,
      meta: `${STATE_LABEL[item.lastRun!.state]} · ${formatDuration(
        item.lastRun!.durationMs
      )} · ${formatGeneratedAt(index.meta.generatedAt)}`,
      tone: isFailed(item) ? "bad" : "ok",
    }))
  }, [items, index.meta.generatedAt])

  React.useEffect(() => {
    onRecentRunsChange(recentRuns)
  }, [onRecentRunsChange, recentRuns])

  React.useEffect(
    () => () => {
      if (focusTimer.current !== null) window.clearTimeout(focusTimer.current)
    },
    []
  )

  const hasBeenInactive = React.useRef(false)
  React.useEffect(() => {
    if (!active) {
      hasBeenInactive.current = true
      return
    }
    if (hasBeenInactive.current) focusSearch()
  }, [active, focusSearch])

  React.useEffect(() => {
    // 页面常驻后台，只有可见时才响应全局快捷键，避免和数据页抢键。
    if (!active) return

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.isComposing || event.keyCode === 229) return
      if (event.defaultPrevented) return

      const target = event.target as HTMLElement | null
      const editable =
        target?.tagName === "INPUT" ||
        target?.tagName === "TEXTAREA" ||
        target?.tagName === "SELECT" ||
        target?.isContentEditable
      const ctrlOrMeta = event.ctrlKey || event.metaKey

      if (event.key === "Escape") {
        if (settingsOpen || detailOpen) return
        if (aiOpen) {
          const panel = document.getElementById("case-ai-panel")
          if (panel?.contains(document.activeElement)) {
            onAiOpenChange(false)
            return
          }
        }
        return
      }

      if (
        event.key === "/" &&
        !ctrlOrMeta &&
        !editable &&
        !settingsOpen &&
        !detailOpen
      ) {
        event.preventDefault()
        focusSearch()
        return
      }

      if (!ctrlOrMeta || event.altKey) return

      if (event.key === ",") {
        event.preventDefault()
        if (!detailOpen) onOpenSettings()
        return
      }

      if (event.key.toLowerCase() === "j") {
        event.preventDefault()
        if (!settingsOpen && !detailOpen) onAiOpenChange(!aiOpen)
        return
      }

      if (event.key.toLowerCase() === "k") {
        event.preventDefault()
        if (!settingsOpen && !detailOpen) focusSearch()
      }
    }

    window.addEventListener("keydown", onKeyDown)
    return () => window.removeEventListener("keydown", onKeyDown)
  }, [
    active,
    aiOpen,
    detailOpen,
    focusSearch,
    onAiOpenChange,
    onOpenSettings,
    settingsOpen,
  ])

  return (
    <>
      <div className="flex min-h-0 flex-1">
        <div className="flex min-w-0 flex-1 flex-col gap-2 p-2">
          <CasePageHead
            meta={index.meta}
            counts={counts}
            quick={filters.quick}
            onQuickChange={setQuick}
            fileCount={index.meta.fileCount}
            gitCounts={gitCounts}
            activeGit={filters.git}
            onToggleGit={toggleGit}
            onClearGit={clearGit}
            onShowUnsubmitted={showUnsubmitted}
            onCopy={copy}
          />

          <section
            aria-label="用例列表"
            className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-[10px] border border-border bg-background shadow-xs"
          >
            <CaseToolbar
              filters={filters}
              counts={counts}
              gitCounts={gitCounts}
              markers={markers}
              skipKinds={skipKinds}
              searchRef={searchRef}
              onTabChange={(tab: CaseTab) => applyFilters({ tab })}
              onQuickChange={setQuick}
              onSearchChange={(q) => applyFilters({ q })}
              onToggleMarker={toggleMarker}
              onToggleSkipKind={toggleSkipKind}
              onToggleGit={toggleGit}
              onBoundChange={setBound}
              onClearFacets={clearFacets}
              onClearAll={clearAll}
              onSortChange={(sort: SortKey) => applyFilters({ sort })}
            />

            <div className="flex min-h-0 flex-1">
              <CaseModuleTree
                tree={tree}
                total={counts.all}
                scope={filters.scope}
                expanded={expanded}
                onSelectScope={selectScope}
                onToggleDir={toggleDir}
              />

              <div className="flex min-w-0 flex-1 flex-col">
                <CaseTable
                  rows={pageRows}
                  checked={checked}
                  activeId={activeId}
                  sort={filters.sort}
                  onRowClick={openCase}
                  onToggleChecked={toggleChecked}
                  onToggleAll={toggleAll}
                  onRowAction={rowAction}
                  onSort={(sort) => applyFilters({ sort })}
                  onClearFilters={clearAll}
                  expandedSource={expandedSource}
                  onToggleSource={toggleSource}
                  onCopy={copy}
                  rangeText={rangeText}
                  pageLabel={pageLabel}
                  canPrev={currentPage > 0}
                  canNext={currentPage < pageCount - 1}
                  onPrevPage={() => setPage((prev) => Math.max(0, prev - 1))}
                  onNextPage={() =>
                    setPage((prev) => Math.min(pageCount - 1, prev + 1))
                  }
                  selectionCount={checked.size}
                  hiddenCount={hiddenChecked}
                  onClearSelection={() => setChecked(new Set())}
                  onCopySelectionCommand={copySelection}
                  snapshotAt={index.meta.generatedAt}
                  emptyState={emptyState}
                />
              </div>
            </div>
          </section>
        </div>

        <CaseAiPanel
          open={active && aiOpen}
          onClose={() => onAiOpenChange(false)}
          contextLabel={contextLabel}
          facts={facts}
          activeCaseId={activeCase?.id ?? null}
          onOpenCase={(id) => {
            onAiOpenChange(false)
            openCase(id)
          }}
          onOpenSource={(id) => {
            onAiOpenChange(false)
            setActiveId(id)
            setDetailTab("source")
            setDetailOpen(true)
          }}
          onCopy={copy}
        />
      </div>

      <CaseDetailSheet
        open={active && detailOpen && Boolean(activeCase)}
        onOpenChange={(open) => {
          if (!open) setDetailOpen(false)
        }}
        item={activeCase}
        detailTab={detailTab}
        onDetailTabChange={setDetailTab}
        index={activeIndex}
        total={navigationCases.length}
        canPrev={activeIndex > 0}
        canNext={activeIndex >= 0 && activeIndex < navigationCases.length - 1}
        onPrev={() => stepCase(-1)}
        onNext={() => stepCase(1)}
        onRestoreFocus={() => focusRow(activeId)}
        onCopy={copy}
        onOpenData={openCatalogAt}
        snapshotAt={index.meta.generatedAt}
      />
    </>
  )
}
