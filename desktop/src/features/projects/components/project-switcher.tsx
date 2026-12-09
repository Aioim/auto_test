import * as React from "react"
import {
  CheckIcon,
  ChevronDownIcon,
  FolderIcon,
  PlusIcon,
  Settings2Icon,
} from "lucide-react"
import { toast as sonnerToast } from "sonner"

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"

import {
  activeProjectOf,
  createProjectWithPaths,
  setActiveProject,
  useProjectDocument,
} from "../lib/project-store"
import type { FieldErrors } from "../types"
import {
  ProjectFormDialog,
  type ProjectFormSubmission,
} from "./project-form-dialog"

export type ProjectSwitcherProps = {
  /** 打开项目配置页。 */
  onOpenProjects: () => void
}

/**
 * 标题栏项目下拉。
 *
 * 项目切换与「添加项目」都在这里完成：添加后自动成为当前项目，并直接进入
 * 项目配置页，用户不需要再找“管理项目配置”。
 */
export function ProjectSwitcher({ onOpenProjects }: ProjectSwitcherProps) {
  const projectDocument = useProjectDocument()
  const active = activeProjectOf(projectDocument)
  const [menuOpen, setMenuOpen] = React.useState(false)
  const [creating, setCreating] = React.useState(false)

  const openCreate = React.useCallback(() => {
    setMenuOpen(false)
    // 等菜单的焦点归还流程结束再开 Dialog，避免两个浮层抢焦点。
    window.setTimeout(() => setCreating(true), 0)
  }, [])

  const submitProject = (
    submission: ProjectFormSubmission
  ): FieldErrors | null => {
    const result = createProjectWithPaths(submission.project, submission.paths)
    if (!result.ok) return result.errors
    sonnerToast.success(
      `已创建项目「${result.value.project.name}」，正在打开项目配置`
    )
    // 创建后直接进入配置页，用户不用再找“管理项目配置”。
    onOpenProjects()
    return null
  }

  return (
    <>
      <DropdownMenu open={menuOpen} onOpenChange={setMenuOpen}>
        <DropdownMenuTrigger asChild>
          <button
            type="button"
            title="切换项目或添加项目"
            aria-label="切换项目或添加项目"
            className="inline-flex h-6 min-w-0 items-center gap-1.5 rounded-md px-1.5 text-[13px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <FolderIcon className="size-3.5 shrink-0" aria-hidden="true" />
            <span className="max-w-[160px] truncate">
              {active?.name ?? "选择项目"}
            </span>
            <ChevronDownIcon
              className="size-3 shrink-0 text-muted-foreground/60"
              aria-hidden="true"
            />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="w-72">
          <DropdownMenuLabel>
            项目
            <span className="ml-1 tabular-nums">
              {projectDocument.projects.length}
            </span>
          </DropdownMenuLabel>

          {projectDocument.projects.map((project) => {
            const isActive = project.id === active?.id
            return (
              <DropdownMenuItem
                key={project.id}
                aria-current={isActive ? "true" : undefined}
                onSelect={() => {
                  const result = setActiveProject(project.id)
                  if (!result.ok) {
                    sonnerToast.warning(
                      Object.values(result.errors)[0] ?? "切换项目失败"
                    )
                  }
                }}
                className="gap-2"
              >
                <FolderIcon
                  className="size-3.5 shrink-0 text-muted-foreground"
                  aria-hidden="true"
                />
                <span className="min-w-0 flex-1">
                  <span className="block truncate">{project.name}</span>
                  <span className="block truncate font-mono text-[10px] text-muted-foreground">
                    {project.rootPath || "."}
                  </span>
                </span>
                {isActive ? (
                  <CheckIcon
                    className="size-3.5 shrink-0 text-foreground"
                    aria-label="当前项目"
                  />
                ) : null}
              </DropdownMenuItem>
            )
          })}

          {projectDocument.projects.length === 0 ? (
            <p className="px-1.5 py-1.5 text-xs text-muted-foreground">
              还没有项目，先添加一个。
            </p>
          ) : null}

          <DropdownMenuSeparator />

          <DropdownMenuItem onSelect={openCreate} className="gap-2">
            <PlusIcon className="size-3.5 shrink-0" aria-hidden="true" />
            添加项目
          </DropdownMenuItem>
          <DropdownMenuItem
            onSelect={() => {
              setMenuOpen(false)
              onOpenProjects()
            }}
            className="gap-2"
          >
            <Settings2Icon
              className="size-3.5 shrink-0 text-muted-foreground"
              aria-hidden="true"
            />
            管理项目配置
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>

      {creating ? (
        <ProjectFormDialog
          open
          project={null}
          onOpenChange={(open) => {
            if (!open) setCreating(false)
          }}
          onSubmit={submitProject}
        />
      ) : null}
    </>
  )
}
