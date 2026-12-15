/**
 * V5 run center.
 *
 * Reads canonical V5 Run records for every scope in the selected workspace.
 * The old engine-scoped ledger and sidecar are intentionally not used.
 */

import * as React from "react"
import { toast } from "sonner"
import {
  ClockIcon,
  FileTextIcon,
  LoaderCircleIcon,
  PlayIcon,
  RefreshCwIcon,
  SquareIcon,
  TerminalIcon,
  TriangleAlertIcon,
} from "lucide-react"

import type { ShellRecentRun } from "@/components/app-sidebar"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { cn } from "cn"

import {
  cancelRun,
  getRunAttachment,
  getRun,
  getWorkspace,
  hasStructureChannel,
  listWorkspaceRuns,
  listWorkspaces,
  readRunLog,
  selectWorkspace as selectWorkspaceRequest,
  startRun,
  type CaseState,
  type RunCounts,
  type RunCase,
  type RunRecord,
  type RunAttachmentContent,
  type RunState,
  type RunSummary,
  type Workspace,
  type WorkspaceList,
} from "@/features/structure/client"
import {
  CASE_STATE_LABELS,
  RUN_STATE_TONES,
  formatDuration,
  formatScannedAt,
  resultSourceLabel,
  runnerStateLabel,
} from "@/features/structure/lib/view"
import { compareRunCases, deltaText } from "./lib/compare"
import { groupRunCasesByFile } from "./lib/suites"

export type V5RunCenterPageProps = {
  active: boolean
  focus?: { runId?: string } | null
  onCountChange: (count: number) => void
  onRecentRunsChange: (runs: ShellRecentRun[]) => void
  onOpenStructure: () => void
}

type DetailTab = "cases" | "log" | "compare" | "attachments"

const COMPARE_COUNT_FIELDS: Array<{ key: keyof RunCounts; label: string }> = [
  { key: "total", label: "总数" },
  { key: "passed", label: "通过" },
  { key: "failed", label: "失败" },
  { key: "errors", label: "错误" },
  { key: "skipped", label: "跳过" },
  { key: "xfailed", label: "xfailed" },
  { key: "xpassed", label: "xpassed" },
]

const STATE_FILTERS: Array<{ value: RunState | "all"; label: string }> = [
  { value: "all", label: "全部状态" },
  { value: "running", label: "运行中" },
  { value: "passed", label: "通过" },
  { value: "failed", label: "失败" },
  { value: "error", label: "错误" },
  { value: "no-tests", label: "无测试" },
  { value: "canceled", label: "已取消" },
  { value: "timed-out", label: "超时" },
  { value: "interrupted", label: "中断" },
]

const CASE_FILTERS: Array<{ value: CaseState | "all"; label: string }> = [
  { value: "all", label: "全部用例" },
  { value: "failed", label: "失败" },
  { value: "error", label: "错误" },
  { value: "skipped", label: "跳过" },
  { value: "passed", label: "通过" },
  { value: "xfailed", label: "预期失败" },
  { value: "xpassed", label: "意外通过" },
]

function failureMessage(reason: unknown): string {
  if (reason instanceof Error) return reason.message
  if (typeof reason === "string") return reason
  return "运行中心操作失败"
}

function scopeOf(
  workspace: Workspace | null,
  scopeId: string
): { componentName: string; root: string; runner: string } | null {
  if (!workspace) return null
  for (const component of workspace.components) {
    const scope = component.testScopes.find((item) => item.id === scopeId)
    if (scope) {
      return {
        componentName: component.name,
        root: scope.root,
        runner: scope.runner,
      }
    }
  }
  return null
}

function StateBadge({
  state,
  className,
}: {
  state: RunState
  className?: string
}) {
  return (
    <Badge
      variant="outline"
      className={cn(
        "h-[22px] shrink-0 border px-2 text-[11px]",
        RUN_STATE_TONES[state],
        className
      )}
    >
      {runnerStateLabel(state)}
    </Badge>
  )
}

function CountPills({ counts }: { counts: RunCounts }) {
  const items: Array<[string, number, string]> = [
    ["总数", counts.total, "text-foreground"],
    ["通过", counts.passed, "text-emerald-600 dark:text-emerald-300"],
    ["失败", counts.failed, "text-red-600 dark:text-red-300"],
    ["跳过", counts.skipped, "text-muted-foreground"],
    ["错误", counts.errors, "text-red-600 dark:text-red-300"],
    ["xfail", counts.xfailed, "text-amber-600 dark:text-amber-300"],
    ["xpass", counts.xpassed, "text-amber-600 dark:text-amber-300"],
  ]
  return (
    <div className="flex flex-wrap gap-1.5">
      {items
        .filter(([, value]) => value > 0)
        .map(([label, value, className]) => (
          <span
            key={label}
            className={cn(
              "inline-flex items-center gap-1 rounded-md bg-muted px-2 py-0.5 text-[10.5px]",
              className
            )}
          >
            <span className="text-muted-foreground">{label}</span>
            <b className="tabular-nums">{value}</b>
          </span>
        ))}
    </div>
  )
}

