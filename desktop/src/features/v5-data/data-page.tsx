/**
 * V5 data browser.
 *
 * Reads the scope's semantic analysis: YAML groups, columns, rows and test
 * bindings. Editing/validation will be layered on the same scope index later.
 */

import * as React from "react"
import { toast } from "sonner"
import {
  DatabaseIcon,
  DatabaseZapIcon,
  FilePenLineIcon,
  ListTreeIcon,
  LoaderCircleIcon,
  RefreshCwIcon,
  SquareArrowOutUpRightIcon,
  TriangleAlertIcon,
} from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { cn } from "cn"

import {
  analyzeScopeSemantic,
  getScopeAnalysis,
  getScopeSemantic,
  getWorkspace,
  hasStructureChannel,
  listWorkspaces,
  selectWorkspace as selectWorkspaceRequest,
  type SemanticAnalysis,
  type SemanticSummary,
  type DataCreateOutcome,
  type Workspace,
  type WorkspaceList,
} from "@/features/structure/client"
import {
  bindingNodeId,
  dataCellText,
  dataGroupMatches,
  dataGroupFile,
  dataIssueLabel,
  dataRowsForQuery,
  type UiDataGroup,
} from "./lib/data"
import { SourceEditor } from "@/features/v5-editor/source-editor"
import { CreateDataDialog } from "./components/create-data-dialog"

export type V5DataPageProps = {
  active: boolean
  onCountChange: (count: number) => void
  onOpenCase: (caseId: string, scopeId: string) => void
  onOpenCases: () => void
  onOpenStructure: () => void
}

function failureMessage(reason: unknown): string {
  if (reason instanceof Error) return reason.message
  if (typeof reason === "string") return reason
  return "数据操作失败"
}

const EMPTY_ROWS: unknown[][] = []

