import * as React from "react"
import { PencilIcon, PlusIcon, SparklesIcon } from "lucide-react"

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
  DESCRIPTION_MAX,
  PATH_KINDS,
  PATH_KIND_LABEL,
  isPathKind,
} from "../types"
import type { FieldErrors, PathKind, ProjectPath, ProjectPathDraft } from "../types"
import { FormField } from "./form-field"

export type PathFormDialogProps = {
  open: boolean
  /** 新增时预选的类型。 */
  kind: PathKind
  /** 传路径表示编辑；编辑时类型锁定，path id 不变。 */
  path?: ProjectPath | null
  onOpenChange: (open: boolean) => void
  /** 返回 null 表示保存成功；返回字段错误表示保留弹窗。 */
  onSubmit: (draft: ProjectPathDraft) => FieldErrors | null
}

const PATH_PLACEHOLDER: Record<PathKind, string> = {
  code: "engine/src",
  testData: "engine/test_data",
  testCase: "engine/tests",
}

function focusFirstError(
  errors: FieldErrors,
  refs: {
    name: React.RefObject<HTMLInputElement | null>
    path: React.RefObject<HTMLInputElement | null>
    base: React.RefObject<HTMLInputElement | null>
  }
) {
  if (errors.name) refs.name.current?.focus()
  else if (errors.path) refs.path.current?.focus()
  else if (errors.basePath) refs.base.current?.focus()
}

/**
 * 路径表单只收集「路径数据」。
 *
 * 语言、测试框架与数据格式不在这里选：保存后由桌面端扫描目录自动识别，
 * 避免用户手填一份和磁盘内容不一致的元数据。
 */
