import * as React from "react"
import { cn } from "cn"
import {
  ActivityIcon,
  DatabaseIcon,
  FlaskConicalIcon,
  FolderCogIcon,
  PanelLeftCloseIcon,
  PanelLeftOpenIcon,
  PlayIcon,
  Settings2Icon,
} from "lucide-react"

import { Sidebar, useSidebar } from "@/components/ui/sidebar"
import { ProjectSwitcher } from "@/features/projects/components/project-switcher"
import type { RecentProject } from "@/features/workspace/client"

/** 左侧导航可切换的页面。 */
export type ShellView = "cases" | "catalog" | "projects" | "runs"

export type ShellRecentRun = {
  id: string
  title: string
  meta: string
  tone: "ok" | "bad" | "run"
}

type NavItem = {
  id: string
  label: string
  icon: React.ElementType
  active?: boolean
  count?: number
  dot?: boolean
  onSelect: () => void
}

function NavLabel({ children }: { children: React.ReactNode }) {
  return (
    <div className="px-2.5 pt-3.5 pb-1 text-xs leading-none font-semibold tracking-widest text-muted-foreground/60">
      {children}
    </div>
  )
}

/** 收起后的窄条里只留图标：用 title 承担悬停提示，label / 计数移到 title 里。 */
function NavIconRow({ item }: { item: NavItem }) {
  const Icon = item.icon
  const hint =
    typeof item.count === "number"
      ? `${item.label}（${item.count}）`
      : item.label

  return (
    <button
      type="button"
      onClick={item.onSelect}
      aria-current={item.active ? "page" : undefined}
      aria-label={hint}
      title={hint}
      className={cn(
        "relative mx-auto grid size-9 place-items-center rounded-md text-muted-foreground transition-colors focus-visible:ring-2 focus-visible:ring-ring/40 focus-visible:outline-none",
        item.active
          ? "bg-muted text-foreground shadow-[inset_0_0_0_1px_var(--border)]"
          : "hover:bg-muted/70 hover:text-foreground"
      )}
    >
      <Icon
        className={cn(
          "size-4 shrink-0",
          item.active ? "text-foreground" : "text-muted-foreground/80"
        )}
        aria-hidden="true"
      />
      {item.dot ? (
        <span
          className="absolute top-1.5 right-1.5 size-1.5 rounded-full bg-warning shadow-[0_0_0_2px_var(--background)]"
          aria-hidden="true"
        />
      ) : null}
    </button>
  )
}

function NavRow({ item }: { item: NavItem }) {
  const Icon = item.icon
  return (
    <button
      type="button"
      onClick={item.onSelect}
      aria-current={item.active ? "page" : undefined}
      className={cn(
        "flex h-[34px] w-full items-center gap-2 rounded-md px-2 text-left text-[13px] text-muted-foreground transition-colors",
        item.active
          ? "bg-muted font-medium text-foreground shadow-[inset_0_0_0_1px_var(--border)]"
          : "hover:bg-muted/70 hover:text-foreground"
      )}
    >
      <Icon
        className={cn(
          "size-4 shrink-0",
          item.active ? "text-foreground" : "text-muted-foreground/80"
        )}
        aria-hidden="true"
      />
      <span className="truncate">{item.label}</span>
      {typeof item.count === "number" ? (
        <span
          className={cn(
            "ml-auto inline-flex h-[18px] min-w-[19px] items-center justify-center rounded-full px-1.5 text-xs tabular-nums",
            item.active
              ? "bg-foreground text-background"
              : "bg-muted text-muted-foreground"
          )}
        >
          {item.count}
        </span>
      ) : null}
      {item.dot ? (
        <span className="ml-auto size-1.5 rounded-full bg-warning shadow-[0_0_0_3px_var(--warning-soft)]" />
      ) : null}
    </button>
  )
}

const RECENT_DOT = {
  ok: "bg-emerald-500",
  bad: "bg-red-500",
  run: "bg-blue-500 ring-3 ring-info-soft",
} as const

