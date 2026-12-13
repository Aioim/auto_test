/**
 * 运行中心页面。
 *
 * 数据来自 workspace 的 `workspace.runs` 投影（宿主账本）：`run.finished` 与
 * 手动刷新驱动更新。页面只做筛选、对比与查看，不执行用例、不写产物。
 */

import * as React from "react"
import { toast as sonnerToast } from "sonner"

import { PaneResizer } from "@/components/pane-resizer"
import type { ShellRecentRun } from "@/components/app-sidebar"
import { WorkspaceRefreshButton } from "@/features/workspace/components/workspace-controls"
import {
  ensureRuns,
  getWorkspaceState,
  refreshWorkspace,
  useWorkspaceState,
} from "@/features/workspace/store"
import { copyText } from "@/features/cases/lib/clipboard"
import { EMPTY_RUN_INDEX } from "./lib/empty-index"
import { RunDetail, type RunDetailTab } from "./components/run-detail"
import { RunEmpty } from "./components/run-empty"
import { RunList } from "./components/run-list"
import { RunPageHead, RunSourceChip } from "./components/run-page-head"
import { RunImport } from "./components/run-import"
import { RunToolbar } from "./components/run-toolbar"
import {
  filterRuns,
  INITIAL_CASE_FILTERS,
  INITIAL_RUN_FILTERS,
  runTabCounts,
  type CaseFilters,
  type RunFilters,
} from "./lib/run-filters"
import { formatRunTime, runSummaryLine } from "./lib/run-format"
import "./run-center-page.css"

const LIST_WIDTH_KEY = "run-list-width"
const LIST_WIDTH_MIN = 248
const LIST_WIDTH_MAX = 420
const LIST_WIDTH_DEFAULT = 300

function readListWidth(): number | null {
  if (typeof window === "undefined") return null
  try {
    const raw = window.localStorage.getItem(LIST_WIDTH_KEY)
    if (!raw) {
      // 窄窗口先给详情让宽度：1024 下 300px 列表会让用例表只剩 ~450px。
      return window.innerWidth < 1180 ? 264 : null
    }
    const value = Number(raw)
    if (!Number.isFinite(value)) return null
    return Math.max(LIST_WIDTH_MIN, Math.min(LIST_WIDTH_MAX, value))
  } catch {
    return null
  }
}

export type RunCenterPageProps = {
  /** 页面常驻挂载，只有可见页响应全局快捷键。 */
  active: boolean
  settingsOpen: boolean
  onOpenSettings: () => void
  /** 侧栏「运行中心」计数与「最近运行」都由本页回填。 */
  onCountChange: (count: number) => void
  onRecentRunsChange: (runs: ShellRecentRun[]) => void
  onNavStatusChange: (node: React.ReactNode) => void
  /** 从侧栏「最近运行」跳过来时定位到某次运行；不带 runId 表示只切页。 */
  focus?: { runId?: string } | null
}

