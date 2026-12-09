import * as React from "react"
import { FolderPlusIcon, Loader2Icon, SparklesIcon } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"

import {
  discoverProjectPaths,
  hasDiscoveryChannel,
} from "../lib/path-inspection"
import {
  DESCRIPTION_MAX,
  PATH_KINDS,
  PATH_KIND_LABEL,
  PROJECT_NAME_MAX,
} from "../types"
import type {
  FieldErrors,
  PathKind,
  Project,
  ProjectDraft,
  ProjectPathDraft,
} from "../types"
import { FormField } from "./form-field"
import { PathKindIcon } from "./kind-icon"

/** 创建 / 编辑项目时提交给仓库的完整数据。 */
export interface ProjectFormSubmission {
  project: ProjectDraft
  /** 仅创建时生效；编辑项目不会改动已有路径。 */
  paths: ProjectPathDraft[]
}

export type ProjectFormDialogProps = {
  open: boolean
  /** 传项目表示编辑，不传表示新建。 */
  project?: Project | null
  onOpenChange: (open: boolean) => void
  /** 返回 null 表示保存成功；返回字段错误表示保留弹窗。 */
  onSubmit: (submission: ProjectFormSubmission) => FieldErrors | null
}

type InitialPaths = Record<PathKind, { name: string; path: string }>

function emptyInitialPaths(): InitialPaths {
  return {
    code: { name: "", path: "" },
    testData: { name: "", path: "" },
    testCase: { name: "", path: "" },
  }
}

const PATH_PLACEHOLDER: Record<PathKind, string> = {
  code: "engine/src",
  testData: "engine/test_data",
  testCase: "engine/tests",
}

/** 从项目根路径推导一个默认项目名；`.` 或空路径不推导。 */
function deriveProjectName(rootPath: string): string {
  const normalized = rootPath
    .trim()
    .replace(/\\/g, "/")
    .replace(/\/+$/, "")
  if (!normalized || normalized === "." || /^[A-Za-z]:$/.test(normalized)) {
    return ""
  }
  const segments = normalized.split("/").filter(Boolean)
  const last = (segments[segments.length - 1] ?? "").trim()
  return last.slice(0, PROJECT_NAME_MAX)
}

function focusFirstError(
  errors: FieldErrors,
  refs: {
    name: React.RefObject<HTMLInputElement | null>
    root: React.RefObject<HTMLInputElement | null>
    paths: Record<PathKind, React.RefObject<HTMLInputElement | null>>
  }
) {
  if (errors.name) {
    refs.name.current?.focus()
    return
  }
  if (errors.rootPath) {
    refs.root.current?.focus()
    return
  }
  for (const kind of PATH_KINDS) {
    if (errors[`paths.${kind}.name`] || errors[`paths.${kind}.path`]) {
      refs.paths[kind].current?.focus()
      return
    }
  }
}

/**
 * 项目表单。
 *
 * 新建时支持同时登记三条初始测试路径（代码 / 数据 / 用例各最多一条），
 * 路径留空则跳过；保存后由桌面端自动识别语言、框架与数据格式。编辑时只改
 * 项目基本信息，已有路径在配置页维护。
 */
