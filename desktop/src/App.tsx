import * as React from "react"
import { toast as sonnerToast } from "sonner"
import { isTauri } from "@tauri-apps/api/core"

import { flushAllEditors } from "@/lib/edit-flush"
import { V5RunCenterPage } from "@/features/v5-runs/run-center-page"
import { StructurePage } from "@/features/structure/structure-page"
import { V5CasesPage } from "@/features/v5-cases/cases-page"
import { V5DataPage } from "@/features/v5-data/data-page"
import { AppSidebar, type ShellRecentRun, type ShellView } from "@/components/app-sidebar"
import { AppErrorBoundary } from "@/components/app-error-boundary"
import { AppTitlebar } from "@/components/app-titlebar"
import { GlobalTooltip } from "@/components/global-tooltip"
import { SettingsSheet } from "@/components/settings-sheet"
import { Toaster } from "@/components/ui/sonner"
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar"
import { ThemeProvider } from "@/components/theme-provider"
import { TooltipProvider } from "@/components/ui/tooltip"

type View = ShellView

/**
 * 应用外壳。
 *
 * 标题栏、左侧导航只在这里渲染一次：切换页面只切换内容区，
 * 外壳的布局与文案保持不变。页面自身只负责内容、弹层与快捷键。
 */
export default function App() {
  // 默认进入测试数据页；四个页面常驻挂载，返回时筛选、详情与配置都还在。
  const [view, setView] = React.useState<View>("structure")
  const [settingsOpen, setSettingsOpen] = React.useState(false)
  // 数据页 → 用例页的定位目标：用例 id（pytest nodeid）。
  const [caseFocus, setCaseFocus] = React.useState<{
    caseId: string
    scopeId?: string
  } | null>(null)

  // 侧栏计数与最近运行由页面回填，保证导航上的数字和列表同源。
  const [caseCount, setCaseCount] = React.useState(0)
  const [datasetCount, setDatasetCount] = React.useState(0)
  const [runCount, setRunCount] = React.useState(0)
  const [recentRuns, setRecentRuns] = React.useState<ShellRecentRun[]>([])
  // 侧栏「最近运行」→ 运行中心的定位目标；每次点击都新建对象。
  const [runFocus, setRunFocus] = React.useState<{ runId?: string } | null>(null)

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

  const navigate = React.useCallback((next: View) => setView(next), [])
  const openSettings = React.useCallback(() => setSettingsOpen(true), [])
  const openCatalog = React.useCallback(() => setView("catalog"), [])
  // 数据页的绑定引用直接落到用例页的 nodeid 定位。
  const openCases = React.useCallback(
    (target: { caseId: string; scopeId?: string }) => {
    setCaseFocus({ ...target })
    setView("cases")
    },
    []
  )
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
            data-view={view}
          >
            <AppTitlebar
              aiOpen={false}
              runsActive={view === "runs"}
              onOpenRuns={() => openRuns()}
            />

            <div className="relative flex min-h-0 flex-1 bg-muted/40">
              <AppSidebar
                view={view}
                caseCount={caseCount}
                datasetCount={datasetCount}
                runCount={runCount}
                recentRuns={recentRuns}
                onNavigate={navigate}
                onOpenRun={(runId) => openRuns(runId)}
                onOpenRuns={() => openRuns()}
                onOpenSettings={openSettings}
              />

              <SidebarInset className="min-h-0 overflow-hidden bg-muted/40">
                <div
                  className={
                    view === "structure"
                      ? "flex min-h-0 flex-1"
                      : "hidden"
                  }
                >
                  <StructurePage active={view === "structure"} />
                </div>

                <div
                  className={
                    view === "cases"
                      ? "flex min-h-0 flex-1"
                      : "hidden"
                  }
                >
                  <V5CasesPage
                    active={view === "cases"}
                    focus={caseFocus}
                    onCountChange={setCaseCount}
                    onOpenRun={openRuns}
                    onOpenCatalog={openCatalog}
                    onOpenStructure={() => setView("structure")}
                  />
                </div>

                <div
                  className={
                    view === "catalog"
                      ? "flex min-h-0 flex-1"
                      : "hidden"
                  }
                >
                  <V5DataPage
                    active={view === "catalog"}
                    onCountChange={setDatasetCount}
                    onOpenCase={(caseId, targetScopeId) =>
                      openCases({ caseId, scopeId: targetScopeId })
                    }
                    onOpenCases={() => {
                      setCaseFocus(null)
                      setView("cases")
                    }}
                    onOpenStructure={() => setView("structure")}
                  />
                </div>

                <div
                  className={
                    view === "runs"
                      ? "flex min-h-0 flex-1"
                      : "hidden"
                  }
                >
                  <V5RunCenterPage
                    active={view === "runs"}
                    focus={runFocus}
                    onCountChange={setRunCount}
                    onRecentRunsChange={setRecentRuns}
                    onOpenStructure={() => setView("structure")}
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