export function PathFormDialog({
  open,
  kind: initialKind,
  path,
  onOpenChange,
  onSubmit,
}: PathFormDialogProps) {
  const editing = Boolean(path)
  const [kind, setKind] = React.useState<PathKind>(path?.kind ?? initialKind)
  const [name, setName] = React.useState(path?.name ?? "")
  const [value, setValue] = React.useState(path?.path ?? "")
  const [basePath, setBasePath] = React.useState(path?.basePath ?? "")
  const [description, setDescription] = React.useState(path?.description ?? "")
  const [enabled, setEnabled] = React.useState(path?.enabled ?? true)
  const [errors, setErrors] = React.useState<FieldErrors>({})
  const nameRef = React.useRef<HTMLInputElement>(null)
  const pathRef = React.useRef<HTMLInputElement>(null)
  const baseRef = React.useRef<HTMLInputElement>(null)

  const submit = (
    event: React.FormEvent<HTMLFormElement> | null,
    keepOpen = false
  ) => {
    event?.preventDefault()
    const next = onSubmit({
      kind,
      name,
      path: value,
      basePath,
      description,
      enabled,
    })
    if (!next) {
      if (keepOpen && !editing) {
        setName("")
        setValue("")
        setDescription("")
        setEnabled(true)
        setErrors({})
        nameRef.current?.focus()
        return
      }
      onOpenChange(false)
      return
    }
    setErrors(next)
    focusFirstError(next, { name: nameRef, path: pathRef, base: baseRef })
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="pc-dialog sm:max-w-[600px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            {editing ? (
              <PencilIcon
                className="size-4 text-muted-foreground"
                aria-hidden="true"
              />
            ) : (
              <PlusIcon
                className="size-4 text-muted-foreground"
                aria-hidden="true"
              />
            )}
            {editing
              ? `编辑${PATH_KIND_LABEL[kind]}`
              : `新增${PATH_KIND_LABEL[kind]}`}
          </DialogTitle>
          <DialogDescription>
            {editing
              ? "路径 id 保持不变；修改类型需要删除后重新添加。"
              : "同一项目下每种路径可配置多组；同类型内名称与路径不能重复。"}
          </DialogDescription>
        </DialogHeader>

        <form onSubmit={(event) => submit(event)} className="pc-form">
          {errors._form ? (
            <p className="pc-form-error" role="alert">
              {errors._form}
            </p>
          ) : null}

          <div className="pc-auto-detect" role="note">
            <SparklesIcon className="pc-auto-detect-icon" aria-hidden="true" />
            <div>
              <strong>语言引擎与数据格式由系统自动识别</strong>
              <p>
                保存后会自动扫描该目录，识别代码语言、测试框架与数据格式，
                不需要手工选择；目录变化时可随时重新检测。
              </p>
            </div>
          </div>

          <FormField
            label="路径类型"
            htmlFor="pc-path-kind"
            hint={
              editing
                ? "类型在编辑时锁定，避免路径 id 在不同用途之间漂移。"
                : "不同类型的路径可以指向同一个目录。"
            }
          >
            <select
              id="pc-path-kind"
              className="pc-select"
              value={kind}
              disabled={editing}
              onChange={(event) => {
                const next = event.target.value
                if (isPathKind(next)) {
                  setKind(next)
                  setErrors({})
                }
              }}
            >
              {PATH_KINDS.map((item) => (
                <option key={item} value={item}>
                  {PATH_KIND_LABEL[item]}
                </option>
              ))}
            </select>
          </FormField>

          <FormField
            label="路径名称"
            htmlFor="pc-path-name"
            error={errors.name}
            hint="用于在列表中区分同一类型下的多条路径。"
          >
            <Input
              ref={nameRef}
              id="pc-path-name"
              value={name}
              onChange={(event) => {
                setName(event.target.value)
                if (errors.name) setErrors((prev) => ({ ...prev, name: "" }))
              }}
              placeholder={
                kind === "code"
                  ? "例如：被测后端"
                  : kind === "testData"
                    ? "例如：回归数据"
                    : "例如：冒烟用例"
              }
              autoComplete="off"
              aria-invalid={Boolean(errors.name)}
            />
          </FormField>

          <FormField
            label="路径"
            htmlFor="pc-path-value"
            error={errors.path}
            hint="绝对路径可指向项目外；相对路径以基准目录（默认项目根）为基准，不能包含 ..。"
          >
            <Input
              ref={pathRef}
              id="pc-path-value"
              value={value}
              onChange={(event) => {
                setValue(event.target.value)
                if (errors.path) setErrors((prev) => ({ ...prev, path: "" }))
              }}
              placeholder={PATH_PLACEHOLDER[kind]}
              autoComplete="off"
              spellCheck={false}
              className="pc-mono"
              aria-invalid={Boolean(errors.path)}
            />
          </FormField>

          <FormField
            label="基准目录（可选）"
            htmlFor="pc-path-base"
            error={errors.basePath}
            hint="留空使用项目根；相对路径需要基于其他目录时，填绝对路径（如 D:/shared）。"
          >
            <Input
              id="pc-path-base"
              ref={baseRef}
              value={basePath}
              onChange={(event) => {
                setBasePath(event.target.value)
                if (errors.basePath) {
                  setErrors((prev) => ({ ...prev, basePath: "" }))
                }
              }}
              placeholder="D:/shared/testdata"
              autoComplete="off"
              spellCheck={false}
              className="pc-mono"
              aria-invalid={Boolean(errors.basePath)}
            />
          </FormField>

          <FormField
            label="说明"
            htmlFor="pc-path-description"
            error={errors.description}
            hint={`可选，最多 ${DESCRIPTION_MAX} 个字符。`}
          >
            <textarea
              id="pc-path-description"
              value={description}
              onChange={(event) => {
                setDescription(event.target.value)
                if (errors.description) {
                  setErrors((prev) => ({ ...prev, description: "" }))
                }
              }}
              placeholder="这条路径负责什么，扫描时有哪些约定。"
              rows={2}
              className="pc-textarea"
              aria-invalid={Boolean(errors.description)}
            />
          </FormField>

          <label className="pc-check" htmlFor="pc-path-enabled">
            <input
              id="pc-path-enabled"
              type="checkbox"
              checked={enabled}
              onChange={(event) => setEnabled(event.target.checked)}
            />
            <span>启用此路径（停用后不参与自动检测）</span>
          </label>

          <DialogFooter className="pc-dialog-foot">
            <DialogClose asChild>
              <Button type="button" variant="outline">
                取消
              </Button>
            </DialogClose>
            {editing ? null : (
              <Button
                type="button"
                variant="outline"
                onClick={() => submit(null, true)}
              >
                保存并继续添加
              </Button>
            )}
            <Button type="submit">{editing ? "保存修改" : "添加路径"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
