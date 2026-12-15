/**
 * V5 case browser.
 *
 * Cases are read from the scope's semantic analysis (pytest collection + AST
 * facts), not from the legacy engine projections. Starting a case run passes
 * the case key/nodeid as a typed target to the V5 run service.
 */

import * as React from "react"
import { toast } from "sonner"
import {
  FilePenLineIcon,
  FilePlus2Icon,
  FileTextIcon,
  ListTreeIcon,
  LoaderCircleIcon,
  PlayIcon,
  RefreshCwIcon,
  TriangleAlertIcon,
} from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { cn } from "cn"

import {
  analyzeScopeSemantic,
  getRun,
  getScopeAnalysis,
  getScopeSemantic,
  getWorkspace,
  hasStructureChannel,
  listRuns,
  listWorkspaces,
  selectWorkspace as selectWorkspaceRequest,
  startRun,
  type CaseState,
  type CaseCreateOutcome,
  type RunRecord,
  type RunSummary,
  type SemanticAnalysis,
  type SemanticSummary,
  type Workspace,
  type WorkspaceList,
} from "@/features/structure/client"
import {
  CASE_STATE_LABELS,
  RUN_STATE_TONES,
  formatDuration,
  formatScannedAt,
  runnerStateLabel,
} from "@/features/structure/lib/view"
import { SourceEditor } from "@/features/v5-editor/source-editor"
import { CreateCaseDialog } from "./components/create-case-dialog"
import {
  ASSET_LABELS,
  assetOf,
  caseStateOf,
  parseCase,
  SUITE_LABELS,
  suiteOf,
  type CaseAsset,
  type CaseSuite,
  type UiCase,
} from "./lib/cases"

export type V5CasesPageProps = {
  active: boolean
  focus?: { caseId?: string; scopeId?: string } | null
  onCountChange: (count: number) => void
  onOpenRun: (runId?: string) => void
  onOpenCatalog: () => void
  onOpenStructure: () => void
}

type ResultFilter = CaseState | "all" | "unrun"

const RESULT_FILTERS: Array<{ value: ResultFilter; label: string }> = [
  { value: "all", label: "全部结果" },
  { value: "unrun", label: "未运行" },
  { value: "passed", label: "通过" },
  { value: "failed", label: "失败" },
  { value: "error", label: "错误" },
  { value: "skipped", label: "跳过" },
  { value: "xfailed", label: "预期失败" },
  { value: "xpassed", label: "意外通过" },
]

const SUITE_FILTERS: Array<{ value: CaseSuite | "all"; label: string }> = [
  { value: "all", label: "全部套件" },
  { value: "api", label: "API" },
  { value: "e2e", label: "E2E" },
  { value: "unit", label: "单元" },
  { value: "other", label: "其他" },
]

const ASSET_FILTERS: Array<{ value: CaseAsset | "all"; label: string }> = [
  { value: "all", label: "全部资产" },
  { value: "business", label: "业务标签" },
  { value: "sample", label: "示例" },
  { value: "framework", label: "框架自测" },
]

function failureMessage(reason: unknown): string {
  if (reason instanceof Error) return reason.message
  if (typeof reason === "string") return reason
  return "用例操作失败"
}

function caseTone(state: CaseState | null): string {
  if (state === "passed") {
    return "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
  }
  if (state === "failed" || state === "error") {
    return "border-red-500/30 bg-red-500/10 text-red-700 dark:text-red-300"
  }
  if (state === "xfailed" || state === "xpassed") {
    return "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300"
  }
  return "border-border text-muted-foreground"
}

