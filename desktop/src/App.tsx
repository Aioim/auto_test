import * as React from "react"
import { toast as sonnerToast } from "sonner"
import { isTauri } from "@tauri-apps/api/core"

import { flushAllEditors } from "@/features/editing/lib/flush-registry"
import { OpenProjectDialog } from "@/features/projects/components/open-project-dialog"
import type { AddProjectInput } from "@/features/projects/components/open-project-dialog"
import { sameProjectRoot } from "@/features/projects/lib/project-view"
import { useRecentProjects } from "@/features/workspace/use-recent-projects"
import {
  openProject,
  saveProjectConfig,
  validateProject,
} from "@/features/workspace/client"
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
  disposeWorkspaceEvents,
  installWorkspaceFocusSync,
  repairWorkspaceToolchain,
  refreshWorkspace,
  useWorkspaceState,
} from "@/features/workspace/store"
import { Toaster } from "@/components/ui/sonner"
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar"
import { ThemeProvider } from "@/components/theme-provider"
import { TooltipProvider } from "@/components/ui/tooltip"

type View = ShellView

/**
 * 四个页面按入口拆成独立 chunk：冷启动首包只含外壳、主题和共享 store。
 * 页面仍同时常驻挂载（加载完成后用 hidden 切换），所以切换不会丢筛选、草稿或详情。
 */
const loadCaseManagementPage = () =>
  import("@/features/cases/case-management-page")
const loadDataCatalogPage = () => import("@/features/catalog/catalog-page")
const loadRunCenterPage = () => import("@/features/runs/run-center-page")
const loadProjectPage = () =>
  import("@/features/projects/project-page").then((module) => ({
    default: module.ProjectPage,
  }))

const CaseManagementPage = React.lazy(loadCaseManagementPage)
const DataCatalogPage = React.lazy(loadDataCatalogPage)
const RunCenterPage = React.lazy(loadRunCenterPage)
const ProjectPage = React.lazy(loadProjectPage)

const PAGE_LOADERS: Record<View, () => Promise<unknown>> = {
  cases: loadCaseManagementPage,
  catalog: loadDataCatalogPage,
  projects: loadProjectPage,
  runs: loadRunCenterPage,
}

function PageLoading() {
  return (
    <div className="flex h-full min-h-0 flex-1 items-center justify-center text-sm text-muted-foreground">
      正在加载页面…
    </div>
  )
}