export function ProjectFormDialog({
  open,
  project,
  onOpenChange,
  onSubmit,
}: ProjectFormDialogProps) {
  const editing = Boolean(project)
  const [name, setName] = React.useState(project?.name ?? "")
  const [rootPath, setRootPath] = React.useState(project?.rootPath || ".")
  const [description, setDescription] = React.useState(project?.description ?? "")
  const [initialPaths, setInitialPaths] = React.useState<InitialPaths>(
    emptyInitialPaths
  )
  const [errors, setErrors] = React.useState<FieldErrors>({})
  const [discovering, setDiscovering] = React.useState(false)
  const [discoveryNote, setDiscoveryNote] = React.useState<string | null>(null)
  const [scanPath, setScanPath] = React.useState("")
  const discoveryAvailable = hasDiscoveryChannel()
  const nameRef = React.useRef<HTMLInputElement>(null)
  const rootRef = React.useRef<HTMLInputElement>(null)
  const pathRefs = {
    code: React.useRef<HTMLInputElement>(null),
    testData: React.useRef<HTMLInputElement>(null),
    testCase: React.useRef<HTMLInputElement>(null),
  }

  const discover = async () => {
    setDiscovering(true)
    setDiscoveryNote(null)
    try {
      const result = await discoverProjectPaths(rootPath, scanPath)
      const firstByKind = new Map<PathKind, (typeof result.candidates)[number]>()
      for (const candidate of result.candidates) {
        if (!firstByKind.has(candidate.kind)) {
          firstByKind.set(candidate.kind, candidate)
        }
      }

      const next = { ...initialPaths }
      const filledKinds: PathKind[] = []
      for (const kind of PATH_KINDS) {
        const candidate = firstByKind.get(kind)
        if (!candidate) continue
        if (next[kind].name.trim() || next[kind].path.trim()) continue
        next[kind] = { name: candidate.name, path: candidate.path }
        filledKinds.push(kind)
      }

      if (filledKinds.length > 0) {
        setInitialPaths(next)
        setErrors((prev) => {
          const cleared = { ...prev }
          for (const kind of filledKinds) {
            delete cleared[`paths.${kind}.name`]
            delete cleared[`paths.${kind}.path`]
          }
          return cleared
        })
        setDiscoveryNote(
          `已从 ${result.scanRoot || "指定目录"} 发现 ${
            filledKinds.length
          } 条候选路径，每类填入最匹配的一条，可修改后创建。${
            result.truncated ? "目录较大，结果可能不完整。" : ""
          }`
        )
      } else if (result.candidates.length > 0) {
        setDiscoveryNote("发现候选路径，但表单已有内容，未覆盖。")
      } else {
        setDiscoveryNote(
          result.warnings[0] ?? "未发现可识别的路径，请手动填写。"
        )
      }
    } catch (error) {
      setDiscoveryNote(
        error instanceof Error ? error.message : "自动发现失败"
      )
    } finally {
      setDiscovering(false)
    }
  }

  const updateInitialPath = (
    kind: PathKind,
    field: "name" | "path",
    value: string
  ) => {
    setInitialPaths((prev) => ({
      ...prev,
      [kind]: { ...prev[kind], [field]: value },
    }))
    const key = `paths.${kind}.${field}`
    if (errors[key]) {
      setErrors((prev) => {
        const next = { ...prev }
        delete next[key]
        return next
      })
    }
  }

  const submit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault()

    if (!editing) {
      const incomplete = PATH_KINDS.find(
        (kind) =>
          !initialPaths[kind].path.trim() && initialPaths[kind].name.trim()
      )
      if (incomplete) {
        setErrors({
          [`paths.${incomplete}.path`]: "填写了名称时路径不能为空",
        })
        pathRefs[incomplete].current?.focus()
        return
      }
    }

    const paths: ProjectPathDraft[] = editing
      ? []
      : PATH_KINDS.filter((kind) => initialPaths[kind].path.trim()).map(
          (kind) => ({
            kind,
            name:
              initialPaths[kind].name.trim() || PATH_KIND_LABEL[kind],
            path: initialPaths[kind].path,
            description: "",
            enabled: true,
          })
        )

    const projectName =
      name.trim() || (editing ? "" : deriveProjectName(rootPath))

    const next = onSubmit({
      project: { name: projectName, rootPath, description },
      paths,
    })
    if (!next) {
      onOpenChange(false)
      return
    }
    setErrors(next)
    focusFirstError(next, { name: nameRef, root: rootRef, paths: pathRefs })
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="pc-dialog sm:max-w-[640px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <FolderPlusIcon
              className="size-4 text-muted-foreground"
              aria-hidden="true"
            />
            {editing ? "编辑项目" : "新建项目"}
          </DialogTitle>
          <DialogDescription>
            {editing
              ? "只修改项目基本信息；路径在该项目的配置页里维护。"
              : "创建后自动成为当前项目；可以先登记测试路径，也可以稍后再添加。"}
          </DialogDescription>
        </DialogHeader>

        <form onSubmit={submit} className="pc-form">
          {errors._form ? (
            <p className="pc-form-error" role="alert">
              {errors._form}
            </p>
          ) : null}

          <FormField
            label="项目名称"
            htmlFor="pc-project-name"
            error={errors.name}
            hint={`工作区内唯一，最多 ${PROJECT_NAME_MAX} 个字符；留空时尝试使用根目录名。`}
          >
            <Input
              ref={nameRef}
              id="pc-project-name"
              value={name}
              onChange={(event) => {
                setName(event.target.value)
                if (errors.name) setErrors((prev) => ({ ...prev, name: "" }))
              }}
              placeholder="例如：电商后台"
              autoComplete="off"
              aria-invalid={Boolean(errors.name)}
            />
          </FormField>

          <FormField
            label="项目根路径"
            htmlFor="pc-project-root"
            error={errors.rootPath}
            hint="绝对路径（C:/repo 或 /repo），或 . 表示当前工作区。"
          >
            <Input
              ref={rootRef}
              id="pc-project-root"
              value={rootPath}
              onChange={(event) => {
                setRootPath(event.target.value)
                setScanPath("")
                if (discoveryNote) setDiscoveryNote(null)
                if (errors.rootPath) {
                  setErrors((prev) => ({ ...prev, rootPath: "" }))
                }
              }}
              placeholder="E:/projects/demo 或 ."
              autoComplete="off"
              spellCheck={false}
              className="pc-mono"
              aria-invalid={Boolean(errors.rootPath)}
            />
          </FormField>

          <FormField
            label="说明"
            htmlFor="pc-project-description"
            error={errors.description}
            hint={`可选，最多 ${DESCRIPTION_MAX} 个字符。`}
          >
            <textarea
              id="pc-project-description"
              value={description}
              onChange={(event) => {
                setDescription(event.target.value)
                if (errors.description) {
                  setErrors((prev) => ({ ...prev, description: "" }))
                }
              }}
              placeholder="这个项目包含哪些端、由谁维护。"
              rows={2}
              className="pc-textarea"
              aria-invalid={Boolean(errors.description)}
            />
          </FormField>

          {editing ? null : (
            <section className="pc-initial-paths" aria-label="测试信息">
              <header className="pc-initial-paths-head">
                <div>
                  <h3>
                    测试信息
                    <Badge variant="outline" className="pc-initial-badge">
                      可选
                    </Badge>
                  </h3>
                  <p>
                    登记初始代码、测试数据与测试用例路径；名称留空时使用类型名。
                    保存后自动识别语言、测试框架与数据格式。
                  </p>
                </div>
              </header>

              <div className="pc-initial-scan">
                <Input
                  value={scanPath}
                  onChange={(event) => setScanPath(event.target.value)}
                  placeholder="扫描目录（默认项目根，可填其他绝对路径）"
                  aria-label="扫描目录"
                  autoComplete="off"
                  spellCheck={false}
                  className="pc-mono"
                />
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={discovering || !discoveryAvailable}
                  title={
                    discoveryAvailable
                      ? "扫描指定目录，自动填入候选路径"
                      : "自动发现需在桌面端运行"
                  }
                  onClick={() => void discover()}
                >
                  {discovering ? (
                    <Loader2Icon
                      className="pc-spin"
                      data-icon="inline-start"
                      aria-hidden="true"
                    />
                  ) : (
                    <SparklesIcon
                      data-icon="inline-start"
                      aria-hidden="true"
                    />
                  )}
                  {discovering ? "扫描中…" : "从该目录发现"}
                </Button>
              </div>

              {discoveryNote ? (
                <p className="pc-discovery-note" role="status">
                  {discoveryNote}
                </p>
              ) : null}

              <div className="pc-initial-paths-list">
                {PATH_KINDS.map((kind) => {
                  const entry = initialPaths[kind]
                  const nameError = errors[`paths.${kind}.name`]
                  const pathError = errors[`paths.${kind}.path`]
                  return (
                    <div className="pc-initial-path" key={kind}>
                      <span className="pc-initial-kind" data-kind={kind}>
                        <PathKindIcon kind={kind} className="size-3.5" />
                        {PATH_KIND_LABEL[kind]}
                      </span>
                      <div className="pc-initial-fields">
                        <Input
                          value={entry.name}
                          onChange={(event) =>
                            updateInitialPath(kind, "name", event.target.value)
                          }
                          placeholder="名称（可选）"
                          aria-label={`${PATH_KIND_LABEL[kind]}名称`}
                          aria-invalid={Boolean(nameError)}
                          autoComplete="off"
                        />
                        <Input
                          ref={pathRefs[kind]}
                          value={entry.path}
                          onChange={(event) =>
                            updateInitialPath(kind, "path", event.target.value)
                          }
                          placeholder={`路径，例如 ${PATH_PLACEHOLDER[kind]}`}
                          aria-label={`${PATH_KIND_LABEL[kind]}路径`}
                          aria-invalid={Boolean(pathError)}
                          autoComplete="off"
                          spellCheck={false}
                          className="pc-mono"
                        />
                        {nameError ? (
                          <p className="pc-field-error">{nameError}</p>
                        ) : null}
                        {pathError ? (
                          <p className="pc-field-error">{pathError}</p>
                        ) : null}
                      </div>
                    </div>
                  )
                })}
              </div>
            </section>
          )}

          <DialogFooter className="pc-dialog-foot">
            <DialogClose asChild>
              <Button type="button" variant="outline">
                取消
              </Button>
            </DialogClose>
            <Button type="submit">{editing ? "保存修改" : "创建项目"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