export function V5CasesPage({
  active,
  focus,
  onCountChange,
  onOpenRun,
  onOpenCatalog,
  onOpenStructure,
}: V5CasesPageProps) {
  const [workspaceList, setWorkspaceList] = React.useState<WorkspaceList>({
    current: null,
    workspaces: [],
  })
  const [workspace, setWorkspace] = React.useState<Workspace | null>(null)
  const [scopeId, setScopeId] = React.useState<string>("")
  const [summary, setSummary] = React.useState<SemanticSummary | null>(null)
  const [analysis, setAnalysis] = React.useState<SemanticAnalysis | null>(null)
  const [latestRun, setLatestRun] = React.useState<RunRecord | null>(null)
  const [loading, setLoading] = React.useState(true)
  const [loadingAnalysis, setLoadingAnalysis] = React.useState(false)
  const [analyzing, setAnalyzing] = React.useState(false)
  const [runningCase, setRunningCase] = React.useState(false)
  const [error, setError] = React.useState<string | null>(null)
  const [query, setQuery] = React.useState("")
  const [fileFilter, setFileFilter] = React.useState("all")
  const [markerFilter, setMarkerFilter] = React.useState("all")
  const [resultFilter, setResultFilter] = React.useState<ResultFilter>("all")
  const [suiteFilter, setSuiteFilter] = React.useState<CaseSuite | "all">("all")
  const [assetFilter, setAssetFilter] = React.useState<CaseAsset | "all">(
    "all"
  )
  const [selectedKey, setSelectedKey] = React.useState<string | null>(null)
  const [checkedKeys, setCheckedKeys] = React.useState<Set<string>>(
    () => new Set()
  )
  const [sourceOpen, setSourceOpen] = React.useState(false)
  const [createOpen, setCreateOpen] = React.useState(false)
  const loadedOnce = React.useRef(false)

  const loadWorkspace = React.useCallback(async (preferredScopeId?: string) => {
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
        setScopeId("")
        return
      }
      const next = await getWorkspace(nextList.current)
      if (!next) return
      setWorkspace(next)
      const scopes = next.components.flatMap((component) =>
        component.testScopes
          .filter((scope) => scope.runner === "pytest")
          .map((scope) => scope.id)
      )
      setScopeId((current) => {
        if (preferredScopeId && scopes.includes(preferredScopeId)) {
          return preferredScopeId
        }
        if (current && scopes.includes(current)) return current
        return scopes[0] ?? ""
      })
    } catch (reason) {
      setError(failureMessage(reason))
    } finally {
      setLoading(false)
    }
  }, [])

  React.useEffect(() => {
    if (!active && loadedOnce.current) return
    loadedOnce.current = true
    void loadWorkspace()
  }, [active, loadWorkspace])

  const chooseWorkspace = React.useCallback(
    async (id: string) => {
      if (!id || id === workspace?.id || runningCase) return
      setLoading(true)
      setError(null)
      try {
        const nextList = await selectWorkspaceRequest(id)
        setWorkspaceList(nextList)
        const next = await getWorkspace(id)
        if (!next) return
        setWorkspace(next)
        setScopeId("")
        setSummary(null)
        setAnalysis(null)
        setLatestRun(null)
        setSelectedKey(null)
        setCheckedKeys(new Set())
        setFileFilter("all")
        setMarkerFilter("all")
        setResultFilter("all")
        setSuiteFilter("all")
        setAssetFilter("all")
        setQuery("")
      } catch (reason) {
        setError(failureMessage(reason))
      } finally {
        setLoading(false)
      }
    },
    [runningCase, workspace?.id]
  )

  const scopes = React.useMemo(
    () =>
      workspace
        ? workspace.components.flatMap((component) =>
            component.testScopes
              .filter((scope) => scope.runner === "pytest")
              .map((scope) => ({
                id: scope.id,
                label: `${component.name} · ${scope.runner}${scope.root === "." ? "" : ` · ${scope.root}`}`,
              }))
          )
        : [],
    [workspace]
  )

  const activeScope = React.useMemo(
    () =>
      workspace?.components
        .flatMap((component) => component.testScopes)
        .find((scope) => scope.id === scopeId) ?? null,
    [scopeId, workspace]
  )

  React.useEffect(() => {
    if (scopes.length === 0) return
    if (!scopeId || !scopes.some((scope) => scope.id === scopeId)) {
      setScopeId(scopes[0]?.id ?? "")
    }
  }, [scopeId, scopes])

  React.useEffect(() => {
    setSummary(null)
    setAnalysis(null)
    setLatestRun(null)
    setSelectedKey(null)
    setCheckedKeys(new Set())
    if (!workspace || !scopeId) return
    let alive = true
    setLoadingAnalysis(true)
    setError(null)
    void getScopeSemantic(workspace.id, scopeId)
      .then(async (nextSummary) => {
        if (!alive) return
        setSummary(nextSummary)
        if (!nextSummary) {
          setAnalysis(null)
          return
        }
        const nextAnalysis = await getScopeAnalysis(workspace.id, scopeId)
        if (alive) setAnalysis(nextAnalysis)
      })
      .catch((reason: unknown) => {
        if (alive) setError(failureMessage(reason))
      })
      .finally(() => {
        if (alive) setLoadingAnalysis(false)
      })
    return () => {
      alive = false
    }
  }, [scopeId, workspace])

  React.useEffect(() => {
    if (!workspace || !scopeId) return
    let alive = true
    setLatestRun(null)
    void listRuns(workspace.id, scopeId, 1)
      .then(async (runs: RunSummary[]) => {
        if (!alive || runs.length === 0) return
        const run = await getRun(workspace.id, scopeId, runs[0].id)
        if (alive) setLatestRun(run)
      })
      .catch(() => {})
    return () => {
      alive = false
    }
  }, [scopeId, workspace])

  React.useEffect(() => {
    if (!workspace || !latestRun || latestRun.state !== "running") return
    let alive = true
    const timer = window.setTimeout(() => {
      void getRun(workspace.id, latestRun.scopeId, latestRun.id)
        .then((next) => {
          if (alive && next) setLatestRun(next)
        })
        .catch(() => {})
    }, 1400)
    return () => {
      alive = false
      window.clearTimeout(timer)
    }
  }, [latestRun, workspace])

  const allCases = React.useMemo<UiCase[]>(() => {
    if (!analysis) return []
    const cases: UiCase[] = []
    for (const file of analysis.caseFiles) {
      const fallbackFile = file.uri.replace(/^file:/, "")
      for (const raw of file.cases) {
        const parsed = parseCase(raw, fallbackFile)
        if (parsed) cases.push(parsed)
      }
    }
    return cases
  }, [analysis])

  const files = React.useMemo(
    () => Array.from(new Set(allCases.map((item) => item.file))).sort(),
    [allCases]
  )

  const markers = React.useMemo(() => {
    const values = new Set<string>()
    for (const item of allCases) {
      for (const tag of item.tags) values.add(tag)
    }
    return Array.from(values).sort()
  }, [allCases])

  React.useEffect(() => {
    if (!focus?.caseId || allCases.length === 0) return
    if (allCases.some((item) => item.key === focus.caseId)) {
      setSelectedKey(focus.caseId)
      setFileFilter("all")
      setMarkerFilter("all")
      setResultFilter("all")
      setSuiteFilter("all")
      setAssetFilter("all")
      setQuery("")
    }
  }, [allCases, focus?.caseId])

  React.useEffect(() => {
    if (!focus?.scopeId || scopes.length === 0) return
    if (scopes.some((scope) => scope.id === focus.scopeId)) {
      setScopeId(focus.scopeId)
    }
  }, [focus?.scopeId, scopes])

  const filtered = React.useMemo(() => {
    const needle = query.trim().toLowerCase()
    return allCases.filter((item) => {
      if (fileFilter !== "all" && item.file !== fileFilter) return false
      if (markerFilter !== "all" && !item.tags.includes(markerFilter)) return false
      if (suiteFilter !== "all" && suiteOf(item) !== suiteFilter) return false
      if (assetFilter !== "all" && assetOf(item) !== assetFilter) return false
      const state = caseStateOf(latestRun, item.key)
      if (resultFilter === "unrun") {
        if (state) return false
      } else if (resultFilter !== "all" && state !== resultFilter) {
        return false
      }
      if (!needle) return true
      return [item.key, item.title, item.file, ...item.tags]
        .join("\n")
        .toLowerCase()
        .includes(needle)
    })
  }, [
    allCases,
    assetFilter,
    fileFilter,
    latestRun,
    markerFilter,
    query,
    resultFilter,
    suiteFilter,
  ])

  const checkedCount = allCases.filter((item) => checkedKeys.has(item.key)).length
  const allFilteredChecked =
    filtered.length > 0 && filtered.every((item) => checkedKeys.has(item.key))

  React.useEffect(() => {
    const valid = new Set(allCases.map((item) => item.key))
    setCheckedKeys((current) => {
      if (Array.from(current).every((key) => valid.has(key))) return current
      return new Set(Array.from(current).filter((key) => valid.has(key)))
    })
  }, [allCases])

  const toggleChecked = React.useCallback((key: string) => {
    setCheckedKeys((current) => {
      const next = new Set(current)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }, [])

  const toggleAllFiltered = React.useCallback(() => {
    setCheckedKeys((current) => {
      const next = new Set(current)
      for (const item of filtered) {
        if (allFilteredChecked) next.delete(item.key)
        else next.add(item.key)
      }
      return next
    })
  }, [allFilteredChecked, filtered])

  const clearChecked = React.useCallback(() => {
    setCheckedKeys(new Set())
  }, [])

  const selectedCase =
    filtered.find((item) => item.key === selectedKey) ?? filtered[0] ?? null

  const runState = selectedCase ? caseStateOf(latestRun, selectedCase.key) : null
  const scopeRunning = latestRun?.state === "running"

  React.useEffect(() => {
    onCountChange(allCases.length)
  }, [allCases.length, onCountChange])

  const analyze = React.useCallback(async () => {
    if (!workspace || !scopeId || analyzing) return
    setAnalyzing(true)
    setError(null)
    try {
      const next = await analyzeScopeSemantic(workspace.id, scopeId)
      setSummary(next)
      const nextAnalysis = await getScopeAnalysis(workspace.id, scopeId)
      setAnalysis(nextAnalysis)
      toast.success(
        `已分析 ${next.caseCount} 个用例、${next.dataGroupCount} 个数据组`
      )
    } catch (reason) {
      const message = failureMessage(reason)
      setError(message)
      toast.error(message)
    } finally {
      setAnalyzing(false)
    }
  }, [analyzing, scopeId, workspace])

  const refreshSemanticStatus = React.useCallback(() => {
    if (!workspace || !scopeId) return
    void getScopeSemantic(workspace.id, scopeId)
      .then((next) => setSummary(next))
      .catch(() => {})
  }, [scopeId, workspace])

  const handleCaseCreated = React.useCallback(
    async (outcome: CaseCreateOutcome) => {
      if (!workspace || !scopeId) return
      try {
        const next = await analyzeScopeSemantic(workspace.id, scopeId)
        setSummary(next)
        const nextAnalysis = await getScopeAnalysis(workspace.id, scopeId)
        setAnalysis(nextAnalysis)
        let selected: string | null = null
        for (const file of nextAnalysis?.caseFiles ?? []) {
          const fallbackFile = file.uri.replace(/^file:/, "")
          for (const raw of file.cases) {
            const parsed = parseCase(raw, fallbackFile)
            if (
              parsed &&
              parsed.file === outcome.path &&
              (parsed.key.endsWith(`::${outcome.testName}`) ||
                parsed.key.includes(`::${outcome.testName}[`))
            ) {
              selected = parsed.key
              break
            }
          }
          if (selected) break
        }
        setSelectedKey(selected)
        setFileFilter("all")
        setMarkerFilter("all")
        setResultFilter("all")
        setSuiteFilter("all")
        setAssetFilter("all")
        setQuery("")
        setSourceOpen(false)
        toast.success(
          outcome.dataPath
            ? `已创建 ${outcome.path} 与 ${outcome.dataPath}`
            : `已创建 ${outcome.path}`
        )
      } catch (reason) {
        toast.error(`已创建文件，但索引刷新失败：${failureMessage(reason)}`)
      }
    },
    [scopeId, workspace]
  )

  const runSelected = React.useCallback(async () => {
    if (!workspace || !scopeId || !selectedCase || runningCase || scopeRunning) return
    setRunningCase(true)
    setError(null)
    try {
      const started = await startRun(workspace.id, scopeId, {
        targets: [selectedCase.runTarget || selectedCase.key],
      })
      toast.success("已开始运行所选用例")
      onOpenRun(started.id)
    } catch (reason) {
      const message = failureMessage(reason)
      setError(message)
      toast.error(message)
    } finally {
      setRunningCase(false)
    }
  }, [onOpenRun, runningCase, scopeId, scopeRunning, selectedCase, workspace])

  const runChecked = React.useCallback(async () => {
    if (
      !workspace ||
      !scopeId ||
      checkedCount === 0 ||
      runningCase ||
      scopeRunning
    ) {
      return
    }
    const selected = allCases.filter((item) => checkedKeys.has(item.key))
    if (selected.length === 0) return
    if (selected.length > 200) {
      toast.error("一次最多运行 200 个用例；请缩小勾选范围。")
      return
    }
    const targets = Array.from(
      new Set(selected.map((item) => item.runTarget || item.key))
    )
    setRunningCase(true)
    setError(null)
    try {
      const started = await startRun(workspace.id, scopeId, { targets })
      toast.success(`已开始运行 ${selected.length} 个用例`)
      setCheckedKeys(new Set())
      onOpenRun(started.id)
    } catch (reason) {
      const message = failureMessage(reason)
      setError(message)
      toast.error(message)
    } finally {
      setRunningCase(false)
    }
  }, [
    allCases,
    checkedCount,
    checkedKeys,
    onOpenRun,
    runningCase,
    scopeId,
    scopeRunning,
    workspace,
  ])

  if (!hasStructureChannel()) {
    return (
      <div className="flex min-h-0 flex-1 flex-col items-center justify-center gap-3 px-6 text-center">
        <ListTreeIcon className="size-10 text-muted-foreground" />
        <h1 className="m-0 text-base font-semibold">用例页需要桌面宿主</h1>
        <p className="m-0 max-w-[440px] text-xs leading-relaxed text-muted-foreground">
          当前是浏览器预览，没有 Tauri 通道。请在 AutoTest 桌面窗口中打开此页面。
        </p>
      </div>
    )
  }

  const selectedDiagnostics =
    summary?.diagnostics.filter((item) => item.severity === "error") ?? []

  return (
    <div className="flex min-h-0 flex-1 flex-col bg-background">
      <header className="flex flex-none flex-wrap items-center gap-3 border-b border-border/80 px-5 py-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <ListTreeIcon className="size-4 text-muted-foreground" />
            <h1 className="m-0 text-[15px] font-semibold tracking-tight">用例</h1>
            <Badge
              variant="outline"
              className="h-[22px] px-2 text-[11px] text-muted-foreground"
            >
              V5
            </Badge>
            {summary?.stale ? (
              <Badge
                variant="outline"
                className="h-[22px] border-amber-500/30 bg-amber-500/10 px-2 text-[10.5px] text-amber-700 dark:text-amber-300"
              >
                索引已过期
              </Badge>
            ) : null}
          </div>
          <p className="m-0 mt-0.5 truncate text-[11px] text-muted-foreground">
            {workspace
              ? `${workspace.name} · ${workspace.root}`
              : "从 V5 语义索引浏览 pytest 用例并按 nodeid 运行"}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {workspaceList.workspaces.length > 0 ? (
            <select
              value={workspace?.id ?? ""}
              onChange={(event) => void chooseWorkspace(event.target.value)}
              disabled={loading || runningCase}
              className="h-8 max-w-[200px] rounded-lg border border-border bg-background px-2 text-xs text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring/40 disabled:opacity-60"
              title="切换工作区"
            >
              {workspaceList.workspaces.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
          ) : null}
          {scopes.length > 0 ? (
            <select
              value={scopeId}
              onChange={(event) => setScopeId(event.target.value)}
              disabled={loading || runningCase}
              className="h-8 max-w-[260px] rounded-lg border border-border bg-background px-2 text-xs text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring/40 disabled:opacity-60"
              title="切换测试作用域"
            >
              {scopes.map((scope) => (
                <option key={scope.id} value={scope.id}>
                  {scope.label}
                </option>
              ))}
            </select>
          ) : null}
          <Button
            size="sm"
            variant="outline"
            onClick={() => void analyze()}
            disabled={!workspace || !scopeId || analyzing || loadingAnalysis}
            title="执行 pytest 收集并刷新用例/数据索引；会加载 conftest/测试模块，但不会运行测试"
          >
            {analyzing ? (
              <LoaderCircleIcon className="animate-spin" />
            ) : (
              <RefreshCwIcon />
            )}
            {analyzing ? "分析中…" : summary ? "重新分析" : "分析用例"}
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={() => setCreateOpen(true)}
            disabled={!workspace || !scopeId || !activeScope?.supported}
            title="使用 V5 内置模板创建新用例文件"
          >
            <FilePlus2Icon />
            新建用例
          </Button>
          <Button
            size="sm"
            variant="ghost"
            onClick={onOpenCatalog}
            title="打开数据页"
          >
            <FileTextIcon />
            数据
          </Button>
          <Button
            size="sm"
            variant="ghost"
            onClick={onOpenStructure}
            title="返回工作区结构页"
          >
            <ListTreeIcon />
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
          <ListTreeIcon className="size-10 text-muted-foreground" />
          <h2 className="m-0 mt-3 text-base font-semibold">还没有工作区</h2>
          <p className="m-0 mt-1 max-w-[420px] text-xs leading-relaxed text-muted-foreground">
            用例页读取 V5 测试作用域的语义索引。先在结构页添加并扫描一个工作区。
          </p>
          <Button size="sm" className="mt-4" onClick={onOpenStructure}>
            打开工作区结构
          </Button>
        </div>
      ) : scopes.length === 0 ? (
        <div className="flex min-h-0 flex-1 flex-col items-center justify-center px-6 text-center">
          <ListTreeIcon className="size-10 text-muted-foreground" />
          <h2 className="m-0 mt-3 text-base font-semibold">没有 pytest 作用域</h2>
          <p className="m-0 mt-1 max-w-[420px] text-xs leading-relaxed text-muted-foreground">
            当前工作区没有识别到 pytest 测试作用域。可以在结构页检查组件、测试配置或
            autotest.toml。
          </p>
          <Button size="sm" className="mt-4" onClick={onOpenStructure}>
            查看工作区结构
          </Button>
        </div>
      ) : (
        <div className="flex min-h-0 flex-1">
          <aside className="flex w-[390px] flex-none flex-col border-r border-border/80 bg-muted/20">
            <div className="flex flex-none flex-col gap-2 border-b border-border/70 p-3">
              <Input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="搜索用例 key、标题、文件、marker…"
                className="h-8 text-xs"
              />
              <div className="flex flex-wrap gap-1.5">
                <select
                  value={fileFilter}
                  onChange={(event) => setFileFilter(event.target.value)}
                  className="h-7 min-w-0 flex-1 rounded-md border border-border bg-background px-1.5 text-[11px] text-foreground outline-none"
                  title="按测试文件筛选"
                >
                  <option value="all">全部文件</option>
                  {files.map((file) => (
                    <option key={file} value={file}>
                      {file}
                    </option>
                  ))}
                </select>
                <select
                  value={markerFilter}
                  onChange={(event) => setMarkerFilter(event.target.value)}
                  className="h-7 min-w-0 flex-1 rounded-md border border-border bg-background px-1.5 text-[11px] text-foreground outline-none"
                  title="按 marker 筛选"
                >
                  <option value="all">全部 marker</option>
                  {markers.map((marker) => (
                    <option key={marker} value={marker}>
                      {marker}
                    </option>
                  ))}
                </select>
                <select
                  value={resultFilter}
                  onChange={(event) =>
                    setResultFilter(event.target.value as ResultFilter)
                  }
                  className="h-7 min-w-0 flex-1 rounded-md border border-border bg-background px-1.5 text-[11px] text-foreground outline-none"
                  title="按最近一次运行结果筛选"
                >
                  {RESULT_FILTERS.map((item) => (
                    <option key={item.value} value={item.value}>
                      {item.label}
                    </option>
                  ))}
                </select>
                <select
                  value={suiteFilter}
                  onChange={(event) =>
                    setSuiteFilter(event.target.value as CaseSuite | "all")
                  }
                  className="h-7 min-w-0 flex-1 rounded-md border border-border bg-background px-1.5 text-[11px] text-foreground outline-none"
                  title="按套件分类筛选"
                >
                  {SUITE_FILTERS.map((item) => (
                    <option key={item.value} value={item.value}>
                      {item.label}
                    </option>
                  ))}
                </select>
                <select
                  value={assetFilter}
                  onChange={(event) =>
                    setAssetFilter(event.target.value as CaseAsset | "all")
                  }
                  className="h-7 min-w-0 flex-1 rounded-md border border-border bg-background px-1.5 text-[11px] text-foreground outline-none"
                  title="按资产分类筛选"
                >
                  {ASSET_FILTERS.map((item) => (
                    <option key={item.value} value={item.value}>
                      {item.label}
                    </option>
                  ))}
                </select>
              </div>
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[10.5px] text-muted-foreground">
                <span>
                  {filtered.length}/{allCases.length} 个用例
                </span>
                {summary ? (
                  <>
                    <span>·</span>
                    <span>{summary.caseFileCount} 个文件</span>
                    {latestRun ? (
                      <>
                        <span>·</span>
                        <span>
                          最近运行 {runnerStateLabel(latestRun.state)} ·{" "}
                          {formatScannedAt(latestRun.startedAt)}
                        </span>
                      </>
                    ) : null}
                  </>
                ) : null}
              </div>
              <div className="flex flex-wrap items-center gap-2 text-[10.5px]">
                <label className="inline-flex items-center gap-1 text-muted-foreground">
                  <input
                    type="checkbox"
                    checked={allFilteredChecked}
                    onChange={toggleAllFiltered}
                    disabled={filtered.length === 0}
                    className="size-3 accent-foreground"
                  />
                  全选当前
                </label>
                {checkedCount > 0 ? (
                  <>
                    <span className="text-muted-foreground">
                      已选 {checkedCount}
                    </span>
                    <Button
                      size="xs"
                      onClick={() => void runChecked()}
                      disabled={runningCase || scopeRunning || loadingAnalysis}
                      title="运行所有勾选的用例"
                    >
                      {runningCase ? (
                        <LoaderCircleIcon className="animate-spin" />
                      ) : (
                        <PlayIcon />
                      )}
                      运行所选
                    </Button>
                    <button
                      type="button"
                      onClick={clearChecked}
                      className="text-muted-foreground underline-offset-2 hover:underline"
                    >
                      清空
                    </button>
                  </>
                ) : null}
              </div>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto px-2 py-2">
              {loadingAnalysis ? (
                <div className="flex items-center justify-center gap-1.5 py-8 text-[11px] text-muted-foreground">
                  <LoaderCircleIcon className="size-3.5 animate-spin" />
                  读取用例索引…
                </div>
              ) : !summary ? (
                <div className="rounded-xl border border-dashed border-border p-4 text-[11px] leading-relaxed text-muted-foreground">
                  该作用域尚未分析用例。点击上方“分析用例”会执行 pytest 收集并生成索引；
                  不会运行测试。
                </div>
              ) : (
                <>
                  {selectedDiagnostics.length > 0 ? (
                    <div className="mb-2 rounded-lg border border-destructive/30 bg-destructive/5 px-2.5 py-2 text-[10.5px] leading-relaxed text-destructive">
                      分析有 {selectedDiagnostics.length} 条错误诊断（
                      {selectedDiagnostics[0]?.code}：{selectedDiagnostics[0]?.message}）。
                    </div>
                  ) : null}
                  {filtered.length === 0 ? (
                    <div className="rounded-xl border border-dashed border-border p-4 text-[11px] leading-relaxed text-muted-foreground">
                      {allCases.length === 0
                        ? "没有收集到用例。检查分析诊断或 pytest 配置。"
                        : "没有匹配筛选条件的用例。"}
                    </div>
                  ) : (
                    filtered.map((item) => {
                      const state = caseStateOf(latestRun, item.key)
                      const activeCase = item.key === selectedCase?.key
                      const suite = suiteOf(item)
                      const asset = assetOf(item)
                      return (
                        <div
                          key={item.key}
                          role="button"
                          tabIndex={0}
                          onClick={() => setSelectedKey(item.key)}
                          onKeyDown={(event) => {
                            if (event.key === "Enter" || event.key === " ") {
                              event.preventDefault()
                              setSelectedKey(item.key)
                            }
                          }}
                          className={cn(
                            "mb-1 flex w-full cursor-pointer items-start gap-2 rounded-lg border px-2.5 py-2 text-left transition-colors",
                            activeCase
                              ? "border-border bg-background shadow-sm"
                              : "border-transparent hover:border-border/70 hover:bg-background/70"
                          )}
                        >
                          <input
                            type="checkbox"
                            checked={checkedKeys.has(item.key)}
                            onClick={(event) => event.stopPropagation()}
                            onChange={() => toggleChecked(item.key)}
                            aria-label={`选择用例 ${item.title}`}
                            className="mt-0.5 size-3 shrink-0 accent-foreground"
                          />
                          <span className="min-w-0 flex-1">
                            <span className="flex items-center gap-1.5">
                              <b className="truncate text-[11.5px] font-medium text-foreground">
                                {item.title}
                              </b>
                              {state ? (
                                <Badge
                                  variant="outline"
                                  className={cn(
                                    "h-[18px] shrink-0 px-1 text-[9.5px]",
                                    caseTone(state)
                                  )}
                                >
                                  {CASE_STATE_LABELS[state]}
                                </Badge>
                              ) : null}
                            </span>
                            <span className="mt-0.5 block break-all font-mono text-[10px] text-muted-foreground">
                              {item.file}
                              {item.line > 0 ? `:${item.line}` : ""}
                            </span>
                            <span className="mt-1 flex flex-wrap items-center gap-1 text-[9.5px] text-muted-foreground">
                              <span className="rounded border border-border/60 px-1 py-0.5">
                                {SUITE_LABELS[suite]}
                              </span>
                              <span className="rounded border border-border/60 px-1 py-0.5">
                                {ASSET_LABELS[asset]}
                              </span>
                            </span>
                            {item.tags.length > 0 ? (
                              <span className="mt-1 flex flex-wrap gap-1">
                                {item.tags.slice(0, 5).map((tag) => (
                                  <span
                                    key={tag}
                                    className="rounded bg-muted px-1 py-0.5 text-[9.5px] text-muted-foreground"
                                  >
                                    {tag}
                                  </span>
                                ))}
                              </span>
                            ) : null}
                          </span>
                        </div>
                      )
                    })
                  )}
                </>
              )}
            </div>
          </aside>

          <main className="min-w-0 flex-1 overflow-y-auto bg-muted/10 p-4">
            {!summary ? (
              <div className="flex h-full flex-col items-center justify-center px-6 text-center">
                <ListTreeIcon className="size-9 text-muted-foreground" />
                <h2 className="m-0 mt-3 text-base font-semibold">分析作用域用例</h2>
                <p className="m-0 mt-1 max-w-[440px] text-xs leading-relaxed text-muted-foreground">
                  V5 用例索引来自 pytest 收集和 AST 元数据。分析会加载 conftest 和测试模块，
                  但不会执行测试用例；索引失败也不会阻止直接运行测试。
                </p>
                <Button
                  size="sm"
                  className="mt-4"
                  onClick={() => void analyze()}
                  disabled={analyzing || loadingAnalysis}
                >
                  {analyzing ? (
                    <LoaderCircleIcon className="animate-spin" />
                  ) : (
                    <RefreshCwIcon />
                  )}
                  {analyzing ? "分析中…" : "分析用例"}
                </Button>
              </div>
            ) : !selectedCase ? (
              <div className="flex h-full items-center justify-center text-xs text-muted-foreground">
                {filtered.length === 0
                  ? "当前筛选没有用例"
                  : "选择一条用例查看详情"}
              </div>
            ) : (
              <div className="flex flex-col gap-3">
                <section className="rounded-2xl border border-border/80 bg-background p-4">
                  <div className="flex flex-wrap items-start gap-3">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="m-0 min-w-0 break-words text-[15px] font-semibold">
                          {selectedCase.title}
                        </h2>
                        {runState ? (
                          <Badge
                            variant="outline"
                            className={cn(
                              "h-[20px] border px-1.5 text-[10px]",
                              caseTone(runState)
                            )}
                          >
                            {CASE_STATE_LABELS[runState]}
                          </Badge>
                        ) : null}
                        {scopeRunning ? (
                          <Badge
                            variant="outline"
                            className="h-[20px] border-blue-500/30 bg-blue-500/10 px-1.5 text-[10px] text-blue-700 dark:text-blue-300"
                          >
                            作用域运行中
                          </Badge>
                        ) : null}
                      </div>
                      <div className="mt-1 break-all font-mono text-[10.5px] text-muted-foreground">
                        {selectedCase.key}
                      </div>
                      <div className="mt-1 break-all text-[11px] text-muted-foreground">
                        {selectedCase.file}
                        {selectedCase.line > 0
                          ? `:${selectedCase.line}${selectedCase.endLine > selectedCase.line ? `-${selectedCase.endLine}` : ""}`
                          : ""}
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => setSourceOpen((open) => !open)}
                        title="读取并编辑该用例所在文件"
                      >
                        <FilePenLineIcon />
                        {sourceOpen ? "收起源码" : "编辑源码"}
                      </Button>
                      <Button
                        size="sm"
                        onClick={() => void runSelected()}
                        disabled={
                          runningCase || scopeRunning || !workspace || !scopeId
                        }
                        title="以该 nodeid 作为目标启动 V5 运行"
                      >
                        {runningCase ? (
                          <LoaderCircleIcon className="animate-spin" />
                        ) : (
                          <PlayIcon />
                        )}
                        {runningCase ? "启动中…" : "运行所选用例"}
                      </Button>
                    </div>
                  </div>
                </section>

                <section className="rounded-2xl border border-border/80 bg-background p-4">
                  <h3 className="m-0 text-[13px] font-semibold">元数据</h3>
                  <div className="mt-2 grid gap-x-5 gap-y-2 text-[11px] sm:grid-cols-2">
                    <MetaRow label="套件">
                      {SUITE_LABELS[suiteOf(selectedCase)]}
                    </MetaRow>
                    <MetaRow label="资产">
                      {ASSET_LABELS[assetOf(selectedCase)]}
                    </MetaRow>
                    <MetaRow label="markers">
                      {selectedCase.tags.length > 0 ? (
                        <span className="flex flex-wrap gap-1">
                          {selectedCase.tags.map((tag) => (
                            <span
                              key={tag}
                              className="rounded bg-muted px-1.5 py-0.5 text-[10px]"
                            >
                              {tag}
                            </span>
                          ))}
                        </span>
                      ) : (
                        "—"
                      )}
                    </MetaRow>
                    <MetaRow label="参数实例">
                      {selectedCase.params.join(", ") || "—"}
                    </MetaRow>
                    <MetaRow label="签名">
                      <span className="break-all font-mono">
                        {selectedCase.signature || "—"}
                      </span>
                    </MetaRow>
                    <MetaRow label="跳过">
                      {selectedCase.skip ?? "否"}
                    </MetaRow>
                    <MetaRow label="feature / story">
                      {[selectedCase.feature, selectedCase.story]
                        .filter(Boolean)
                        .join(" / ") || "—"}
                    </MetaRow>
                    <MetaRow label="severity">
                      {selectedCase.severity ?? "—"}
                    </MetaRow>
                    <MetaRow label="fixtures">
                      {selectedCase.fixtures.join(", ") || "—"}
                    </MetaRow>
                    <MetaRow label="decorators">
                      {selectedCase.decorators.join(", ") || "—"}
                    </MetaRow>
                    {selectedCase.doc ? (
                      <div className="sm:col-span-2">
                        <div className="text-muted-foreground">doc</div>
                        <p className="m-0 mt-0.5 whitespace-pre-wrap text-[11px] leading-relaxed text-foreground">
                          {selectedCase.doc}
                        </p>
                      </div>
                    ) : null}
                  </div>
                </section>

                <section className="rounded-2xl border border-border/80 bg-background p-4">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="m-0 text-[13px] font-semibold">函数定义</h3>
                    <span className="text-[10.5px] text-muted-foreground">
                      {selectedCase.file}
                    </span>
                  </div>
                  {selectedCase.defLine.length > 0 ? (
                    <pre className="m-0 mt-2 overflow-x-auto rounded-lg bg-muted/40 p-3 font-mono text-[10.5px] leading-relaxed text-foreground">
                      {selectedCase.defLine.join("\n")}
                    </pre>
                  ) : (
                    <div className="mt-2 text-[11px] text-muted-foreground">
                      当前索引没有源片段；可在后续源码编辑器/文件接口迁移后查看完整文件。
                    </div>
                  )}
                </section>

                {sourceOpen && workspace ? (
                  <SourceEditor
                    workspaceId={workspace.id}
                    scopeId={scopeId}
                    path={selectedCase.file}
                    line={selectedCase.line}
                    onSaved={refreshSemanticStatus}
                  />
                ) : null}

                {latestRun ? (
                  <section className="rounded-2xl border border-border/80 bg-background p-4">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="m-0 text-[13px] font-semibold">最近运行</h3>
                      <Badge
                        variant="outline"
                        className={cn(
                          "h-[20px] px-1.5 text-[10px]",
                          RUN_STATE_TONES[latestRun.state]
                        )}
                      >
                        {runnerStateLabel(latestRun.state)}
                      </Badge>
                      <span className="text-[10.5px] text-muted-foreground">
                        {latestRun.id} · {formatScannedAt(latestRun.startedAt)} ·{" "}
                        {formatDuration(latestRun.durationMs)}
                      </span>
                    </div>
                    {latestRun.cases.find((item) => item.nodeid === selectedCase.key)
                      ?.message ? (
                      <pre className="m-0 mt-2 max-h-48 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-muted/40 p-3 font-mono text-[10.5px] leading-relaxed text-muted-foreground">
                        {
                          latestRun.cases.find(
                            (item) => item.nodeid === selectedCase.key
                          )?.message
                        }
                      </pre>
                    ) : null}
                    <Button
                      size="xs"
                      variant="ghost"
                      className="mt-2"
                      onClick={() => onOpenRun(latestRun.id)}
                    >
                      打开运行中心
                    </Button>
                  </section>
                ) : null}
              </div>
            )}
          </main>
        </div>
      )}
      {activeScope && workspace ? (
        <CreateCaseDialog
          open={createOpen}
          onOpenChange={setCreateOpen}
          workspaceId={workspace.id}
          scope={activeScope}
          onCreated={handleCaseCreated}
        />
      ) : null}
    </div>
  )
}

function MetaRow({
  label,
  children,
}: {
  label: string
  children: React.ReactNode
}) {
  return (
    <div className="flex min-w-0 items-start gap-2">
      <span className="w-28 shrink-0 text-muted-foreground">{label}</span>
      <span className="min-w-0 flex-1 break-words text-foreground">
        {children}
      </span>
    </div>
  )
}
