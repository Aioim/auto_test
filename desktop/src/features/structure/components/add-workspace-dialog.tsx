/**
 * Add a workspace by picking or typing an existing directory, or create a new
 * minimal pytest project and add it in one step.
 *
 * The dialog itself never scans or reads project code; the host performs the
 * read-only static scan after the user confirms.
 */

import * as React from "react"
import {
  FolderOpenIcon,
  FolderPlusIcon,
  LoaderCircleIcon,
  PlusIcon,
} from "lucide-react"
import { cn } from "cn"

import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { pickDirectory } from "@/lib/pick-directory"

import type { ProjectInitRequest } from "../client"

export type AddWorkspaceMode = "open" | "create"

export type AddWorkspaceDialogProps = {
  open: boolean
  initialMode?: AddWorkspaceMode
  onOpenChange: (open: boolean) => void
  onAdd: (path: string) => Promise<void>
  onCreate: (request: ProjectInitRequest) => Promise<void>
}

export function AddWorkspaceDialog({
  open,
  initialMode = "open",
  onOpenChange,
  onAdd,
  onCreate,
}: AddWorkspaceDialogProps) {
  const [mode, setMode] = React.useState<AddWorkspaceMode>(initialMode)
  const [path, setPath] = React.useState("")
  const [parentDir, setParentDir] = React.useState("")
  const [name, setName] = React.useState("")
  const [gitInit, setGitInit] = React.useState(false)
  const [busy, setBusy] = React.useState(false)
  const [error, setError] = React.useState<string | null>(null)

  const switchMode = React.useCallback(
    (next: AddWorkspaceMode) => {
      if (busy || next === mode) return
      setMode(next)
      setError(null)
    },
    [busy, mode]
  )

  const browseWorkspace = React.useCallback(async () => {
    const selected = await pickDirectory({ title: "选择工作区目录" })
    if (selected) {
      setPath(selected)
      setError(null)
    }
  }, [])

  const browseParent = React.useCallback(async () => {
    const selected = await pickDirectory({ title: "选择父目录" })
    if (selected) {
      setParentDir(selected)
      setError(null)
    }
  }, [])

  const submitOpen = React.useCallback(async () => {
    const value = path.trim()
    if (!value || busy) return
    setBusy(true)
    setError(null)
    try {
      await onAdd(value)
      setPath("")
      onOpenChange(false)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "添加工作区失败")
    } finally {
      setBusy(false)
    }
  }, [busy, onAdd, onOpenChange, path])

  const submitCreate = React.useCallback(async () => {
    const parent = parentDir.trim()
    const projectName = name.trim()
    if (!parent || !projectName || busy) return
    setBusy(true)
    setError(null)
    try {
      await onCreate({
        parentDir: parent,
        name: projectName,
        template: "pytest-basic",
        gitInit,
      })
      setParentDir("")
      setName("")
      setGitInit(false)
      onOpenChange(false)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "新建测试项目失败")
    } finally {
      setBusy(false)
    }
  }, [busy, gitInit, name, onOpenChange, onCreate, parentDir])

  const submit = React.useCallback(() => {
    if (mode === "create") {
      void submitCreate()
    } else {
      void submitOpen()
    }
  }, [mode, submitCreate, submitOpen])

  const canSubmit =
    mode === "create"
      ? parentDir.trim().length > 0 && name.trim().length > 0
      : path.trim().length > 0

  return (
    <Dialog open={open} onOpenChange={(next) => !busy && onOpenChange(next)}>
      <DialogContent className="sm:max-w-[540px]">
        <DialogHeader>
          <DialogTitle>
            {mode === "create" ? "新建测试项目" : "添加工作区"}
          </DialogTitle>
          <DialogDescription>
            {mode === "create"
              ? "在所选父目录下创建一个最小 pytest 测试项目，创建完成后自动扫描并设为当前工作区。只写入模板文件，不安装依赖、不运行项目代码。"
              : "只需选择或输入一个目录。宿主会只读扫描清单、构建配置和测试框架配置，不会运行项目代码、安装依赖或自动执行测试。"}
          </DialogDescription>
        </DialogHeader>

        <div className="mb-1 grid grid-cols-2 gap-1 rounded-lg bg-muted p-1">
          <button
            type="button"
            onClick={() => switchMode("open")}
            disabled={busy}
            className={cn(
              "flex items-center justify-center gap-1.5 rounded-md px-2 py-1.5 text-xs font-medium transition-colors",
              mode === "open"
                ? "bg-background text-foreground shadow-sm"
                : "text-muted-foreground hover:text-foreground"
            )}
          >
            <FolderOpenIcon className="size-3.5" />
            打开已有目录
          </button>
          <button
            type="button"
            onClick={() => switchMode("create")}
            disabled={busy}
            className={cn(
              "flex items-center justify-center gap-1.5 rounded-md px-2 py-1.5 text-xs font-medium transition-colors",
              mode === "create"
                ? "bg-background text-foreground shadow-sm"
                : "text-muted-foreground hover:text-foreground"
            )}
          >
            <FolderPlusIcon className="size-3.5" />
            新建测试项目
          </button>
        </div>

        {mode === "open" ? (
          <div className="flex flex-col gap-2">
            <label
              htmlFor="v5-workspace-path"
              className="text-xs font-medium text-foreground"
            >
              工作区目录
            </label>
            <div className="flex items-center gap-2">
              <Input
                id="v5-workspace-path"
                value={path}
                onChange={(event) => {
                  setPath(event.target.value)
                  setError(null)
                }}
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault()
                    void submit()
                  }
                }}
                placeholder="E:/code/project 或 /home/me/project"
                disabled={busy}
                className="h-8 min-w-0 flex-1"
              />
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void browseWorkspace()}
                disabled={busy}
                title="浏览目录"
              >
                <FolderOpenIcon />
                浏览
              </Button>
            </div>
            <p className="m-0 text-[11px] leading-relaxed text-muted-foreground">
              如果所选目录位于已有工作区内，会被归一化到该工作区；工作区根不能重叠。
              旧的引擎绑定与项目配置文件不会被读取。
            </p>
          </div>
        ) : (
          <div className="flex flex-col gap-2">
            <label
              htmlFor="v5-project-parent"
              className="text-xs font-medium text-foreground"
            >
              父目录
            </label>
            <div className="flex items-center gap-2">
              <Input
                id="v5-project-parent"
                value={parentDir}
                onChange={(event) => {
                  setParentDir(event.target.value)
                  setError(null)
                }}
                placeholder="E:/code 或 /home/me/code"
                disabled={busy}
                className="h-8 min-w-0 flex-1"
              />
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void browseParent()}
                disabled={busy}
                title="浏览父目录"
              >
                <FolderOpenIcon />
                浏览
              </Button>
            </div>

            <label
              htmlFor="v5-project-name"
              className="mt-1 text-xs font-medium text-foreground"
            >
              项目名称
            </label>
            <Input
              id="v5-project-name"
              value={name}
              onChange={(event) => {
                setName(event.target.value)
                setError(null)
              }}
              onKeyDown={(event) => {
                if (event.key === "Enter") {
                  event.preventDefault()
                  void submit()
                }
              }}
              placeholder="my-autotest-project"
              disabled={busy}
              className="h-8"
            />

            <label className="mt-1 flex items-center gap-2 text-xs text-foreground">
              <input
                type="checkbox"
                checked={gitInit}
                onChange={(event) => setGitInit(event.target.checked)}
                disabled={busy}
                className="size-3.5 accent-foreground"
              />
              初始化 Git 仓库
            </label>

            <p className="m-0 text-[11px] leading-relaxed text-muted-foreground">
              将创建最小 pytest 工程（pytest.ini、tests/ 示例与 test_data/
              示例数据）。目标目录必须不存在或为空目录。
            </p>
          </div>
        )}

        {error ? (
          <p className="m-0 mt-2 rounded-md border border-destructive/30 bg-destructive/10 px-2.5 py-2 text-xs text-destructive">
            {error}
          </p>
        ) : null}

        <DialogFooter>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => onOpenChange(false)}
            disabled={busy}
          >
            取消
          </Button>
          <Button size="sm" onClick={() => void submit()} disabled={busy || !canSubmit}>
            {busy ? (
              <LoaderCircleIcon className="animate-spin" />
            ) : mode === "create" ? (
              <FolderPlusIcon />
            ) : (
              <PlusIcon />
            )}
            {busy
              ? mode === "create"
                ? "正在创建…"
                : "正在扫描…"
              : mode === "create"
                ? "创建并扫描"
                : "添加并扫描"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