function RunCaseRow({ caseResult }: { caseResult: RunCase }) {
  const phases: Array<[string, string | null | undefined]> = [
    ["setup", caseResult.setupOutcome],
    ["call", caseResult.callOutcome],
    ["teardown", caseResult.teardownOutcome],
  ]
  const activePhases = phases.filter(([, outcome]) => Boolean(outcome))
  return (
    <div className="border-b border-border/50 px-2.5 py-2 last:border-b-0">
      <div className="flex flex-wrap items-start gap-2">
        <Badge
          variant="outline"
          className={cn(
            "h-[20px] shrink-0 px-1.5 text-[10px]",
            caseResult.state === "passed"
              ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
              : caseResult.state === "failed" ||
                  caseResult.state === "error"
                ? "border-red-500/30 bg-red-500/10 text-red-700 dark:text-red-300"
                : "border-border text-muted-foreground"
          )}
        >
          {CASE_STATE_LABELS[caseResult.state]}
        </Badge>
        <span className="min-w-0 flex-1 break-all font-mono text-[10.5px] leading-relaxed text-foreground">
          {caseResult.nodeid}
        </span>
        <span className="shrink-0 text-[10px] tabular-nums text-muted-foreground">
          {formatDuration(caseResult.durationMs)}
        </span>
      </div>
      {activePhases.length > 0 ? (
        <div className="mt-1 flex flex-wrap gap-x-2 text-[10px] text-muted-foreground">
          {activePhases.map(([name, outcome]) => (
            <span key={name}>
              {name}: {outcome}
            </span>
          ))}
        </div>
      ) : null}
      {caseResult.message ? (
        <pre className="m-0 mt-1 max-h-32 overflow-auto whitespace-pre-wrap break-words rounded bg-muted/50 px-2 py-1.5 font-mono text-[10px] leading-relaxed text-muted-foreground">
          {caseResult.message}
        </pre>
      ) : null}
      {caseResult.stdout ? (
        <details className="mt-1">
          <summary className="cursor-pointer text-[10px] text-muted-foreground">
            stdout
          </summary>
          <pre className="m-0 mt-1 max-h-32 overflow-auto whitespace-pre-wrap break-words rounded bg-muted/50 px-2 py-1.5 font-mono text-[10px] leading-relaxed text-muted-foreground">
            {caseResult.stdout}
          </pre>
        </details>
      ) : null}
      {caseResult.stderr ? (
        <details className="mt-1">
          <summary className="cursor-pointer text-[10px] text-muted-foreground">
            stderr
          </summary>
          <pre className="m-0 mt-1 max-h-32 overflow-auto whitespace-pre-wrap break-words rounded bg-muted/50 px-2 py-1.5 font-mono text-[10px] leading-relaxed text-muted-foreground">
            {caseResult.stderr}
          </pre>
        </details>
      ) : null}
      {caseResult.sections.length > 0 ? (
        <details className="mt-1">
          <summary className="cursor-pointer text-[10px] text-muted-foreground">
            步骤/输出分段 ({caseResult.sections.length})
          </summary>
          <div className="mt-1 flex flex-col gap-1">
            {caseResult.sections.map((section, index) => (
              <div
                key={`${section.title}:${index}`}
                className="rounded bg-muted/40 px-2 py-1"
              >
                <div className="text-[10px] font-medium text-muted-foreground">
                  {section.title}
                </div>
                <pre className="m-0 mt-0.5 max-h-32 overflow-auto whitespace-pre-wrap break-words font-mono text-[10px] leading-relaxed text-muted-foreground">
                  {section.content}
                </pre>
              </div>
            ))}
          </div>
        </details>
      ) : null}
    </div>
  )
}

function runMatches(
  run: RunSummary,
  workspace: Workspace | null,
  state: RunState | "all",
  scopeId: string,
  query: string
): boolean {
  if (state !== "all" && run.state !== state) return false
  if (scopeId !== "all" && run.scopeId !== scopeId) return false
  const needle = query.trim().toLowerCase()
  if (!needle) return true
  const scope = scopeOf(workspace, run.scopeId)
  const haystack = [
    run.id,
    run.scopeId,
    run.componentId,
    run.runner,
    run.markers ?? "",
    run.keyword ?? "",
    ...run.targets,
    scope?.componentName ?? "",
    scope?.root ?? "",
  ]
    .join("\n")
    .toLowerCase()
  return haystack.includes(needle)
}

function recentRunsOf(
  workspace: Workspace | null,
  runs: RunSummary[]
): ShellRecentRun[] {
  if (!workspace) return []
  return runs.slice(0, 5).map((run) => {
    const scope = scopeOf(workspace, run.scopeId)
    const tone: ShellRecentRun["tone"] =
      run.state === "passed"
        ? "ok"
        : run.state === "running"
          ? "run"
          : run.state === "failed" ||
              run.state === "error" ||
              run.state === "timed-out"
            ? "bad"
            : "ok"
    return {
      id: run.id,
      title: `${scope?.componentName ?? run.scopeId} · ${runnerStateLabel(run.state)}`,
      meta: `${run.counts.total} 用例 · ${formatScannedAt(run.startedAt)}`,
      tone,
    }
  })
}

