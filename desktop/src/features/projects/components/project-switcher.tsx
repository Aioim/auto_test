/**
 * 标题栏项目下拉。
 *
 * 列表与当前项目由 App 传入（sidecar 状态文件只在一个地方读取），这里只负责
 * 展示、切换与「添加项目」入口。打开项目的逻辑在 App，避免出现第二套打开路径。
 */

import { CheckIcon, ChevronDownIcon, FolderIcon, PlusIcon, Settings2Icon } from "lucide-react"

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
  /** 切换 / 重新打开某个项目。 */
  onSelectProject: (path: string, name: string) => void
  /** 打开「添加项目」对话框。 */
  onAddProject: () => void
  /** 打开项目配置页。 */
  onOpenProjects: () => void
}

export function ProjectSwitcher({
  recent,
  current,
  onSelectProject,
  onAddProject,
  onOpenProjects,
}: ProjectSwitcherProps) {
  const active = recent.find((item) => item.path === current) ?? null
  const label = active?.name ?? current ?? "选择项目"

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          title="切换项目或添加项目"
          aria-label="切换项目或添加项目"
          className="inline-flex h-6 min-w-0 items-center gap-1.5 rounded-md px-1.5 text-[13px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
        >
          <FolderIcon className="size-3.5 shrink-0" aria-hidden="true" />
          <span className="max-w-[160px] truncate">{label}</span>
          <ChevronDownIcon className="size-3 shrink-0 text-muted-foreground/60" aria-hidden="true" />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-80">
        <DropdownMenuLabel>
          最近项目<span className="ml-1 tabular-nums">{recent.length}</span>
        </DropdownMenuLabel>

        {recent.map((item) => {
          const isActive = item.path === current
          return (
            <DropdownMenuItem
              key={item.path}
              aria-current={isActive ? "true" : undefined}
              onSelect={() => onSelectProject(item.path, item.name)}
              className="gap-2"
            >
              <FolderIcon className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
              <span className="min-w-0 flex-1">
                <span className="block truncate">{item.name}</span>
                <span className="block truncate font-mono text-[10px] text-muted-foreground">
                  {item.path}
                </span>
              </span>
              {isActive ? <CheckIcon className="size-3.5 shrink-0" aria-label="当前项目" /> : null}
            </DropdownMenuItem>
          )
        })}

        {recent.length === 0 ? (
          <p className="px-1.5 py-1.5 text-xs text-muted-foreground">还没有项目，先添加一个。</p>
        ) : null}

        <DropdownMenuSeparator />

        <DropdownMenuItem onSelect={onAddProject} className="gap-2">
          <PlusIcon className="size-3.5 shrink-0" aria-hidden="true" />
          添加项目…
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={onOpenProjects} className="gap-2">
          <Settings2Icon className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
          项目设置
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