export type AppSidebarProps = {
  view: ShellView
  caseCount: number
  datasetCount: number
  projectCount: number
  runCount: number
  recentRuns: ShellRecentRun[]
  /** 项目切换：列表与当前项目由 App 统一提供。 */
  projects: RecentProject[]
  currentProject: string | null
  /** 当前页面的仓库状态（Git 快照 + 索引来源），由页面填充，停在侧栏底部。 */
  status?: React.ReactNode
  onSelectProject: (path: string, name: string) => void
  onAddProject: () => void
  onNavigate: (view: ShellView) => void
  onOpenRun: (runId: string) => void
  onOpenRuns: () => void
  onOpenSettings: () => void
  /** 诊断：走 sidecar 的 `project.validate`，把真实检查结果回给用户。 */
  onDiagnose: () => void
}

/**
 * 全局左侧导航。
 *
 * 各页面共用同一份导航结构，切换页面只改 active 状态，不重建侧栏；
 * 结构、图标、计数位置、最近运行区都以用例管理页为基准。
 */
export function AppSidebar({
  view,
  caseCount,
  datasetCount,
  projectCount,
  runCount,
  recentRuns,
  projects,
  currentProject,
  status,
  onSelectProject,
  onAddProject,
  onNavigate,
  onOpenRun,
  onOpenRuns,
  onOpenSettings,
  onDiagnose,
}: AppSidebarProps) {
  const { state, toggleSidebar } = useSidebar()
  const collapsed = state === "collapsed"

  const workspace: NavItem[] = [
    {
      id: "cases",
      label: "用例管理",
      icon: FlaskConicalIcon,
      active: view === "cases",
      count: caseCount,
      onSelect: () => onNavigate("cases"),
    },
    {
      id: "catalog",
      label: "测试数据",
      icon: DatabaseIcon,
      active: view === "catalog",
      count: datasetCount,
      onSelect: () => onNavigate("catalog"),
    },
    {
      id: "projects",
      label: "项目配置",
      icon: FolderCogIcon,
      active: view === "projects",
      count: projectCount,
      onSelect: () => onNavigate("projects"),
    },
  ]

  const execution: NavItem[] = [
    {
      id: "runs",
      label: "运行中心",
      icon: PlayIcon,
      active: view === "runs",
      count: runCount,
      onSelect: () => onNavigate("runs"),
    },
  ]

  const system: NavItem[] = [
    {
      id: "settings",
      label: "设置",
      icon: Settings2Icon,
      onSelect: onOpenSettings,
    },
    {
      id: "diagnose",
      label: "诊断",
      icon: ActivityIcon,
      onSelect: onDiagnose,
    },
  ]

  const groups = [
    { id: "workspace", label: "工作区", items: workspace },
    { id: "execution", label: "执行", items: execution },
    { id: "system", label: "系统", items: system },
  ]

  return (
    <Sidebar
      collapsible="icon"
      className="absolute inset-y-0 left-0 h-full"
    >
      {/* 收起态不加水平内边距：48px 导轨减去容器左侧 4px 留白与卡片 2px 边框后只剩 42px，
       * 再扣掉 px-1 就只剩 34px，而图标按钮是 36px（size-9），会被
       * overflow-x-hidden 裁掉右侧 2px（选中态的圆角与 1px 内描边被切平），
       * 且 mx-auto 在“子项宽于容器”时失效、按钮贴左边。
       * 留白交给容器内边距，内容区直接吃满 42px，按钮居中后左右各留 3px。
       * 桌面端顶部两种状态都只留 3px：收起态首个图标的 36px 选中态因此与上 / 左
       * / 右三边等距；展开态「工作区」标签的视觉中心也正好与页面标题中心对齐。
       * 移动端走 Sheet，没有页面标题可对齐，保留原来的 10px 呼吸感。 */}
      <div
        className={cn(
          "flex h-full min-h-0 flex-col pt-2.5 pb-2.5 md:pt-[3px]",
          collapsed ? "px-0" : "px-2.5"
        )}
      >
        {/* 项目切换放在导航之上：先确定在哪个项目里工作，再进入各工具区。 */}
        <div className="flex-none pb-1.5">
          <ProjectSwitcher
            recent={projects}
            current={currentProject}
            collapsed={collapsed}
            onSelectProject={onSelectProject}
            onAddProject={onAddProject}
          />
        </div>

        {/* 只要求能滚、不显示滚动条：导航项比内容区矮时用滚轮继续翻，
            但左侧导航不放滑块（与内容区面板的滚动条是两回事）。 */}
        <div className="no-scrollbar min-h-0 flex-1 overflow-x-hidden overflow-y-auto">
          <nav
            aria-label="主导航"
            className={cn(collapsed && "flex flex-col gap-0.5")}
          >
            {groups.map((group, index) => (
              <React.Fragment key={group.id}>
                {collapsed ? (
                  index > 0 ? (
                    <div
                      className="mx-auto my-1 h-px w-6 bg-border"
                      aria-hidden="true"
                    />
                  ) : null
                ) : (
                  <NavLabel>{group.label}</NavLabel>
                )}
                {group.items.map((item) =>
                  collapsed ? (
                    <NavIconRow key={item.id} item={item} />
                  ) : (
                    <NavRow key={item.id} item={item} />
                  )
                )}
              </React.Fragment>
            ))}
          </nav>

          {collapsed ? null : (
            <div className="mt-3.5 border-t border-border pt-2.5">
              <div className="flex h-5 items-center px-2.5 text-xs font-semibold tracking-widest text-muted-foreground/60">
                最近运行
                <button
                  type="button"
                  onClick={onOpenRuns}
                  className="ml-auto text-xs font-normal tracking-normal text-muted-foreground/80 hover:text-foreground"
                >
                  全部
                </button>
              </div>
              {recentRuns.map((entry) => (
                <button
                  key={entry.id}
                  type="button"
                  onClick={() => onOpenRun(entry.id)}
                  className="flex w-full items-start gap-1.5 rounded-md px-2 py-1.5 text-left transition-colors hover:bg-muted/70"
                >
                  <span
                    className={cn(
                      "mt-1 size-1.5 shrink-0 rounded-full",
                      RECENT_DOT[entry.tone]
                    )}
                    aria-hidden="true"
                  />
                  <span className="flex min-w-0 flex-col gap-0.5">
                    <b className="truncate text-xs font-medium text-foreground/80">
                      {entry.title}
                    </b>
                    <span className="truncate text-xs text-muted-foreground/75">
                      {entry.meta}
                    </span>
                  </span>
                </button>
              ))}
            </div>
          )}
        </div>

        {/* 仓库状态：Git 快照与索引来源从页头搬到这里，页头只留标题与工具栏。
         * 收起状态下没有横向空间，与“最近运行”一样整体隐藏。 */}
        {collapsed || !status ? null : (
          <div className="mt-3 flex-none border-t border-border pt-2">
            <div className="flex h-5 items-center px-2.5 text-xs font-semibold tracking-widest text-muted-foreground/60">
              仓库
              <span className="ml-auto text-xs font-normal tracking-normal text-muted-foreground/50">
                实时
              </span>
            </div>
            <div className="flex flex-col gap-1.5 pb-0.5">{status}</div>
          </div>
        )}

        <div
          className={cn(
            "mt-auto flex-none pt-2",
            collapsed || !status ? "border-t border-border" : null
          )}
        >
          <button
            type="button"
            onClick={toggleSidebar}
            aria-label={collapsed ? "展开导航" : "收起导航"}
            title={`${collapsed ? "展开导航" : "收起导航"} (Ctrl+B)`}
            className={cn(
              "flex h-8 items-center gap-2 rounded-md text-[13px] text-muted-foreground transition-colors hover:bg-muted/70 hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/40 focus-visible:outline-none",
              collapsed
                ? "mx-auto w-9 justify-center px-0"
                : "w-full px-2 text-left"
            )}
          >
            {collapsed ? (
              <PanelLeftOpenIcon className="size-4 shrink-0" aria-hidden="true" />
            ) : (
              <PanelLeftCloseIcon
                className="size-4 shrink-0"
                aria-hidden="true"
              />
            )}
            {collapsed ? null : <span className="truncate">收起导航</span>}
            {collapsed ? null : (
              <kbd className="ml-auto rounded border border-border bg-background px-1 text-xs text-muted-foreground/70">
                Ctrl B
              </kbd>
            )}
          </button>
        </div>
      </div>
    </Sidebar>
  )
}
