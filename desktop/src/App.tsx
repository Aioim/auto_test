import * as React from "react"
import { toast as sonnerToast } from "sonner"

import CaseManagementPage from "@/features/cases/case-management-page"
import DataCatalogPage from "@/features/catalog/catalog-page"
import type { DataSourceFilter } from "@/features/catalog/types"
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

const AI_PANEL_ID: Record<View, string> = {
  cases: "case-ai-panel",
  catalog: "catalog-ai-panel",
}

/**
 * 应用外壳。
 *
 * 标题栏、左侧导航只在这里渲染一次：切换页面只切换内容区，
 * 外壳的布局与文案保持不变。页面自身只负责内容、弹层与快捷键。
 */
export default function App() {
  // 默认进入测试数据页；用例管理页常驻挂载，返回时筛选与详情都还在。
  const [view, setView] = React.useState<View>("catalog")
  const [aiOpen, setAiOpen] = React.useState(false)
  const [settingsOpen, setSettingsOpen] = React.useState(false)
  const [catalogEnv, setCatalogEnv] = React.useState<DataSourceFilter>("beta")
  // 用例页 → 数据页的定位目标：`file#group`。
  const [catalogFocus, setCatalogFocus] = React.useState<{
    file: string
    group: string
  } | null>(null)

  // 侧栏计数与最近运行由页面回填，保证导航上的数字和列表同源。
  const [caseCount, setCaseCount] = React.useState(0)
  const [datasetCount, setDatasetCount] = React.useState(0)
  const [recentRuns, setRecentRuns] = React.useState<ShellRecentRun[]>([])

  const notify = React.useCallback((message: string, kind?: "warn") => {
    if (kind === "warn") sonnerToast.warning(message)
    else sonnerToast.success(message)
  }, [])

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
              aiPanelId={AI_PANEL_ID[view]}
              aiOpen={aiOpen}
              onToggleAi={() => setAiOpen((open) => !open)}
              onRepo={() => notify("项目：auto_test · 本地 Git 仓库")}
              onNotify={() => notify("通知：3 条 · 1 条校验异常待处理")}
            />

            <div className="relative flex min-h-0 flex-1">
              <AppSidebar
                view={view}
                caseCount={caseCount}
                datasetCount={datasetCount}
                recentRuns={recentRuns}
                onNavigate={navigate}
                onOpenSettings={openSettings}
                onAction={notify}
              />

              <SidebarInset className="min-h-0 overflow-hidden bg-muted/40">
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
                    onRecentRunsChange={setRecentRuns}
                    onOpenCatalog={openCatalog}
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
                    focus={catalogFocus}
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