export default function RunCenterPage({
  active,
  settingsOpen,
  onOpenSettings,
  onCountChange,
  onRecentRunsChange,
  onNavStatusChange,
  focus,
}: RunCenterPageProps) {
  const workspaceState = useWorkspaceState()
  const index = workspaceState.runs?.index ?? EMPTY_RUN_INDEX
  const runs = index.runs

  React.useEffect(() => {
    if (workspaceState.phase === "ready") void ensureRuns()
  }, [workspaceState.phase])

  const [filters, setFilters] = React.useState<RunFilters>(INITIAL_RUN_FILTERS)
  const [activeRunId, setActiveRunId] = React.useState<string | null>(
    () => runs[0]?.id ?? null
  )
  const [detailTab, setDetailTab] = React.useState<RunDetailTab>("overview")
  const [caseFilters, setCaseFilters] =
    React.useState<CaseFilters>(INITIAL_CASE_FILTERS)
  const [listWidth, setListWidth] = React.useState<number | null>(readListWidth)

  const searchRef = React.useRef<HTMLInputElement>(null)
  const caseSearchRef = React.useRef<HTMLInputElement>(null)
  const listRef = React.useRef<HTMLDivElement>(null)
  const handledFocus = React.useRef<RunCenterPageProps["focus"]>(null)

  const notify = React.useCallback((message: string, kind?: "warn") => {
    if (kind === "warn") sonnerToast.warning(message)
    else sonnerToast.success(message)
  }, [])

  const copy = React.useCallback(
    (text: string, message: string) => {
      void copyText(text).then((ok) => {
        if (ok) notify(message)
        else notify("复制失败，请手动选择文本", "warn")
      })
    },
    [notify]
  )

  const counts = React.useMemo(() => runTabCounts(runs), [runs])
  const listed = React.useMemo(() => filterRuns(runs, filters), [runs, filters])
  // 选中项始终落在当前筛选结果里：筛掉后回落到列表首条，不显示一个列表里
  // 已经看不见的运行；记住的 activeRunId 在清掉筛选后会恢复。
  const selected = listed.find((run) => run.id === activeRunId) ?? listed[0] ?? null

  const applyFilters = React.useCallback((patch: Partial<RunFilters>) => {
    setFilters((prev) => ({ ...prev, ...patch }))
  }, [])

  const applyCaseFilters = React.useCallback((patch: Partial<CaseFilters>) => {
    setCaseFilters((prev) => ({ ...prev, ...patch }))
  }, [])

  const clearFilters = React.useCallback(() => {
    setFilters(INITIAL_RUN_FILTERS)
  }, [])

  const selectRun = React.useCallback((id: string) => {
    setActiveRunId(id)
    // 不同运行的套件集合通常不同：切运行时不把上一条的套件筛选带过去。
    setCaseFilters(INITIAL_CASE_FILTERS)
  }, [])

  // 重新扫描是全局操作：运行中心只重建 runs 域，避免顺带跑一遍 pytest 收集。
  const refreshAll = React.useCallback(async () => {
    const before = getWorkspaceState().versions.runs
    const result = await refreshWorkspace(["runs"])
    if (!result.ok) return
    const next = getWorkspaceState()
    if (before && before === next.versions.runs) {
      notify("已是最新 · 无变更")
      return
    }
    notify(`已重新加载 · ${next.runs?.index.runs.length ?? 0} 次运行`)
  }, [notify])

  // 导入只写账本，随后重扫 runs 域把新记录读回来。
  const handleImported = React.useCallback(
    (_runId: string, message: string) => {
      notify(message)
      void refreshAll()
    },
    [notify, refreshAll]
  )

  // 侧栏计数只消费页面数据，避免导航里再写死一份。
  React.useEffect(() => {
    onCountChange(runs.length)
  }, [onCountChange, runs.length])

  const recentRuns = React.useMemo<ShellRecentRun[]>(
    () =>
      runs.slice(0, 4).map((run) => ({
        id: run.id,
        title: run.label,
        meta: `${runSummaryLine(run)} · ${formatRunTime(run.startedAt)}`,
        tone: run.status === "failed" || run.counts.failed > 0 ? "bad" : "ok",
      })),
    [runs]
  )

  React.useEffect(() => {
    onRecentRunsChange(recentRuns)
  }, [onRecentRunsChange, recentRuns])

  const navStatus = React.useMemo(
    () => (
      <RunSourceChip
        index={index}
        compact
        refreshing={workspaceState.refreshing}
      />
    ),
    [index, workspaceState.refreshing]
  )

  React.useEffect(() => {
    onNavStatusChange(navStatus)
  }, [navStatus, onNavStatusChange])

  // 侧栏最近运行 / 导航跳转：定位到指定运行，或清除筛选回到最新一次。
  // 放进 rAF：这是由父级 prop 触发的导航同步，不在本次渲染里级联 setState。
  React.useEffect(() => {
    if (!focus) return
    if (handledFocus.current === focus) return
    handledFocus.current = focus
    const frame = window.requestAnimationFrame(() => {
      setFilters(INITIAL_RUN_FILTERS)
      setCaseFilters(INITIAL_CASE_FILTERS)
      setDetailTab("overview")
      if (focus.runId && runs.some((run) => run.id === focus.runId)) {
        setActiveRunId(focus.runId)
        return
      }
      setActiveRunId(runs[0]?.id ?? null)
    })
    return () => window.cancelAnimationFrame(frame)
  }, [focus, runs])

  React.useEffect(() => {
    try {
      if (listWidth === null) window.localStorage.removeItem(LIST_WIDTH_KEY)
      else window.localStorage.setItem(LIST_WIDTH_KEY, String(listWidth))
    } catch {
      // localStorage 不可用时只影响下次打开的宽度，不影响本次。
    }
  }, [listWidth])

  const focusSearch = React.useCallback(() => {
    if (detailTab === "cases") caseSearchRef.current?.focus()
    else searchRef.current?.focus()
  }, [detailTab])

  // 切回本页时把焦点移入搜索框：旧页的触发按钮已 display:none，焦点会落到 body。
  const hasBeenInactive = React.useRef(false)
  React.useEffect(() => {
    if (!active) {
      hasBeenInactive.current = true
      return
    }
    if (hasBeenInactive.current) focusSearch()
  }, [active, focusSearch])

  React.useEffect(() => {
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
        if (settingsOpen) return
        if (document.activeElement === caseSearchRef.current) {
          applyCaseFilters({ q: "" })
          return
        }
        if (document.activeElement === searchRef.current) {
          applyFilters({ q: "" })
        }
        return
      }

      if (!ctrlOrMeta && event.key === "/" && !editable && !settingsOpen) {
        event.preventDefault()
        focusSearch()
        return
      }

      if (!ctrlOrMeta || event.altKey) return

      // Ctrl+Shift+R 刷新整包快照；不用 Ctrl+R，避免与窗口/页面刷新混淆。
      if (event.shiftKey && event.key.toLowerCase() === "r") {
        event.preventDefault()
        if (!settingsOpen) void refreshAll()
        return
      }

      if (event.key === ",") {
        event.preventDefault()
        if (!settingsOpen) onOpenSettings()
        return
      }

      if (event.key.toLowerCase() === "k") {
        event.preventDefault()
        if (!settingsOpen) focusSearch()
      }
    }

    window.addEventListener("keydown", onKeyDown)
    return () => window.removeEventListener("keydown", onKeyDown)
  }, [
    active,
    applyCaseFilters,
    applyFilters,
    focusSearch,
    onOpenSettings,
    refreshAll,
    settingsOpen,
  ])

  return (
    <div className="run-root flex min-h-0 min-w-0 flex-1 gap-[3px] pr-1">
      <div className="flex min-w-0 flex-1 flex-col pt-0 pb-1 pl-[3px]">
        <section
          aria-label="运行中心"
          className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-[6px] border border-border bg-background shadow-xs"
        >
          <RunPageHead>
            <RunToolbar
              filters={filters}
              counts={counts}
              searchRef={searchRef}
              onTabChange={(tab) => applyFilters({ tab })}
              onSearchChange={(q) => applyFilters({ q })}
              onSortChange={(sort) => applyFilters({ sort })}
              onClearFacets={clearFilters}
              trailing={
                <div className="flex items-center gap-1.5">
                  <RunImport onImported={handleImported} />
                  <WorkspaceRefreshButton
                    refreshing={workspaceState.refreshing}
                    onRefresh={() => void refreshAll()}
                  />
                </div>
              }
            />
          </RunPageHead>

          {workspaceState.runs === null ? (
            <div className="flex flex-1 items-center justify-center text-[12px] text-muted-foreground/70">
              正在读取运行账本…
            </div>
          ) : runs.length === 0 ? (
            <RunEmpty index={index} onCopy={copy} />
          ) : (
            <div className="flex min-h-0 flex-1">
              <div
                ref={listRef}
                className="run-list-column relative flex min-h-0 flex-none flex-col border-r border-border bg-background"
                style={{
                  width: listWidth ?? LIST_WIDTH_DEFAULT,
                  minWidth: LIST_WIDTH_MIN,
                }}
              >
                <RunList
                  runs={listed}
                  totalRuns={runs.length}
                  activeId={selected?.id ?? null}
                  source={index.source}
                  filtered={listed.length !== runs.length}
                  onSelect={selectRun}
                  onClearFilters={clearFilters}
                />
                <PaneResizer
                  label="调整运行列表宽度"
                  targetRef={listRef}
                  min={LIST_WIDTH_MIN}
                  minNext={520}
                  value={listWidth ?? LIST_WIDTH_DEFAULT}
                  onResize={setListWidth}
                  onReset={() => setListWidth(null)}
                />
              </div>

              {selected ? (
                <RunDetail
                  run={selected}
                  index={index}
                  tab={detailTab}
                  onTabChange={setDetailTab}
                  caseFilters={caseFilters}
                  onCaseFiltersChange={applyCaseFilters}
                  caseSearchRef={caseSearchRef}
                  onCopy={copy}
                  onOpenSuites={() => setDetailTab("suites")}
                />
              ) : (
                <div className="flex min-w-0 flex-1 flex-col items-center justify-center gap-2 text-xs text-muted-foreground/70">
                  <span className="text-sm font-medium text-foreground/80">
                    当前筛选下没有运行
                  </span>
                  <span>清除状态或搜索条件后重试。</span>
                  <button
                    type="button"
                    onClick={clearFilters}
                    className="text-button text-xs text-foreground/70"
                  >
                    清除筛选
                  </button>
                </div>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