export function V5RunCenterPage({
  active,
  focus,
  onCountChange,
  onRecentRunsChange,
  onOpenStructure,
}: V5RunCenterPageProps) {
  const [workspaceList, setWorkspaceList] = React.useState<WorkspaceList>({
    current: null,
    workspaces: [],
  })
  const [workspace, setWorkspace] = React.useState<Workspace | null>(null)
  const [runs, setRuns] = React.useState<RunSummary[]>([])
  const [selectedId, setSelectedId] = React.useState<string | null>(null)
  const [detail, setDetail] = React.useState<RunRecord | null>(null)
  const [log, setLog] = React.useState<string | null>(null)
  const [tab, setTab] = React.useState<DetailTab>("cases")
  const [compareId, setCompareId] = React.useState<string | null>(null)
  const [compareDetail, setCompareDetail] = React.useState<RunRecord | null>(
    null
  )
  const [loadingCompare, setLoadingCompare] = React.useState(false)
  const [compareError, setCompareError] = React.useState<string | null>(null)
  const [compareOnlyChanged, setCompareOnlyChanged] = React.useState(true)
  const [attachmentName, setAttachmentName] = React.useState<string | null>(
    null
  )
  const [attachmentContent, setAttachmentContent] =
    React.useState<RunAttachmentContent | null>(null)
  const [loadingAttachment, setLoadingAttachment] = React.useState(false)
  const [attachmentError, setAttachmentError] = React.useState<string | null>(
    null
  )
  const [stateFilter, setStateFilter] = React.useState<RunState | "all">("all")
  const [scopeFilter, setScopeFilter] = React.useState<string>("all")
  const [query, setQuery] = React.useState("")
  const [caseQuery, setCaseQuery] = React.useState("")
  const [caseFilter, setCaseFilter] = React.useState<CaseState | "all">("all")
  const [groupByFile, setGroupByFile] = React.useState(false)
  const [loading, setLoading] = React.useState(true)
  const [refreshing, setRefreshing] = React.useState(false)
  const [loadingDetail, setLoadingDetail] = React.useState(false)
  const [handling, setHandling] = React.useState(false)
  const [error, setError] = React.useState<string | null>(null)
  const loadedOnce = React.useRef(false)

  const loadRunsFor = React.useCallback(async (workspaceId: string) => {
    const next = await listWorkspaceRuns(workspaceId, 400)
    setRuns(next)
    return next
  }, [])

  const loadCurrent = React.useCallback(
    async (preferredRunId?: string | null) => {
      if (!hasStructureChannel()) {
        setLoading(false)
        return
      }
      setLoading(true)
      setError(null)
      try {
        const nextList = await listWorkspaces()
        setWorkspaceList(nextList)
        if (!nextList.current) {
          setWorkspace(null)
          setRuns([])
          setSelectedId(null)
          setDetail(null)
          setLog(null)
          return
        }
        const nextWorkspace = await getWorkspace(nextList.current)
        if (!nextWorkspace) {
          setWorkspace(null)
          setRuns([])
          setSelectedId(null)
          return
        }
        setWorkspace(nextWorkspace)
        const nextRuns = await loadRunsFor(nextWorkspace.id)
        const wanted = preferredRunId ?? focus?.runId ?? null
        setSelectedId((current) => {
          if (wanted && nextRuns.some((run) => run.id === wanted)) {
            return wanted
          }
          if (current && nextRuns.some((run) => run.id === current)) {
            return current
          }
          return nextRuns[0]?.id ?? null
        })
      } catch (reason) {
        setError(failureMessage(reason))
      } finally {
        setLoading(false)
      }
    },
    [focus, loadRunsFor]
  )

  React.useEffect(() => {
    if (!active && loadedOnce.current) return
    loadedOnce.current = true
    void loadCurrent()
  }, [active, loadCurrent])

  const recent = React.useMemo(
    () => recentRunsOf(workspace, runs),
    [runs, workspace]
  )

  React.useEffect(() => {
    onCountChange(runs.length)
  }, [onCountChange, runs.length])

  React.useEffect(() => {
    onRecentRunsChange(recent)
  }, [onRecentRunsChange, recent])

  const selectWorkspace = React.useCallback(
    async (id: string) => {
      if (!id || id === workspace?.id || handling) return
      setLoading(true)
      setError(null)
      try {
        const nextList = await selectWorkspaceRequest(id)
        setWorkspaceList(nextList)
        const nextWorkspace = await getWorkspace(id)
        if (!nextWorkspace) return
        setWorkspace(nextWorkspace)
        setSelectedId(null)
        setDetail(null)
        setLog(null)
        setScopeFilter("all")
        const nextRuns = await loadRunsFor(id)
        setSelectedId(nextRuns[0]?.id ?? null)
      } catch (reason) {
        setError(failureMessage(reason))
      } finally {
        setLoading(false)
      }
    },
    [handling, loadRunsFor, workspace?.id]
  )

  const refreshRuns = React.useCallback(async () => {
    if (!workspace) return
    setRefreshing(true)
    setError(null)
    try {
      await loadRunsFor(workspace.id)
    } catch (reason) {
      setError(failureMessage(reason))
    } finally {
      setRefreshing(false)
    }
  }, [loadRunsFor, workspace])

  const selectedSummary = React.useMemo(
    () => runs.find((run) => run.id === selectedId) ?? null,
    [runs, selectedId]
  )

  const selectedScope = React.useMemo(
    () => (selectedSummary ? scopeOf(workspace, selectedSummary.scopeId) : null),
    [selectedSummary, workspace]
  )

  const workspaceId = workspace?.id ?? null
  const selectedRunId = selectedSummary?.id ?? null
  const selectedRunScopeId = selectedSummary?.scopeId ?? null

  React.useEffect(() => {
    if (!workspaceId || !selectedRunId || !selectedRunScopeId) {
      setDetail(null)
      setLog(null)
      return
    }
    let alive = true
    setLoadingDetail(true)
    setLog(null)
    void getRun(workspaceId, selectedRunScopeId, selectedRunId)
      .then((next) => {
        if (alive) setDetail(next)
      })
      .catch((reason: unknown) => {
        if (alive) setError(failureMessage(reason))
      })
      .finally(() => {
        if (alive) setLoadingDetail(false)
      })
    return () => {
      alive = false
    }
  }, [selectedRunId, selectedRunScopeId, workspaceId])

  React.useEffect(() => {
    if (!workspace || !detail || detail.state !== "running") return
    let cancelled = false
    const timer = window.setTimeout(() => {
      void getRun(workspace.id, detail.scopeId, detail.id)
        .then((next) => {
          if (cancelled || !next) return
          setDetail(next)
          if (next.state !== "running") {
            void refreshRuns()
            if (focus?.runId) {
              void loadCurrent(focus.runId)
            }
          }
        })
        .catch((reason: unknown) => {
          if (!cancelled) setError(failureMessage(reason))
        })
    }, 800)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [detail, focus?.runId, loadCurrent, refreshRuns, workspace])

  React.useEffect(() => {
    if (tab !== "log" || !workspace || !detail) return
    let alive = true
    const load = () => {
      void readRunLog(workspace.id, detail.scopeId, detail.id)
        .then((next) => {
          if (alive) setLog(next)
        })
        .catch((reason: unknown) => {
          if (alive) setError(failureMessage(reason))
        })
    }
    load()
    const timer =
      detail.state === "running" ? window.setInterval(load, 1500) : null
    return () => {
      alive = false
      if (timer !== null) window.clearInterval(timer)
    }
  }, [detail, tab, workspace])

  const chooseRun = React.useCallback((runId: string) => {
    setSelectedId(runId)
    setTab("cases")
    setCaseQuery("")
    setCaseFilter("all")
  }, [])

  React.useEffect(() => {
    setCompareId(null)
    setCompareDetail(null)
    setCompareError(null)
    setLoadingCompare(false)
    setAttachmentName(null)
    setAttachmentContent(null)
    setAttachmentError(null)
    setLoadingAttachment(false)
  }, [selectedRunId])

  const compareCandidateRuns = React.useMemo(
    () =>
      detail
        ? runs.filter(
            (run) => run.id !== detail.id && run.scopeId === detail.scopeId
          )
        : [],
    [detail, runs]
  )

  const compareDefaultId = React.useMemo(() => {
    if (!detail) return null
    const selectedIndex = runs.findIndex((run) => run.id === detail.id)
    if (selectedIndex >= 0) {
      const previous = runs
        .slice(selectedIndex + 1)
        .find((run) => run.scopeId === detail.scopeId)
      if (previous) return previous.id
    }
    return compareCandidateRuns[0]?.id ?? null
  }, [compareCandidateRuns, detail, runs])

  const openCompare = React.useCallback(() => {
    if (!detail || detail.state === "running") return
    setTab("compare")
    setCompareId((current) => current ?? compareDefaultId)
  }, [compareDefaultId, detail])

  const loadAttachment = React.useCallback(
    async (name: string) => {
      if (!workspace || !detail) return
      setAttachmentName(name)
      setAttachmentError(null)
      setLoadingAttachment(true)
      try {
        setAttachmentContent(
          await getRunAttachment(workspace.id, detail.scopeId, detail.id, name)
        )
      } catch (reason) {
        setAttachmentContent(null)
        setAttachmentError(failureMessage(reason))
      } finally {
        setLoadingAttachment(false)
      }
    },
    [detail, workspace]
  )

  const openAttachments = React.useCallback(() => {
    if (!detail || detail.state === "running") return
    setTab("attachments")
    const first = detail.attachments?.[0]
    if (first && first.name !== attachmentName) {
      void loadAttachment(first.name)
    }
  }, [attachmentName, detail, loadAttachment])

  React.useEffect(() => {
    if (tab !== "compare" || !workspace || !detail) return
    if (!compareId) return
    if (compareDetail?.id === compareId) return
    let alive = true
    setLoadingCompare(true)
    setCompareError(null)
    void getRun(workspace.id, detail.scopeId, compareId)
      .then((next) => {
        if (!alive) return
        if (!next) {
          setCompareDetail(null)
          setCompareError("基线运行不存在，可能已被保留策略清理。")
        } else {
          setCompareDetail(next)
        }
      })
      .catch((reason: unknown) => {
        if (alive) setCompareError(failureMessage(reason))
      })
      .finally(() => {
        if (alive) setLoadingCompare(false)
      })
    return () => {
      alive = false
    }
  }, [compareDetail?.id, compareId, detail, tab, workspace])

  const compareReady =
    compareDetail !== null && compareId !== null && compareDetail.id === compareId

  const compareRows = React.useMemo(
    () =>
      compareReady && compareDetail && detail
        ? compareRunCases(compareDetail, detail)
        : [],
    [compareDetail, compareReady, detail]
  )

  const visibleCompareRows = React.useMemo(
    () =>
      compareOnlyChanged
        ? compareRows.filter((row) => row.kind !== "same")
        : compareRows,
    [compareOnlyChanged, compareRows]
  )

  const rerun = React.useCallback(async () => {
    if (!workspace || !detail || handling || detail.state === "running") return
    if (!scopeOf(workspace, detail.scopeId)) {
      setError("该运行所属的作用域已不在工作区模型中，无法重跑。")
      return
    }
    setHandling(true)
    setError(null)
    try {
      const started = await startRun(workspace.id, detail.scopeId, {
        targets: detail.targets,
        markers: detail.markers,
        keyword: detail.keyword,
        timeoutSecs: detail.timeoutSecs,
        profile: detail.profile,
      })
      setSelectedId(started.id)
      setDetail(started)
      setTab("cases")
      setLog(null)
      await loadRunsFor(workspace.id)
      toast.success("已开始重跑")
    } catch (reason) {
      const message = failureMessage(reason)
      setError(message)
      toast.error(message)
    } finally {
      setHandling(false)
    }
  }, [detail, handling, loadRunsFor, workspace])

  const stop = React.useCallback(async () => {
    if (!detail || detail.state !== "running" || handling) return
    setHandling(true)
    setError(null)
    try {
      const accepted = await cancelRun(
        detail.workspaceId,
        detail.scopeId,
        detail.id
      )
      if (!accepted) {
        setError("已无法取消：运行已结束、不存在，或运行进程已失效。")
      }
    } catch (reason) {
      setError(failureMessage(reason))
    } finally {
      setHandling(false)
    }
  }, [detail, handling])

  const scopes = React.useMemo(
    () =>
      workspace
        ? workspace.components.flatMap((component) =>
            component.testScopes.map((scope) => ({
              id: scope.id,
              label: `${component.name} · ${scope.runner}${scope.root === "." ? "" : ` · ${scope.root}`}`,
            }))
          )
        : [],
    [workspace]
  )

  const listed = React.useMemo(
    () =>
      runs.filter((run) =>
        runMatches(run, workspace, stateFilter, scopeFilter, query)
      ),
    [query, runs, scopeFilter, stateFilter, workspace]
  )

  const cases = React.useMemo(() => {
    if (!detail) return []
    const needle = caseQuery.trim().toLowerCase()
    return detail.cases.filter((caseResult) => {
      if (caseFilter !== "all" && caseResult.state !== caseFilter) return false
      if (!needle) return true
      return [caseResult.nodeid, caseResult.message ?? "", caseResult.stdout]
        .join("\n")
        .toLowerCase()
        .includes(needle)
    })
  }, [caseFilter, caseQuery, detail])

  if (!hasStructureChannel()) {
    return (
      <div className="flex min-h-0 flex-1 flex-col items-center justify-center gap-3 px-6 text-center">
        <TerminalIcon className="size-10 text-muted-foreground" />
        <h1 className="m-0 text-base font-semibold">运行中心需要桌面宿主</h1>
        <p className="m-0 max-w-[440px] text-xs leading-relaxed text-muted-foreground">
          当前是浏览器预览，没有 Tauri 通道。请在 AutoTest 桌面窗口中打开此页面。
        </p>
      </div>
    )
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col bg-background">
      <header className="flex flex-none flex-wrap items-center gap-3 border-b border-border/80 px-5 py-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <TerminalIcon className="size-4 text-muted-foreground" />
            <h1 className="m-0 text-[15px] font-semibold tracking-tight">
              运行中心
            </h1>
            <Badge
              variant="outline"
              className="h-[22px] px-2 text-[11px] text-muted-foreground"
            >
              V5
            </Badge>
          </div>
          <p className="m-0 mt-0.5 truncate text-[11px] text-muted-foreground">
            {workspace
              ? `${workspace.name} · ${workspace.root}`
              : "按工作区、组件、测试作用域查看规范 Run 记录"}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {workspaceList.workspaces.length > 0 ? (
            <select
              value={workspace?.id ?? ""}
              onChange={(event) => void selectWorkspace(event.target.value)}
              disabled={loading || handling}
              className="h-8 max-w-[260px] rounded-lg border border-border bg-background px-2 text-xs text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring/40 disabled:opacity-60"
              title="切换工作区"
            >
              {workspaceList.workspaces.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
          ) : null}
          <Button
            size="sm"
            variant="outline"
            onClick={() => void refreshRuns()}
            disabled={!workspace || refreshing || loading}
            title="刷新运行索引"
          >
            <RefreshCwIcon className={refreshing ? "animate-spin" : undefined} />
            刷新
          </Button>
          <Button
            size="sm"
            variant="ghost"
            onClick={onOpenStructure}
            title="返回工作区结构页"
          >
            <FileTextIcon />
            结构
          </Button>
        </div>
      </header>

      {error ? (
        <div className="flex flex-none items-start gap-2 border-b border-destructive/20 bg-destructive/5 px-5 py-2 text-xs text-destructive">
          <TriangleAlertIcon className="mt-0.5 size-4 shrink-0" />
          <span className="min-w-0 flex-1 break-words">{error}</span>
          <button
            type="button"
            className="text-[11px] underline-offset-2 hover:underline"
            onClick={() => setError(null)}
          >
            关闭
          </button>
        </div>
      ) : null}

      {loading && !workspace ? (
        <div className="flex min-h-0 flex-1 items-center justify-center gap-2 text-xs text-muted-foreground">
          <LoaderCircleIcon className="size-4 animate-spin" />
          正在读取工作区…
        </div>
      ) : !workspace ? (
        <div className="flex min-h-0 flex-1 flex-col items-center justify-center px-6 text-center">
          <TerminalIcon className="size-10 text-muted-foreground" />
          <h2 className="m-0 mt-3 text-base font-semibold">还没有工作区</h2>
          <p className="m-0 mt-1 max-w-[420px] text-xs leading-relaxed text-muted-foreground">
            运行中心读取 V5 工作区作用域的规范 Run 记录。先在结构页添加并扫描一个工作区。
          </p>
          <Button size="sm" className="mt-4" onClick={onOpenStructure}>
            打开工作区结构
          </Button>
        </div>
      ) : (
        <div className="flex min-h-0 flex-1">
          <aside className="flex w-[360px] flex-none flex-col border-r border-border/80 bg-muted/20">
            <div className="flex flex-none flex-col gap-2 border-b border-border/70 p-3">
              <div className="flex items-center gap-2">
                <Input
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder="搜索 run id、目标、marker、作用域…"
                  className="h-8 min-w-0 flex-1 text-xs"
                />
                <span className="shrink-0 text-[10.5px] tabular-nums text-muted-foreground">
                  {listed.length}/{runs.length}
                </span>
              </div>
              <div className="flex flex-wrap gap-1.5">
                <select
                  value={stateFilter}
                  onChange={(event) =>
                    setStateFilter(event.target.value as RunState | "all")
                  }
                  className="h-7 min-w-0 flex-1 rounded-md border border-border bg-background px-1.5 text-[11px] text-foreground outline-none"
                  title="按状态筛选"
                >
                  {STATE_FILTERS.map((item) => (
                    <option key={item.value} value={item.value}>
                      {item.label}
                    </option>
                  ))}
                </select>
                <select
                  value={scopeFilter}
                  onChange={(event) => setScopeFilter(event.target.value)}
                  className="h-7 min-w-0 flex-1 rounded-md border border-border bg-background px-1.5 text-[11px] text-foreground outline-none"
                  title="按作用域筛选"
                >
                  <option value="all">全部作用域</option>
                  {scopes.map((scope) => (
                    <option key={scope.id} value={scope.id}>
                      {scope.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto px-2 py-2">
              {loading ? (
                <div className="flex items-center justify-center gap-1.5 py-8 text-[11px] text-muted-foreground">
                  <LoaderCircleIcon className="size-3.5 animate-spin" />
                  读取运行记录…
                </div>
              ) : listed.length === 0 ? (
                <div className="rounded-xl border border-dashed border-border p-4 text-[11px] leading-relaxed text-muted-foreground">
                  {runs.length === 0
                    ? "当前工作区还没有运行记录。请在结构页选择 pytest 作用域并点击运行。"
                    : "没有匹配筛选条件的运行。"}
                </div>
              ) : (
                listed.map((run) => {
                  const scope = scopeOf(workspace, run.scopeId)
                  const activeRun = run.id === selectedId
                  return (
                    <button
                      key={run.id}
                      type="button"
                      onClick={() => chooseRun(run.id)}
                      className={cn(
                        "mb-1 flex w-full items-start gap-2 rounded-lg border px-2.5 py-2 text-left transition-colors",
                        activeRun
                          ? "border-border bg-background shadow-sm"
                          : "border-transparent hover:border-border/70 hover:bg-background/70"
                      )}
                    >
                      <StateBadge state={run.state} />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[11px] font-medium text-foreground">
                          {scope
                            ? `${scope.componentName} · ${scope.runner}`
                            : run.scopeId}
                        </span>
                        <span className="mt-0.5 block truncate font-mono text-[10.5px] text-muted-foreground">
                          {run.targets.join(", ") || run.id}
                        </span>
                        <span className="mt-0.5 flex flex-wrap gap-x-2 text-[10.5px] tabular-nums text-muted-foreground">
                          <span>{formatScannedAt(run.startedAt)}</span>
                          <span>{formatDuration(run.durationMs)}</span>
                          <span>{run.counts.total} 用例</span>
                        </span>
                      </span>
                      {run.detailUnavailable.length > 0 ? (
                        <TriangleAlertIcon className="mt-1 size-3.5 shrink-0 text-amber-600" />
                      ) : null}
                    </button>
                  )
                })
              )}
            </div>
          </aside>

          <main className="min-w-0 flex-1 overflow-y-auto bg-muted/10 p-4">
            {loadingDetail && !detail ? (
              <div className="flex h-full items-center justify-center gap-2 text-xs text-muted-foreground">
                <LoaderCircleIcon className="size-4 animate-spin" />
                读取运行详情…
              </div>
            ) : !selectedSummary ? (
              <div className="flex h-full items-center justify-center text-xs text-muted-foreground">
                选择一条运行以查看结果
              </div>
            ) : detail ? (
              <div className="flex flex-col gap-3">
                <section className="rounded-2xl border border-border/80 bg-background p-4">
                  <div className="flex flex-wrap items-start gap-3">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="m-0 truncate font-mono text-[13px] font-semibold">
                          {detail.id}
                        </h2>
                        <StateBadge state={detail.state} />
                        {detail.profile ? (
                          <Badge
                            variant="outline"
                            className="h-[22px] px-2 text-[10.5px] text-muted-foreground"
                          >
                            配置 {detail.profile}
                          </Badge>
                        ) : null}
                        <Badge
                          variant="outline"
                          className="h-[22px] px-2 text-[10.5px] text-muted-foreground"
                        >
                          {resultSourceLabel(detail.resultSource)}
                        </Badge>
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted-foreground">
                        <span>
                          {selectedScope
                            ? `${selectedScope.componentName} · ${selectedScope.runner}`
                            : "作用域已移除"}
                        </span>
                        <span className="font-mono">
                          {selectedScope?.root ?? detail.scopeId}
                        </span>
                        <span>{formatScannedAt(detail.startedAt)}</span>
                        <span className="inline-flex items-center gap-1">
                          <ClockIcon className="size-3" />
                          {formatDuration(detail.durationMs)}
                        </span>
                        {detail.exitCode !== undefined &&
                        detail.exitCode !== null ? (
                          <span>exit {detail.exitCode}</span>
                        ) : null}
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {detail.state === "running" ? (
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => void stop()}
                          disabled={handling}
                        >
                          <SquareIcon />
                          停止
                        </Button>
                      ) : (
                        <Button
                          size="sm"
                          onClick={() => void rerun()}
                          disabled={handling || !selectedScope}
                          title="按本次作用域、目标和筛选重新运行"
                        >
                          <PlayIcon />
                          重跑
                        </Button>
                      )}
                    </div>
                  </div>
                  <div className="mt-3 flex flex-wrap items-center gap-2">
                    <CountPills counts={detail.counts} />
                    {detail.reason ? (
                      <span className="text-[11px] text-muted-foreground">
                        {detail.reason}
                      </span>
                    ) : null}
                  </div>
                  {detail.detailUnavailable.length > 0 ? (
                    <div className="mt-2 rounded-md border border-amber-500/30 bg-amber-500/5 px-2.5 py-2 text-[10.5px] leading-relaxed text-amber-800 dark:text-amber-200">
                      {detail.detailUnavailable.join("；")}
                    </div>
                  ) : null}
                </section>

                <section className="flex min-h-0 flex-1 flex-col rounded-2xl border border-border/80 bg-background">
                  <div className="flex flex-none items-center gap-1 border-b border-border/70 px-3">
                    <button
                      type="button"
                      onClick={() => setTab("cases")}
                      className={cn(
                        "border-b-2 px-2 py-2 text-[12px] transition-colors",
                        tab === "cases"
                          ? "border-foreground font-medium text-foreground"
                          : "border-transparent text-muted-foreground hover:text-foreground"
                      )}
                    >
                      用例结果
                      <span className="ml-1 text-[10.5px] tabular-nums text-muted-foreground">
                        {detail.cases.length}
                      </span>
                    </button>
                    <button
                      type="button"
                      onClick={() => setTab("log")}
                      className={cn(
                        "border-b-2 px-2 py-2 text-[12px] transition-colors",
                        tab === "log"
                          ? "border-foreground font-medium text-foreground"
                          : "border-transparent text-muted-foreground hover:text-foreground"
                      )}
                    >
                      日志
                    </button>
                    <button
                      type="button"
                      onClick={openCompare}
                      disabled={detail.state === "running"}
                      className={cn(
                        "border-b-2 px-2 py-2 text-[12px] transition-colors disabled:cursor-not-allowed disabled:opacity-50",
                        tab === "compare"
                          ? "border-foreground font-medium text-foreground"
                          : "border-transparent text-muted-foreground hover:text-foreground"
                      )}
                      title="与同一作用域的其他运行对比用例状态"
                    >
                      对比
                    </button>
                    <button
                      type="button"
                      onClick={openAttachments}
                      disabled={detail.state === "running"}
                      className={cn(
                        "border-b-2 px-2 py-2 text-[12px] transition-colors disabled:cursor-not-allowed disabled:opacity-50",
                        tab === "attachments"
                          ? "border-foreground font-medium text-foreground"
                          : "border-transparent text-muted-foreground hover:text-foreground"
                      )}
                      title="查看测试写入 AUTOTEST_ATTACHMENTS_DIR 的附件"
                    >
                      附件
                      <span className="ml-1 text-[10.5px] tabular-nums text-muted-foreground">
                        {detail.attachments?.length ?? 0}
                      </span>
                    </button>
                  </div>
                  {tab === "cases" ? (
                    <div className="flex min-h-0 flex-1 flex-col p-3">
                      <div className="flex flex-none flex-wrap items-center gap-2 pb-2">
                        <Input
                          value={caseQuery}
                          onChange={(event) => setCaseQuery(event.target.value)}
                          placeholder="搜索 nodeid、失败原因、stdout…"
                          className="h-8 min-w-[180px] flex-1 text-xs"
                        />
                        <select
                          value={caseFilter}
                          onChange={(event) =>
                            setCaseFilter(
                              event.target.value as CaseState | "all"
                            )
                          }
                          className="h-8 rounded-md border border-border bg-background px-2 text-[11px] text-foreground outline-none"
                        >
                          {CASE_FILTERS.map((item) => (
                            <option key={item.value} value={item.value}>
                              {item.label}
                            </option>
                          ))}
                        </select>
                        <span className="text-[10.5px] tabular-nums text-muted-foreground">
                          {cases.length}/{detail.cases.length}
                        </span>
                        <label className="inline-flex items-center gap-1 text-[10.5px] text-muted-foreground">
                          <input
                            type="checkbox"
                            checked={groupByFile}
                            onChange={(event) =>
                              setGroupByFile(event.target.checked)
                            }
                            className="size-3 accent-foreground"
                          />
                          按文件分组
                        </label>
                      </div>
                      <div className="min-h-0 flex-1 overflow-y-auto rounded-lg border border-border/60">
                        {cases.length === 0 ? (
                          <div className="p-4 text-[11px] text-muted-foreground">
                            {detail.state === "running"
                              ? "pytest 尚未报告用例结果…"
                              : "没有可展示的用例结果。"}
                          </div>
                        ) : groupByFile ? (
                          groupRunCasesByFile(cases.slice(0, 500)).map(
                            (group) => (
                              <div key={group.file} className="mb-2 last:mb-0">
                                <div className="sticky top-0 z-10 flex items-center gap-2 border-b border-border/60 bg-muted/70 px-2.5 py-1.5 backdrop-blur">
                                  <span className="min-w-0 flex-1 truncate font-mono text-[10.5px] font-medium">
                                    {group.file}
                                  </span>
                                  <span className="shrink-0 text-[10px] text-muted-foreground">
                                    {group.cases.length} 用例
                                  </span>
                                </div>
                                {group.cases.map((item) => (
                                  <RunCaseRow key={item.nodeid} caseResult={item} />
                                ))}
                              </div>
                            )
                          )
                        ) : (
                          cases
                            .slice(0, 500)
                            .map((caseResult) => (
                              <RunCaseRow
                                key={caseResult.nodeid}
                                caseResult={caseResult}
                              />
                            ))
                        )}
                        {cases.length > 500 ? (
                          <div className="p-2 text-[10.5px] text-muted-foreground">
                            仅显示前 500 个用例，剩余 {cases.length - 500} 个请缩小筛选范围。
                          </div>
                        ) : null}
                      </div>
                    </div>
                  ) : tab === "log" ? (
                    <div className="min-h-0 flex-1 p-3">
                      <pre className="m-0 h-full max-h-[55vh] overflow-auto whitespace-pre-wrap break-words rounded-lg bg-muted/30 p-3 font-mono text-[10.5px] leading-relaxed text-muted-foreground">
                        {log ?? (detail.state === "running" ? "等待日志输出…" : "没有日志输出。")}
                      </pre>
                    </div>
                  ) : tab === "compare" ? (
                    <div className="flex min-h-0 flex-1 flex-col gap-3 p-3">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-[11px] text-muted-foreground">
                          对比基线
                        </span>
                        <select
                          value={compareId ?? ""}
                          onChange={(event) =>
                            setCompareId(event.target.value || null)
                          }
                          className="h-8 max-w-[360px] rounded-md border border-border bg-background px-2 text-[11px] text-foreground outline-none"
                        >
                          <option value="">选择运行</option>
                          {compareCandidateRuns.map((run) => (
                            <option key={run.id} value={run.id}>
                              {run.id} · {formatScannedAt(run.startedAt)}
                            </option>
                          ))}
                        </select>
                        {loadingCompare ? (
                          <LoaderCircleIcon className="size-3.5 animate-spin text-muted-foreground" />
                        ) : null}
                        <label className="inline-flex items-center gap-1 text-[10.5px] text-muted-foreground">
                          <input
                            type="checkbox"
                            checked={compareOnlyChanged}
                            onChange={(event) =>
                              setCompareOnlyChanged(event.target.checked)
                            }
                            className="size-3 accent-foreground"
                          />
                          只看变化
                        </label>
                      </div>
                      {compareError ? (
                        <div className="rounded-md border border-destructive/30 bg-destructive/5 px-2.5 py-2 text-[10.5px] text-destructive">
                          {compareError}
                        </div>
                      ) : null}
                      {compareCandidateRuns.length === 0 && !compareId ? (
                        <div className="rounded-lg border border-dashed border-border p-4 text-[11px] text-muted-foreground">
                          该作用域没有其他可对比的运行。
                        </div>
                      ) : !compareId ? (
                        <div className="p-2 text-[11px] text-muted-foreground">
                          选择一条基线运行查看差异。
                        </div>
                      ) : !compareReady ? (
                        <div className="flex items-center gap-2 p-2 text-[11px] text-muted-foreground">
                          {loadingCompare ? (
                            <>
                              <LoaderCircleIcon className="size-3.5 animate-spin" />
                              读取基线运行…
                            </>
                          ) : (
                            "等待读取基线运行。"
                          )}
                        </div>
                      ) : compareDetail ? (
                        <>
                          <div className="grid gap-2 sm:grid-cols-2">
                            <div className="rounded-lg border border-border/60 bg-muted/20 p-2">
                              <div className="text-[10px] text-muted-foreground">
                                基线
                              </div>
                              <div className="mt-0.5 break-all font-mono text-[11px]">
                                {compareDetail.id}
                              </div>
                              <div className="mt-0.5 flex flex-wrap gap-x-2 text-[10.5px] text-muted-foreground">
                                <span>
                                  {runnerStateLabel(compareDetail.state)}
                                </span>
                                <span>
                                  {formatScannedAt(compareDetail.startedAt)}
                                </span>
                                <span>
                                  {formatDuration(compareDetail.durationMs)}
                                </span>
                              </div>
                            </div>
                            <div className="rounded-lg border border-border/60 bg-muted/20 p-2">
                              <div className="text-[10px] text-muted-foreground">
                                当前
                              </div>
                              <div className="mt-0.5 break-all font-mono text-[11px]">
                                {detail.id}
                              </div>
                              <div className="mt-0.5 flex flex-wrap gap-x-2 text-[10.5px] text-muted-foreground">
                                <span>{runnerStateLabel(detail.state)}</span>
                                <span>{formatScannedAt(detail.startedAt)}</span>
                                <span>{formatDuration(detail.durationMs)}</span>
                              </div>
                            </div>
                          </div>
                          <div className="flex flex-wrap items-center gap-1.5">
                            {COMPARE_COUNT_FIELDS.map((field) => {
                              const delta =
                                detail.counts[field.key] -
                                compareDetail.counts[field.key]
                              return (
                                <span
                                  key={field.key}
                                  className="inline-flex items-center gap-1 rounded-md border border-border/60 bg-muted/20 px-1.5 py-0.5 text-[10.5px]"
                                >
                                  <span className="text-muted-foreground">
                                    {field.label}
                                  </span>
                                  <span
                                    className={cn(
                                      "font-medium tabular-nums",
                                      delta > 0
                                        ? "text-emerald-600 dark:text-emerald-300"
                                        : delta < 0
                                          ? "text-red-600 dark:text-red-300"
                                          : "text-muted-foreground"
                                    )}
                                  >
                                    {deltaText(delta)}
                                  </span>
                                </span>
                              )
                            })}
                          </div>
                          <div className="min-h-0 flex-1 overflow-auto rounded-lg border border-border/60">
                            {visibleCompareRows.length === 0 ? (
                              <div className="p-4 text-[11px] text-muted-foreground">
                                用例状态没有变化。
                              </div>
                            ) : (
                              <table className="w-full min-w-[560px] border-collapse text-left text-[10.5px]">
                                <thead className="bg-muted/50 text-muted-foreground">
                                  <tr>
                                    <th className="border-b border-border/60 px-2 py-1.5 font-medium">
                                      用例
                                    </th>
                                    <th className="border-b border-border/60 px-2 py-1.5 font-medium">
                                      基线
                                    </th>
                                    <th className="border-b border-border/60 px-2 py-1.5 font-medium">
                                      当前
                                    </th>
                                    <th className="border-b border-border/60 px-2 py-1.5 font-medium">
                                      变化
                                    </th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {visibleCompareRows
                                    .slice(0, 500)
                                    .map((row) => (
                                      <tr
                                        key={row.nodeid}
                                        className="border-t border-border/50"
                                      >
                                        <td className="max-w-[360px] break-all px-2 py-1.5 font-mono">
                                          {row.nodeid}
                                        </td>
                                        <td className="px-2 py-1.5">
                                          {row.base
                                            ? CASE_STATE_LABELS[row.base]
                                            : "—"}
                                        </td>
                                        <td className="px-2 py-1.5">
                                          {row.current
                                            ? CASE_STATE_LABELS[row.current]
                                            : "—"}
                                        </td>
                                        <td className="px-2 py-1.5">
                                          {row.kind === "appeared"
                                            ? "新增"
                                            : row.kind === "disappeared"
                                              ? "移除"
                                              : row.kind === "changed"
                                                ? "变化"
                                                : "未变"}
                                        </td>
                                      </tr>
                                    ))}
                                </tbody>
                              </table>
                            )}
                            {visibleCompareRows.length > 500 ? (
                              <div className="p-2 text-[10.5px] text-muted-foreground">
                                仅显示前 500 个差异，剩余{" "}
                                {visibleCompareRows.length - 500} 个请缩小范围。
                              </div>
                            ) : null}
                          </div>
                        </>
                      ) : null}
                    </div>
                  ) : (
                    <div className="flex min-h-0 flex-1 flex-col gap-3 p-3">
                      {(detail.attachments?.length ?? 0) === 0 ? (
                        <div className="rounded-lg border border-dashed border-border p-4 text-[11px] leading-relaxed text-muted-foreground">
                          本次运行没有附件。测试代码可以把文件写入{" "}
                          <code>AUTOTEST_ATTACHMENTS_DIR</code> 指向的目录。
                        </div>
                      ) : (
                        <div className="grid min-h-0 flex-1 gap-3 md:grid-cols-[300px_minmax(0,1fr)]">
                          <div className="min-h-0 overflow-auto rounded-lg border border-border/60">
                            {(detail.attachments ?? []).map((attachment) => (
                              <button
                                key={attachment.name}
                                type="button"
                                onClick={() =>
                                  void loadAttachment(attachment.name)
                                }
                                className={cn(
                                  "flex w-full flex-col items-start gap-0.5 border-b border-border/50 px-2.5 py-2 text-left last:border-b-0",
                                  attachmentName === attachment.name
                                    ? "bg-background"
                                    : "hover:bg-background/70"
                                )}
                              >
                                <span className="w-full truncate font-mono text-[10.5px]">
                                  {attachment.name}
                                </span>
                                <span className="text-[10px] text-muted-foreground">
                                  {attachment.mime} · {attachment.size} B
                                </span>
                              </button>
                            ))}
                          </div>
                          <div className="min-h-0 overflow-auto rounded-lg border border-border/60 bg-muted/20 p-3">
                            {loadingAttachment ? (
                              <div className="flex items-center gap-2 text-[11px] text-muted-foreground">
                                <LoaderCircleIcon className="size-3.5 animate-spin" />
                                读取附件…
                              </div>
                            ) : attachmentError ? (
                              <div className="rounded-md border border-destructive/30 bg-destructive/5 px-2.5 py-2 text-[10.5px] text-destructive">
                                {attachmentError}
                              </div>
                            ) : !attachmentContent ? (
                              <div className="text-[11px] text-muted-foreground">
                                选择左侧附件查看内容。
                              </div>
                            ) : (
                              <>
                                <div className="mb-2 flex flex-wrap items-center gap-x-2 text-[10.5px] text-muted-foreground">
                                  <span className="break-all font-mono text-foreground">
                                    {attachmentContent.name}
                                  </span>
                                  <span>{attachmentContent.mime}</span>
                                  <span>{attachmentContent.size} B</span>
                                </div>
                                {attachmentContent.truncated ? (
                                  <div className="mb-2 rounded-md border border-amber-500/30 bg-amber-500/5 px-2 py-1 text-[10px] text-amber-800 dark:text-amber-200">
                                    仅预览前 2MB；完整文件仍在运行目录。
                                  </div>
                                ) : null}
                                {attachmentContent.encoding === "utf8" ? (
                                  <pre className="m-0 whitespace-pre-wrap break-words font-mono text-[10.5px] leading-relaxed text-foreground">
                                    {attachmentContent.data ?? ""}
                                  </pre>
                                ) : attachmentContent.encoding === "base64" &&
                                  attachmentContent.mime.startsWith("image/") ? (
                                  <img
                                    src={`data:${attachmentContent.mime};base64,${attachmentContent.data ?? ""}`}
                                    alt={attachmentContent.name}
                                    className="max-w-full rounded-lg border border-border/60"
                                  />
                                ) : (
                                  <div className="text-[11px] text-muted-foreground">
                                    该类型不支持内联预览。
                                  </div>
                                )}
                              </>
                            )}
                          </div>
                        </div>
                      )}
                    </div>
                  )}
                </section>

                <details className="rounded-2xl border border-border/80 bg-background px-4 py-3">
                  <summary className="cursor-pointer text-[11px] font-medium text-muted-foreground">
                    命令、运行时、目标和路径
                  </summary>
                  <div className="mt-2 flex flex-col gap-1 text-[10.5px] leading-relaxed">
                    <div className="break-all font-mono text-muted-foreground">
                      {detail.command.join(" ")}
                    </div>
                    <div className="break-all text-muted-foreground">
                      cwd：{detail.cwd}
                    </div>
                    <div className="break-all text-muted-foreground">
                      目标：{detail.targets.join(", ") || "（项目 testpaths）"}
                      {detail.markers ? ` · marker: ${detail.markers}` : ""}
                      {detail.keyword ? ` · keyword: ${detail.keyword}` : ""}
                    </div>
                    {detail.runtime ? (
                      <div className="break-all text-muted-foreground">
                        运行时：{detail.runtime.source} · {detail.runtime.path} · Python{" "}
                        {detail.runtime.pythonVersion ?? "?"} · pytest{" "}
                        {detail.runtime.pytestVersion ?? "?"}
                      </div>
                    ) : null}
                    <div className="break-all text-muted-foreground">
                      日志：{detail.logPath}
                    </div>
                  </div>
                </details>
              </div>
            ) : (
              <div className="flex h-full items-center justify-center text-xs text-muted-foreground">
                选择一条运行以查看结果
              </div>
            )}
          </main>
        </div>
      )}
    </div>
  )
}