/** 项目配置页与运行中心没有 AI 面板；标题栏入口仍显示，但置灰不可用。 */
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
  // Start the active page's chunk while the host opens/analyzes the workspace;
  // a load failure is surfaced by the lazy boundary when the page renders.
  React.useEffect(() => {
    void PAGE_LOADERS[view]().catch(() => {})
  }, [view])
  // 当前项目来自宿主会话状态；项目配置（根 + 解释器）存在应用数据目录，
  // 项目目录里不再生成描述文件；旧文件仅作兼容读取。
  // 解构成普通值：hook 每次渲染返回新对象，直接读 `recentProjects.current`
  // 会让 effect / callback 的依赖数组失真。
  const {
    recent: projectList,
    current: currentRoot,
    loading: projectsLoading,
    error: channelFailure,
    refresh: refreshProjects,
  } = useRecentProjects()
  const workspace = useWorkspaceState()
  const [aiOpen, setAiOpen] = React.useState(false)
  const [settingsOpen, setSettingsOpen] = React.useState(false)
  const [pickerOpen, setPickerOpen] = React.useState(false)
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

  // 「诊断」走 `project.validate`：内置引擎 / 解释器 / 工具链 / 根 /
  // pytest 配置 / Git 的真实检查，不再依赖引擎管理页。
  const handleDiagnose = React.useCallback(() => {
    void validateProject()
      .then((result) => {
        const failed = result.checks.filter((check) => check.status !== "ok")
        if (failed.length === 0) {
          notify("诊断：全部通过")
          return
        }
        const errors = failed.filter((check) => check.status === "error").length
        const detail = failed
          .slice(0, 3)
          .map((check) => `${check.name}：${check.message}`)
          .join("；")
        notify(
          `诊断：${failed.length} 项提示${errors > 0 ? `（${errors} 项错误）` : ""} · ${detail}`,
          "warn"
        )
      })
      .catch((reason: unknown) => {
        notify(
          `诊断失败：${reason instanceof Error ? reason.message : "宿主未响应"}`,
          "warn"
        )
      })
  }, [notify])

  // 先等宿主状态读完再决定：否则启动瞬间会用「没有项目」盖住真正的
  // 通道故障（浏览器预览 / 宿主未起）。项目变化时清掉旧项目的侧栏状态，
  // 避免加载期间显示上一仓库的 Git/计数。
  const openedRoot = React.useRef<string | null>(null)
  React.useEffect(() => {
    if (projectsLoading) return
    if (openedRoot.current !== currentRoot) {
      openedRoot.current = currentRoot
      setNavStatus({})
      setCaseCount(0)
      setDatasetCount(0)
      setRunCount(0)
      setRecentRuns([])
    }
    void bootstrapWorkspace(currentRoot, channelFailure)
  }, [currentRoot, projectsLoading, channelFailure])
  React.useEffect(() => installWorkspaceFocusSync(), [])
  // Detach the host event listeners when the shell unmounts (window close,
  // hot reload): without this the listeners outlive the React tree.
  React.useEffect(() => () => disposeWorkspaceEvents(), [])

  // 关窗前把编辑器里还没落盘的输入写完：自动保存有 800ms 防抖，窗口一关
  // 组件不会卸载，清理函数也不会跑，最后几次按键就丢了。
  // 明确写失败（冲突 / 磁盘只读）时先取消这次关闭并提示；超时或 destroy 失败
  // 都不阻塞关闭——不能把应用卡在关不掉的窗口里。
  React.useEffect(() => {
    if (!isTauri()) return
    let disposed = false
    let unlisten: (() => void) | null = null
    // 第一次关闭请求：拦下来、写完再 destroy；destroy 失败时下一次请求直接
    // 按系统默认关闭（不再 preventDefault），保证窗口总能关掉。
    let closing = false
    void (async () => {
      try {
        const { getCurrentWindow } = await import("@tauri-apps/api/window")
        const window_ = getCurrentWindow()
        const stop = await window_.onCloseRequested(async (event) => {
          if (closing) return
          closing = true
          event.preventDefault()
          const result = await flushAllEditors(2500)
          if (result === "blocked") {
            // 有编辑器明确写失败（冲突 / 磁盘错误）：先别关，让用户处理。
            // 再点一次关闭会走系统默认路径（closing 已置位），不会把人困住。
            sonnerToast.warning(
              "还有未保存的改动（保存失败或冲突），已取消关闭；处理后再关闭，或再点一次强制退出"
            )
            return
          }
          try {
            await window_.destroy()
          } catch {
            // 下一次关闭请求会走系统默认路径（closing 已置位）。
          }
        })
        if (disposed) stop()
        else unlisten = stop
      } catch {
        // 浏览器预览或窗口 API 不可用：按系统默认关闭。
      }
    })()
    return () => {
      disposed = true
      unlisten?.()
    }
  }, [])

  const retryWorkspace = React.useCallback(() => {
    if (workspace.workspaceId) {
      void refreshWorkspace()
      return
    }
    // 没有工作区时先重新探测通道；读到项目后由上面的 effect 打开。
    refreshProjects()
  }, [refreshProjects, workspace.workspaceId])

  /**
   * 「修复运行环境」：让宿主重新挑选解释器（可选安装 pytest），成功后
   * store 会强制重新打开工作区；失败时把下一步留给错误卡展示。
   */
  const handleRepairToolchain = React.useCallback(
    async (install: boolean) => {
      try {
        const result = await repairWorkspaceToolchain(install)
        if (result.ok) {
          notify(
            result.installed ? "运行环境已修复，并安装了 pytest" : "运行环境已修复"
          )
        } else {
          sonnerToast.warning(result.message, {
            description: result.canInstall
              ? "点错误卡里的「安装/升级 pytest」继续"
              : (result.hint ?? undefined),
          })
        }
        return result
      } catch (reason) {
        sonnerToast.warning("修复运行环境失败", {
          description: reason instanceof Error ? reason.message : undefined,
        })
        return null
      }
    },
    [notify]
  )

  /**
   * 打开项目：更新绑定后刷新最近项目。
   *
   * 同一个项目被重新打开（保存配置后用「打开项目」/「重新打开」）时
   * `currentRoot` 不会变，下面的 effect 不会触发；此时必须在这里强制重开
   * 工作区，否则页面会停在配置生效前的旧投影（看起来像“配置了却加载不出来”）。
   */
  const openProjectAt = React.useCallback(
    async (path: string) => {
      const project = await openProject(path)
      refreshProjects()
      if (sameProjectRoot(project.root, currentRoot)) {
        await bootstrapWorkspace(project.root, null, true)
      }
      notify(`已打开「${project.name}」`)
    },
    [currentRoot, notify, refreshProjects]
  )

  /**
   * 「添加项目」：先落地项目配置（有根时），再走统一的打开路径。
   *
    * 只填目录 = 直接打开：pytest 项目由宿主自动使用内置引擎并
   * 派生根；非 pytest 目录只读打开。填了根就先保存配置再打开。
   */
  const addProject = React.useCallback(
    async (input: AddProjectInput) => {
      if (input.roots.length > 0) {
        await saveProjectConfig({
          path: input.path,
          roots: input.roots,
        })
      }
      await openProjectAt(input.path)
    },
    [openProjectAt]
  )

  const selectProject = React.useCallback(
    (path: string, name: string) => {
      // 选中已在打开的项目：按「重新打开」处理，再走一次扫描。
      if (sameProjectRoot(path, currentRoot) && !channelFailure) {
        retryWorkspace()
        return
      }
      void openProjectAt(path).catch((reason: unknown) => {
        sonnerToast.error(
          reason instanceof Error ? reason.message : `打开「${name}」失败`
        )
      })
    },
    [channelFailure, currentRoot, openProjectAt, retryWorkspace]
  )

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
              runsActive={view === "runs"}
              onOpenRuns={() => openRuns()}
            />

            <div className="relative flex min-h-0 flex-1 bg-muted/40">
              <AppSidebar
                view={view}
                caseCount={caseCount}
                datasetCount={datasetCount}
                projectCount={projectList.length}
                runCount={runCount}
                recentRuns={recentRuns}
                projects={projectList}
                currentProject={currentRoot}
                status={navStatus[view]}
                onSelectProject={selectProject}
                onAddProject={() => setPickerOpen(true)}
                onNavigate={navigate}
                onOpenRun={(runId) => openRuns(runId)}
                onOpenRuns={() => openRuns()}
                onOpenSettings={openSettings}
                onDiagnose={handleDiagnose}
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
                      <React.Suspense fallback={<PageLoading />}>
                        <CaseManagementPage
                          active={view === "cases"}
                          aiOpen={aiOpen}
                          onAiOpenChange={setAiOpen}
                          settingsOpen={settingsOpen}
                          onOpenSettings={openSettings}
                          onCountChange={setCaseCount}
                          onNavStatusChange={setCaseNavStatus}
                          onOpenCatalog={openCatalog}
                          onOpenProjects={() => setView("projects")}
                          focus={caseFocus}
                        />
                      </React.Suspense>
                    </div>

                    <div
                      className={
                        view === "catalog"
                          ? "flex min-h-0 flex-1"
                          : "hidden"
                      }
                    >
                      <React.Suspense fallback={<PageLoading />}>
                        <DataCatalogPage
                          active={view === "catalog"}
                          aiOpen={aiOpen}
                          onAiOpenChange={setAiOpen}
                          settingsOpen={settingsOpen}
                          onOpenSettings={openSettings}
                          onCountChange={setDatasetCount}
                          onNavStatusChange={setCatalogNavStatus}
                          focus={catalogFocus}
                          onOpenCase={(caseId) => openCases({ caseId })}
                        />
                      </React.Suspense>
                    </div>

                    <div
                      className={
                        view === "runs" ? "flex min-h-0 flex-1" : "hidden"
                      }
                    >
                      <React.Suspense fallback={<PageLoading />}>
                        <RunCenterPage
                          active={view === "runs"}
                          settingsOpen={settingsOpen}
                          onOpenSettings={openSettings}
                          onCountChange={setRunCount}
                          onRecentRunsChange={setRecentRuns}
                          onNavStatusChange={setRunNavStatus}
                          focus={runFocus}
                        />
                      </React.Suspense>
                    </div>
                  </>
                ) : view === "projects" ? null : (
                  <WorkspaceStatus
                    state={workspace}
                    onRetry={retryWorkspace}
                    onOpenProject={() => setPickerOpen(true)}
                    onOpenProjectConfig={() => setView("projects")}
                    onRepairToolchain={handleRepairToolchain}
                  />
                )}

                <div
                  className={
                    view === "projects"
                      ? "flex min-h-0 flex-1"
                      : "hidden"
                  }
                >
                  <React.Suspense fallback={<PageLoading />}>
                    <ProjectPage
                      onOpenProject={() => setPickerOpen(true)}
                      onSelectProject={selectProject}
                      onReopenProject={openProjectAt}
                    />
                  </React.Suspense>
                </div>
              </SidebarInset>
            </div>
          </div>

          <SettingsSheet
            open={settingsOpen}
            onOpenChange={setSettingsOpen}
          />

          <OpenProjectDialog
            open={pickerOpen}
            onOpenChange={setPickerOpen}
            onAdd={addProject}
          />

          <Toaster position="bottom-right" offset={16} />
          </SidebarProvider>
        </AppErrorBoundary>
      </TooltipProvider>
    </ThemeProvider>
  )
}