export function V5DataPage({
  active,
  onCountChange,
  onOpenCase,
  onOpenCases,
  onOpenStructure,
}: V5DataPageProps) {
  const [workspaceList, setWorkspaceList] = React.useState<WorkspaceList>({
    current: null,
    workspaces: [],
  })
  const [workspace, setWorkspace] = React.useState<Workspace | null>(null)
  const [scopeId, setScopeId] = React.useState("")
  const [summary, setSummary] = React.useState<SemanticSummary | null>(null)
  const [analysis, setAnalysis] = React.useState<SemanticAnalysis | null>(null)
  const [loading, setLoading] = React.useState(true)
  const [loadingAnalysis, setLoadingAnalysis] = React.useState(false)
  const [analyzing, setAnalyzing] = React.useState(false)
  const [error, setError] = React.useState<string | null>(null)
  const [groupQuery, setGroupQuery] = React.useState("")
  const [rowQuery, setRowQuery] = React.useState("")
  const [selectedGroupId, setSelectedGroupId] = React.useState<string | null>(
    null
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
      if (!id || id === workspace?.id || analyzing) return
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
        setSelectedGroupId(null)
        setGroupQuery("")
        setRowQuery("")
      } catch (reason) {
        setError(failureMessage(reason))
      } finally {
        setLoading(false)
      }
    },
    [analyzing, workspace?.id]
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
    setSelectedGroupId(null)
    setRowQuery("")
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

  const allGroups = React.useMemo<UiDataGroup[]>(() => {
    if (!analysis) return []
    const groups: UiDataGroup[] = []
    for (const file of analysis.dataFiles) {
      const filePath = file.uri.replace(/^file:/, "")
      for (const group of file.groups) {
        groups.push({
          ...group,
          file: filePath || dataGroupFile(group),
        })
      }
    }
    return groups
  }, [analysis])

  const filteredGroups = React.useMemo(
    () => allGroups.filter((group) => dataGroupMatches(group, groupQuery)),
    [allGroups, groupQuery]
  )

  const selectedGroup =
    filteredGroups.find((group) => group.id === selectedGroupId) ??
    filteredGroups[0] ??
    null

  const rowSet = selectedGroup
    ? analysis?.rows[selectedGroup.id] ?? null
    : null
  const columns = rowSet?.columns ?? selectedGroup?.columns ?? []
  const sourceRows = rowSet?.rows ?? EMPTY_ROWS
  const filteredRows = React.useMemo(
    () => dataRowsForQuery(sourceRows, rowQuery),
    [rowQuery, sourceRows]
  )

  React.useEffect(() => {
    onCountChange(allGroups.length)
  }, [allGroups.length, onCountChange])

  const analyze = React.useCallback(async () => {
    if (!workspace || !scopeId || analyzing) return
    setAnalyzing(true)
    setError(null)
    try {
      const next = await analyzeScopeSemantic(workspace.id, scopeId)
      setSummary(next)
      const nextAnalysis = await getScopeAnalysis(workspace.id, scopeId)
      setAnalysis(nextAnalysis)
      setSelectedGroupId(null)
      setGroupQuery("")
      setRowQuery("")
      toast.success(
        `已分析 ${next.dataGroupCount} 个数据组、${next.dataRowCount} 行`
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

  const handleDataCreated = React.useCallback(
    async (outcome: DataCreateOutcome) => {
      if (!workspace || !scopeId) return
      try {
        const next = await analyzeScopeSemantic(workspace.id, scopeId)
        setSummary(next)
        const nextAnalysis = await getScopeAnalysis(workspace.id, scopeId)
        setAnalysis(nextAnalysis)
        let selected: string | null = null
        for (const file of nextAnalysis?.dataFiles ?? []) {
          for (const group of file.groups) {
            if (group.id === outcome.groupId) {
              selected = group.id
              break
            }
          }
          if (selected) break
        }
        setSelectedGroupId(selected ?? outcome.groupId)
        setGroupQuery("")
        setRowQuery("")
        setSourceOpen(false)
        toast.success(`已创建 ${outcome.path}`)
      } catch (reason) {
        toast.error(`已创建文件，但索引刷新失败：${failureMessage(reason)}`)
      }
    },
    [scopeId, workspace]
  )

  if (!hasStructureChannel()) {
    return (
      <div className="flex min-h-0 flex-1 flex-col items-center justify-center gap-3 px-6 text-center">
        <DatabaseIcon className="size-10 text-muted-foreground" />
        <h1 className="m-0 text-base font-semibold">数据页需要桌面宿主</h1>
        <p className="m-0 max-w-[440px] text-xs leading-relaxed text-muted-foreground">
          当前是浏览器预览，没有 Tauri 通道。请在 AutoTest 桌面窗口中打开此页面。
        </p>
      </div>
    )
  }

  const errors =
    summary?.diagnostics.filter((item) => item.severity === "error") ?? []
  const bindingCount =
    selectedGroup?.bindings.reduce(
      (count, binding) => count + (bindingNodeId(binding) ? 1 : 0),
      0
    ) ?? 0
  const selectedIssues = selectedGroup?.issues ?? []
  const selectedIssueErrors = selectedIssues.filter(
    (issue) => issue.level === "error"
  ).length
  const selectedIssuesReady = selectedGroup?.issuesReady === true

  return (
    <div className="flex min-h-0 flex-1 flex-col bg-background">
      <header className="flex flex-none flex-wrap items-center gap-3 border-b border-border/80 px-5 py-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <DatabaseIcon className="size-4 text-muted-foreground" />
            <h1 className="m-0 text-[15px] font-semibold tracking-tight">
              测试数据
            </h1>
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
              : "从 V5 语义索引浏览数据组、行和用例绑定"}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {workspaceList.workspaces.length > 0 ? (
            <select
              value={workspace?.id ?? ""}
              onChange={(event) => void chooseWorkspace(event.target.value)}
              disabled={loading || analyzing}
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
              disabled={loading || analyzing}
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
            {analyzing ? "分析中…" : summary ? "重新分析" : "分析数据"}
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={() => setCreateOpen(true)}
            disabled={!workspace || !scopeId || !activeScope?.supported}
            title="使用 V5 内置模板创建新的数据组文件"
          >
            <DatabaseZapIcon />
            新建数据
          </Button>
          <Button
            size="sm"
            variant="ghost"
            onClick={onOpenCases}
            title="打开用例页"
          >
            <ListTreeIcon />
            用例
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
          <DatabaseIcon className="size-10 text-muted-foreground" />
          <h2 className="m-0 mt-3 text-base font-semibold">还没有工作区</h2>
          <p className="m-0 mt-1 max-w-[420px] text-xs leading-relaxed text-muted-foreground">
            数据页读取 V5 测试作用域的数据组。先在结构页添加并扫描一个工作区。
          </p>
          <Button size="sm" className="mt-4" onClick={onOpenStructure}>
            打开工作区结构
          </Button>
        </div>
      ) : scopes.length === 0 ? (
        <div className="flex min-h-0 flex-1 flex-col items-center justify-center px-6 text-center">
          <DatabaseIcon className="size-10 text-muted-foreground" />
          <h2 className="m-0 mt-3 text-base font-semibold">没有 pytest 作用域</h2>
          <p className="m-0 mt-1 max-w-[420px] text-xs leading-relaxed text-muted-foreground">
            当前工作区没有识别到 pytest 测试作用域，因此没有可查询的数据索引。
          </p>
          <Button size="sm" className="mt-4" onClick={onOpenStructure}>
            查看工作区结构
          </Button>
        </div>
      ) : (
        <div className="flex min-h-0 flex-1">
          <aside className="flex w-[360px] flex-none flex-col border-r border-border/80 bg-muted/20">
            <div className="flex flex-none flex-col gap-2 border-b border-border/70 p-3">
              <Input
                value={groupQuery}
                onChange={(event) => setGroupQuery(event.target.value)}
                placeholder="搜索数据组、文件、描述、环境…"
                className="h-8 text-xs"
              />
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[10.5px] text-muted-foreground">
                <span>
                  {filteredGroups.length}/{allGroups.length} 个数据组
                </span>
                {summary ? (
                  <>
                    <span>·</span>
                    <span>{summary.dataRowCount} 行</span>
                  </>
                ) : null}
              </div>
              {summary ? (
                <div className="break-all text-[10px] text-muted-foreground">
                  数据根：{summary.dataRoot}
                </div>
              ) : null}
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto px-2 py-2">
              {loadingAnalysis ? (
                <div className="flex items-center justify-center gap-1.5 py-8 text-[11px] text-muted-foreground">
                  <LoaderCircleIcon className="size-3.5 animate-spin" />
                  读取数据索引…
                </div>
              ) : !summary ? (
                <div className="rounded-xl border border-dashed border-border p-4 text-[11px] leading-relaxed text-muted-foreground">
                  该作用域尚未分析数据。点击上方“分析数据”会执行 pytest 收集并读取
                  YAML 数据文件；不会运行测试。
                </div>
              ) : (
                <>
                  {errors.length > 0 ? (
                    <div className="mb-2 rounded-lg border border-destructive/30 bg-destructive/5 px-2.5 py-2 text-[10.5px] leading-relaxed text-destructive">
                      分析有 {errors.length} 条错误诊断（{errors[0]?.code}：
                      {errors[0]?.message}）。
                    </div>
                  ) : null}
                  {filteredGroups.length === 0 ? (
                    <div className="rounded-xl border border-dashed border-border p-4 text-[11px] leading-relaxed text-muted-foreground">
                      {allGroups.length === 0
                        ? "没有发现数据组。检查数据根、YAML 格式或分析诊断。"
                        : "没有匹配搜索条件的数据组。"}
                    </div>
                  ) : (
                    filteredGroups.map((group) => {
                      const activeGroup = group.id === selectedGroup?.id
                      const groupIssues = group.issues ?? []
                      const groupErrors = groupIssues.filter(
                        (issue) => issue.level === "error"
                      ).length
                      return (
                        <button
                          key={group.id}
                          type="button"
                          onClick={() => {
                            setSelectedGroupId(group.id)
                            setRowQuery("")
                          }}
                          className={cn(
                            "mb-1 flex w-full items-start gap-2 rounded-lg border px-2.5 py-2 text-left transition-colors",
                            activeGroup
                              ? "border-border bg-background shadow-sm"
                              : "border-transparent hover:border-border/70 hover:bg-background/70"
                          )}
                        >
                          <span className="min-w-0 flex-1">
                            <span className="flex items-center gap-1.5">
                              <b className="truncate text-[11.5px] font-medium text-foreground">
                                {group.name}
                              </b>
                              {group.labels.env ? (
                                <Badge
                                  variant="outline"
                                  className="h-[18px] shrink-0 px-1 text-[9.5px] text-muted-foreground"
                                >
                                  {group.labels.env}
                                </Badge>
                              ) : null}
                            </span>
                            <span className="mt-0.5 block break-all font-mono text-[10px] text-muted-foreground">
                              {group.file}
                            </span>
                            <span className="mt-0.5 block text-[10px] text-muted-foreground">
                              {group.rowCount} 行
                              {group.bindings.length > 0
                                ? ` · ${group.bindings.length} 个绑定`
                                : ""}
                              {groupIssues.length > 0 ? (
                                <span
                                  className={cn(
                                    groupErrors > 0
                                      ? "text-red-600 dark:text-red-300"
                                      : "text-amber-600 dark:text-amber-300"
                                  )}
                                >
                                  {" "}
                                  ·{" "}
                                  {groupErrors > 0
                                    ? `${groupErrors} 错误`
                                    : `${groupIssues.length} 提示`}
                                </span>
                              ) : null}
                            </span>
                          </span>
                        </button>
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
                <DatabaseIcon className="size-9 text-muted-foreground" />
                <h2 className="m-0 mt-3 text-base font-semibold">分析作用域数据</h2>
                <p className="m-0 mt-1 max-w-[460px] text-xs leading-relaxed text-muted-foreground">
                  V5 数据索引来自作用域数据根下的 YAML 文件。分析会执行 pytest 收集
                  以建立用例与数据组的绑定，并读取数据文件；不会运行测试用例。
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
                  {analyzing ? "分析中…" : "分析数据"}
                </Button>
              </div>
            ) : !selectedGroup ? (
              <div className="flex h-full items-center justify-center text-xs text-muted-foreground">
                {filteredGroups.length === 0
                  ? "当前搜索没有数据组"
                  : "选择一个数据组查看行"}
              </div>
            ) : (
              <div className="flex flex-col gap-3">
                <section className="rounded-2xl border border-border/80 bg-background p-4">
                  <div className="flex flex-wrap items-start gap-2">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="m-0 min-w-0 break-words text-[15px] font-semibold">
                          {selectedGroup.name}
                        </h2>
                        {selectedGroup.labels.env ? (
                          <Badge
                            variant="outline"
                            className="h-[20px] px-1.5 text-[10px] text-muted-foreground"
                          >
                            env: {selectedGroup.labels.env}
                          </Badge>
                        ) : null}
                        <Badge
                          variant="outline"
                          className="h-[20px] px-1.5 text-[10px] text-muted-foreground"
                        >
                          {selectedGroup.rowCount} 行
                        </Badge>
                        {selectedIssuesReady && selectedIssueErrors > 0 ? (
                          <Badge
                            variant="outline"
                            className="h-[20px] border-red-500/30 bg-red-500/10 px-1.5 text-[10px] text-red-700 dark:text-red-300"
                          >
                            {selectedIssueErrors} 错误
                          </Badge>
                        ) : null}
                        {selectedIssuesReady &&
                        selectedIssues.length - selectedIssueErrors > 0 ? (
                          <Badge
                            variant="outline"
                            className="h-[20px] border-amber-500/30 bg-amber-500/10 px-1.5 text-[10px] text-amber-700 dark:text-amber-300"
                          >
                            {selectedIssues.length - selectedIssueErrors} 提示
                          </Badge>
                        ) : null}
                      </div>
                      <div className="mt-1 break-all text-[11px] text-muted-foreground">
                        {selectedGroup.file}
                      </div>
                      <div className="mt-0.5 break-all font-mono text-[10px] text-muted-foreground">
                        {selectedGroup.id} · form: {selectedGroup.form}
                      </div>
                      {selectedGroup.desc ? (
                        <p className="m-0 mt-2 whitespace-pre-wrap text-[11px] leading-relaxed text-foreground">
                          {selectedGroup.desc}
                        </p>
                      ) : null}
                    </div>
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => setSourceOpen((open) => !open)}
                      title="读取并编辑该数据组所在 YAML/JSON 文件"
                    >
                      <FilePenLineIcon />
                      {sourceOpen ? "收起源码" : "编辑源码"}
                    </Button>
                  </div>
                </section>

                <section className="rounded-2xl border border-border/80 bg-background p-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="m-0 text-[13px] font-semibold">数据校验</h3>
                    <span className="text-[10.5px] text-muted-foreground">
                      语义索引静态校验
                    </span>
                  </div>
                  {!selectedIssuesReady ? (
                    <div className="mt-2 text-[11px] leading-relaxed text-muted-foreground">
                      当前缓存的索引没有校验信息；重新分析该作用域后生成。
                    </div>
                  ) : selectedIssues.length === 0 ? (
                    <div className="mt-2 text-[11px] text-muted-foreground">
                      未发现静态字段问题（不能替代 pytest 收集或运行时的 fixture 检查）。
                    </div>
                  ) : (
                    <div className="mt-2 flex flex-col gap-1.5">
                      {selectedIssues.map((issue, index) => (
                        <div
                          key={`${issue.code}:${issue.row ?? "field"}:${index}`}
                          className="flex items-start gap-2 rounded-lg border border-border/60 bg-muted/20 px-2.5 py-2 text-[11px]"
                        >
                          <Badge
                            variant="outline"
                            className={cn(
                              "h-[18px] shrink-0 px-1 text-[9.5px]",
                              issue.level === "error"
                                ? "border-red-500/30 bg-red-500/10 text-red-700 dark:text-red-300"
                                : "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300"
                            )}
                          >
                            {dataIssueLabel(issue.code)}
                          </Badge>
                          <span className="min-w-0 flex-1 break-words leading-relaxed text-foreground">
                            {issue.message}
                            {issue.row !== undefined ? (
                              <span className="ml-1 text-muted-foreground">
                                （第 {issue.row + 1} 行）
                              </span>
                            ) : null}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </section>

                {sourceOpen && workspace ? (
                  <SourceEditor
                    workspaceId={workspace.id}
                    scopeId={scopeId}
                    path={selectedGroup.file}
                    onSaved={refreshSemanticStatus}
                  />
                ) : null}

                <section className="rounded-2xl border border-border/80 bg-background p-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="m-0 text-[13px] font-semibold">用例绑定</h3>
                    <span className="text-[10.5px] text-muted-foreground">
                      {bindingCount} 个可定位引用
                    </span>
                  </div>
                  {selectedGroup.bindings.length === 0 ? (
                    <div className="mt-2 text-[11px] text-muted-foreground">
                      该数据组没有发现测试引用。可能在 YAML 中未被用例参数化引用，或绑定
                      信息在当前适配器版本中不可用。
                    </div>
                  ) : (
                    <div className="mt-2 flex flex-col gap-1.5">
                      {selectedGroup.bindings.map((binding, index) => {
                        const nodeid = bindingNodeId(binding)
                        return (
                          <div
                            key={`${nodeid}:${index}`}
                            className="flex flex-wrap items-center gap-2 rounded-lg border border-border/60 bg-muted/20 px-2.5 py-2"
                          >
                            <div className="min-w-0 flex-1">
                              <div className="break-all font-mono text-[10.5px] text-foreground">
                                {nodeid || "(无法构造 nodeid)"}
                              </div>
                              <div className="mt-0.5 flex flex-wrap gap-x-2 text-[10px] text-muted-foreground">
                                {binding.markerLine > 0 ? (
                                  <span>line {binding.markerLine}</span>
                                ) : null}
                                {binding.params.length > 0 ? (
                                  <span>
                                    params: {binding.params.join(", ")}
                                  </span>
                                ) : null}
                                {binding.fixtures.length > 0 ? (
                                  <span>
                                    fixtures: {binding.fixtures.join(", ")}
                                  </span>
                                ) : null}
                              </div>
                            </div>
                            <Button
                              size="xs"
                              variant="ghost"
                              disabled={!nodeid}
                              onClick={() => onOpenCase(nodeid, scopeId)}
                              title="在 V5 用例页按 nodeid 定位该用例"
                            >
                              <SquareArrowOutUpRightIcon />
                              打开用例
                            </Button>
                          </div>
                        )
                      })}
                    </div>
                  )}
                </section>

                <section className="rounded-2xl border border-border/80 bg-background p-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="m-0 text-[13px] font-semibold">数据行</h3>
                    <span className="text-[10.5px] text-muted-foreground">
                      {filteredRows.length}/{sourceRows.length} 行
                    </span>
                    <div className="ml-auto flex min-w-[200px] max-w-full flex-wrap items-center gap-1.5">
                      <Input
                        value={rowQuery}
                        onChange={(event) => setRowQuery(event.target.value)}
                        placeholder="搜索任意列…"
                        className="h-8 min-w-[180px] flex-1 text-xs"
                      />
                    </div>
                  </div>
                  {columns.length === 0 ? (
                    <div className="mt-3 text-[11px] text-muted-foreground">
                      该组没有可展示的列。
                    </div>
                  ) : sourceRows.length === 0 ? (
                    <div className="mt-3 text-[11px] text-muted-foreground">
                      该组没有数据行。
                    </div>
                  ) : filteredRows.length === 0 ? (
                    <div className="mt-3 text-[11px] text-muted-foreground">
                      没有匹配搜索条件的数据行。
                    </div>
                  ) : (
                    <>
                      <div className="mt-2 overflow-auto rounded-lg border border-border/70">
                        <table className="min-w-full border-collapse text-left text-[10.5px]">
                          <thead className="bg-muted/70 text-muted-foreground">
                            <tr>
                              <th className="w-10 border-b border-border/70 px-2 py-1.5 text-right font-medium">
                                #
                              </th>
                              {columns.map((column) => (
                                <th
                                  key={column.name}
                                  className="border-b border-border/70 px-2 py-1.5 font-medium"
                                  title={`${column.name} · ${column.type}${column.secret ? " · secret" : ""}`}
                                >
                                  {column.name}
                                  {column.secret ? " *" : ""}
                                </th>
                              ))}
                            </tr>
                          </thead>
                          <tbody>
                            {filteredRows.slice(0, 500).map((row, rowIndex) => (
                              <tr
                                key={rowIndex}
                                className="border-b border-border/50 last:border-b-0 hover:bg-muted/30"
                              >
                                <td className="px-2 py-1.5 text-right tabular-nums text-muted-foreground">
                                  {rowIndex + 1}
                                </td>
                                {columns.map((column, columnIndex) => (
                                  <td
                                    key={column.name}
                                    className="max-w-[360px] whitespace-pre-wrap break-words px-2 py-1.5 align-top text-foreground"
                                  >
                                    {column.secret
                                      ? "••••••"
                                      : dataCellText(row[columnIndex])}
                                  </td>
                                ))}
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                      {filteredRows.length > 500 ? (
                        <div className="mt-2 text-[10.5px] text-muted-foreground">
                          仅显示前 500 行，剩余 {filteredRows.length - 500} 行请缩小搜索范围。
                        </div>
                      ) : null}
                    </>
                  )}
                </section>
              </div>
            )}
          </main>
        </div>
      )}
      {activeScope && workspace ? (
        <CreateDataDialog
          open={createOpen}
          onOpenChange={setCreateOpen}
          workspaceId={workspace.id}
          scope={activeScope}
          onCreated={handleDataCreated}
        />
      ) : null}
    </div>
  )
}
