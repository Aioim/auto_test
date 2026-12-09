import * as React from "react"
import { toast as sonnerToast } from "sonner"

import CaseManagementPage from "@/features/cases/case-management-page"
import DataCatalogPage from "@/features/catalog/catalog-page"
import type { DataSourceFilter } from "@/features/catalog/types"
import ProjectConfigPage from "@/features/projects/project-config-page"
import RunCenterPage from "@/features/runs/run-center-page"
import {
  activeProjectOf,
  useProjectDocument,
} from "@/features/projects/lib/project-store"
import { AppSidebar, type ShellRecentRun, type ShellView } from "@/components/app-sidebar"
import { AppErrorBoundary } from "@/components/app-error-boundary"
import { AppTitlebar } from "@/components/app-titlebar"
import { GlobalTooltip } from "@/components/global-tooltip"
import { SettingsSheet } from "@/components/settings-sheet"
import { WorkspaceErrorBar } from "@/features/workspace/components/workspace-controls"
import { WorkspaceStatus } from "@/features/workspace/components/workspace-status"
import {
  bootstrapWorkspace,
  dismissWorkspaceError,
  installWorkspaceFocusSync,
  refreshWorkspace,
  useWorkspaceState,
} from "@/features/workspace/store"
import { Toaster } from "@/components/ui/sonner"
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar"
import { ThemeProvider } from "@/components/theme-provider"
import { TooltipProvider } from "@/components/ui/tooltip"

type View = ShellView

/** 项目配置页与运行中心没有 AI 面板；标题栏据此隐藏入口，其余页面保持原行为。 */
const AI_PANEL_ID: Record<View, string | null> = {
  cases: "case-ai-panel",
  catalog: "catalog-ai-panel",
  projects: null,
  runs: null,
}

/**
 * 应用外壳。
 *
 * 标题栏、左侧导航只在这里渲染一次：切换页面只切换内容区，
 * 外壳的布局与文案保持不变。页面自身只负责内容、弹层与快捷键。
 */
