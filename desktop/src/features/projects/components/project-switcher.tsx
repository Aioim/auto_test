/**
 * 侧栏顶部项目切换：当前项目是入口，菜单向右展开。
 *
 * 列表与当前项目由 App 传入（sidecar 状态文件只在一个地方读取），这里只负责
 * 展示、切换与「添加项目」入口。打开项目的逻辑在 App，避免出现第二套打开路径。
 */

import {
  BriefcaseIcon,
  CheckIcon,
  ChevronsUpDownIcon,
  FolderIcon,
  PlusIcon,
} from "lucide-react"

import { cn } from "cn"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import type { RecentProject } from "@/features/workspace/client"

export type ProjectSwitcherProps = {
  recent: RecentProject[]
  current: string | null
  /** 侧栏收起后只保留项目图标，名称放进无障碍标签与悬停提示。 */
  collapsed?: boolean
  /** 切换 / 重新打开某个项目。 */
  onSelectProject: (path: string, name: string) => void
  /** 打开「添加项目」对话框。 */
  onAddProject: () => void
}

export function ProjectSwitcher({
  recent,
  current,
  collapsed = false,
  onSelectProject,
  onAddProject,
}: ProjectSwitcherProps) {
  const active = recent.find((item) => item.path === current) ?? null
  const label = active?.name ?? current ?? "选择项目"
  const subtitle = current ? "本地项目" : "尚未选择项目"

  const icon = (
    <span
      className={cn(
        "grid shrink-0 place-items-center bg-foreground text-background shadow-sm",
        collapsed
          ? "size-8 rounded-[9px]"
          : "size-10 rounded-[11px]"
      )}
      aria-hidden="true"
    >
      <BriefcaseIcon
        className={collapsed ? "size-4" : "size-[18px]"}
      />
    </span>
  )

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        {collapsed ? (
          <button
            type="button"
            title={`切换项目（当前：${label}）`}
            aria-label={`切换项目（当前：${label}）`}
            className="mx-auto grid size-9 place-items-center rounded-xl transition-colors hover:bg-muted/70 focus-visible:ring-2 focus-visible:ring-ring/40 focus-visible:outline-none"
          >
            {icon}
          </button>
        ) : (
          <button
            type="button"
            title="切换项目"
            aria-label="切换项目"
            className="group flex w-full min-w-0 items-center gap-2.5 rounded-xl px-2 py-2 text-left transition-colors hover:bg-muted/70 focus-visible:ring-2 focus-visible:ring-ring/40 focus-visible:outline-none"
          >
            {icon}
            <span className="min-w-0 flex-1">
              <span className="block truncate text-[15px] leading-5 font-semibold tracking-tight">
                {label}
              </span>
              <span className="mt-0.5 block truncate text-[11px] leading-4 text-muted-foreground">
                {subtitle}
              </span>
            </span>
            <ChevronsUpDownIcon
              className="size-4 shrink-0 text-muted-foreground/60 transition-colors group-hover:text-foreground"
              aria-hidden="true"
            />
          </button>
        )}
      </DropdownMenuTrigger>
      <DropdownMenuContent
        side="right"
        align="start"
        sideOffset={10}
        className="w-[320px] rounded-2xl p-2 shadow-xl ring-1 ring-foreground/10"
      >
        <DropdownMenuLabel className="px-2 pt-2 pb-1.5 text-xs font-semibold tracking-wide text-muted-foreground">
          项目
        </DropdownMenuLabel>

        {recent.map((item) => {
          const isActive = item.path === current
          return (
            <DropdownMenuItem
              key={item.path}
              aria-current={isActive ? "true" : undefined}
              onSelect={() => onSelectProject(item.path, item.name)}
              className="gap-3 rounded-xl px-2 py-2.5 focus:bg-muted"
            >
              <span
                className={cn(
                  "grid size-8 shrink-0 place-items-center rounded-lg border bg-background text-muted-foreground shadow-[0_1px_2px_rgba(0,0,0,0.04)]",
                  isActive
                    ? "border-foreground/20 text-foreground"
                    : "border-border"
                )}
                aria-hidden="true"
              >
                <FolderIcon className="size-4" />
              </span>
              <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                <span className="truncate text-[13px] leading-4 font-medium text-foreground">
                  {item.name}
                </span>
                <span className="truncate font-mono text-[10px] leading-4 text-muted-foreground">
                  {item.path}
                </span>
              </span>
              {isActive ? (
                <CheckIcon
                  className="size-4 shrink-0 text-foreground"
                  aria-label="当前项目"
                />
              ) : null}
            </DropdownMenuItem>
          )
        })}

        {recent.length === 0 ? (
          <p className="px-2 py-2 text-xs text-muted-foreground">
            还没有项目，先添加一个。
          </p>
        ) : null}

        <DropdownMenuSeparator className="my-1.5 bg-border" />

        <DropdownMenuItem
          onSelect={onAddProject}
          className="gap-3 rounded-xl px-2 py-2 focus:bg-muted"
        >
          <span
            className="grid size-8 shrink-0 place-items-center rounded-lg border border-border bg-background text-muted-foreground shadow-[0_1px_2px_rgba(0,0,0,0.04)]"
            aria-hidden="true"
          >
            <PlusIcon className="size-4" />
          </span>
          <span className="text-[13px] font-medium">添加项目</span>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