export default function App() {
  // 默认进入测试数据页；四个页面常驻挂载，返回时筛选、详情与配置都还在。
  const [view, setView] = React.useState<View>("catalog")
  // 当前项目由全局配置仓库提供：侧栏显示项目数，标题栏项目下拉负责切换。
  const projectDocument = useProjectDocument()
  const workspace = useWorkspaceState()
  const activeProject = React.useMemo(
    () => activeProjectOf(projectDocument),
    [projectDocument]
  )
  const [aiOpen, setAiOpen] = React.useState(false)
  const [settingsOpen, setSettingsOpen] = React.useState(false)
  const [catalogEnv, setCatalogEnv] = React.useState<DataSourceFilter>("beta")
  // 用例页 → 数据页的定位目标：`file#group`。
  const [catalogFocus, setCatalogFocus] = React.useState<{
    file: string
    group: string
  } | null>(null)
  // 数据页 → 用例页的定位目标：用例 id（pytest nodeid）。
  const [caseFocus, setCaseFocus] = React.useState<{
    caseId: string
  } | null>(null)

  // 侧栏计数与最近运行由页面回填，保证导航上的数字和列表同源。
  const [caseCount, setCaseCount] = React.useState(0)
  const [datasetCount, setDatasetCount] = React.useState(0)
  const [runCount, setRunCount] = React.useState(0)
  const [recentRuns, setRecentRuns] = React.useState<ShellRecentRun[]>([])
  // 侧栏「最近运行」→ 运行中心的定位目标；每次点击都新建对象。
  const [runFocus, setRunFocus] = React.useState<{ runId?: string } | null>(null)
  // 仓库状态（Git 快照 + 索引来源）也由页面回填：用例页与数据页各存一份，
  // 切换页面时直接取当前 view 的那份，不需要“先清空再填”的过渡。
  const [navStatus, setNavStatus] = React.useState<
    Partial<Record<View, React.ReactNode>>
  >({})

  const setCaseNavStatus = React.useCallback((node: React.ReactNode) => {
    setNavStatus((prev) => (prev.cases === node ? prev : { ...prev, cases: node }))
  }, [])
  const setCatalogNavStatus = React.useCallback((node: React.ReactNode) => {
    setNavStatus((prev) =>
      prev.catalog === node ? prev : { ...prev, catalog: node }
    )
  }, [])
  const setRunNavStatus = React.useCallback((node: React.ReactNode) => {
    setNavStatus((prev) =>
      prev.runs === node ? prev : { ...prev, runs: node }
    )
  }, [])

  const notify = React.useCallback((message: string, kind?: "warn") => {
    if (kind === "warn") sonnerToast.warning(message)
    else sonnerToast.success(message)
  }, [])

  // 当前项目变化时重新打开工作区；窗口重新获得焦点时补一次轻量 delta。
  const activeRoot = activeProject?.rootPath ?? null
  React.useEffect(() => {
    void bootstrapWorkspace(activeRoot)
    // 项目切换时先清掉旧项目的侧栏状态，避免加载期间显示上一仓库的 Git/计数。
    setNavStatus({})
    setCaseCount(0)
    setDatasetCount(0)
    setRunCount(0)
    setRecentRuns([])
  }, [activeRoot])
  React.useEffect(() => installWorkspaceFocusSync(), [])

  const retryWorkspace = React.useCallback(() => {
    if (workspace.workspaceId) void refreshWorkspace()
    else void bootstrapWorkspace(activeRoot)
  }, [activeRoot, workspace.workspaceId])

  const navigate = React.useCallback((next: View) => setView(next), [])
  const openSettings = React.useCallback(() => setSettingsOpen(true), [])
  // 每次跳转都新建对象：数据页以 identity 变化判断"又跳了一次"。
  const openCatalog = React.useCallback(
    (target?: { file: string; group: string }) => {
      setCatalogFocus(target ? { ...target } : null)
      setView("catalog")
    },
    []
  )
  // 与 openCatalog 对称：数据页的「引用测试」卡片直接落到用例详情。
  const openCases = React.useCallback((target: { caseId: string }) => {
    setCaseFocus({ ...target })
    setView("cases")
  }, [])
  const openRuns = React.useCallback((runId?: string) => {
    setRunFocus(runId ? { runId } : {})
    setView("runs")
  }, [])

  return (
    <ThemeProvider>
      <TooltipProvider>
        <GlobalTooltip />
        <AppErrorBoundary>
          <SidebarProvider
          className="h-svh overflow-hidden"
          style={
            {
              "--sidebar-width": "var(--case-sidebar-width)",
              "--header-height": "2rem",
            } as React.CSSProperties
          }
        >
          <div
            className="case-root flex h-svh w-full flex-col overflow-hidden"
            data-ai-open={aiOpen}
            data-view={view}
          >
            <AppTitlebar
              aiPanelId={AI_PANEL_ID[view] ?? undefined}
              aiOpen={aiOpen}
              onToggleAi={
                AI_PANEL_ID[view] ? () => setAiOpen((open) => !open) : undefined
              }
              onOpenProjects={() => setView("projects")}
              onNotify={() => notify("通知：3 条 · 1 条校验异常待处理")}
            />

            <div className="relative flex min-h-0 flex-1 bg-muted/40">
              <AppSidebar
                view={view}
                caseCount={caseCount}
                datasetCount={datasetCount}
                projectCount={projectDocument.projects.length}
                runCount={runCount}
                recentRuns={recentRuns}
                status={navStatus[view]}
                onNavigate={navigate}
                onOpenRun={(runId) => openRuns(runId)}
                onOpenRuns={() => openRuns()}
                onOpenSettings={openSettings}
                onAction={notify}
              />

              <SidebarInset className="min-h-0 overflow-hidden bg-muted/40">
                {workspace.error && workspace.phase === "ready" ? (
                  <WorkspaceErrorBar
                    failure={workspace.error}
                    onRetry={retryWorkspace}
                    onDismiss={dismissWorkspaceError}
                  />
                ) : null}

                {workspace.phase === "ready" ? (
                  <>
                    <div
                      className={
                        view === "cases"
                          ? "flex min-h-0 flex-1"
                          : "hidden"
                      }
                    >
                      <CaseManagementPage
                        active={view === "cases"}
                        aiOpen={aiOpen}
                        onAiOpenChange={setAiOpen}
                        settingsOpen={settingsOpen}
                        onOpenSettings={openSettings}
                        onCountChange={setCaseCount}
                        onNavStatusChange={setCaseNavStatus}
                        onOpenCatalog={openCatalog}
                        focus={caseFocus}
                      />
                    </div>

                    <div
                      className={
                        view === "catalog"
                          ? "flex min-h-0 flex-1"
                          : "hidden"
                      }
                    >
                      <DataCatalogPage
                        active={view === "catalog"}
                        aiOpen={aiOpen}
                        onAiOpenChange={setAiOpen}
                        settingsOpen={settingsOpen}
                        onOpenSettings={openSettings}
                        env={catalogEnv}
                        onEnvChange={setCatalogEnv}
                        onCountChange={setDatasetCount}
                        onNavStatusChange={setCatalogNavStatus}
                        focus={catalogFocus}
                        onOpenCase={(caseId) => openCases({ caseId })}
                      />
                    </div>

                    <div
                      className={
                        view === "runs" ? "flex min-h-0 flex-1" : "hidden"
                      }
                    >
                      <RunCenterPage
                        active={view === "runs"}
                        settingsOpen={settingsOpen}
                        onOpenSettings={openSettings}
                        onCountChange={setRunCount}
                        onRecentRunsChange={setRecentRuns}
                        onNavStatusChange={setRunNavStatus}
                        focus={runFocus}
                      />
                    </div>
                  </>
                ) : view === "projects" ? null : (
                  <WorkspaceStatus state={workspace} onRetry={retryWorkspace} />
                )}

                <div
                  className={
                    view === "projects"
                      ? "flex min-h-0 flex-1"
                      : "hidden"
                  }
                >
                  <ProjectConfigPage
                    key={projectDocument.activeProjectId ?? "none"}
                    active={view === "projects"}
                  />
                </div>
              </SidebarInset>
            </div>
          </div>

          <SettingsSheet
            open={settingsOpen}
            onOpenChange={setSettingsOpen}
          />

          <Toaster position="bottom-right" offset={16} />
          </SidebarProvider>
        </AppErrorBoundary>
      </TooltipProvider>
    </ThemeProvider>
  )
}
