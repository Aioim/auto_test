/**
 * 新建用例对话框：表单完全由引擎清单驱动。
 *
 * `cases.templates` 给字段与目标路径，`cases.create` 负责路径边界校验和写文件；
 * 前端不写死任何框架知识，新语言只要在清单里声明 `authoring.create` 就有入口。
 *
 * 模板在打开对话框之前取好（父级负责），这里只做表单：组件按打开时机挂载，
 * 表单初值直接来自 props，不需要同步 props 的 effect。
 */

import * as React from "react"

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

import { createCase } from "@/features/editing/client"
import type { CreateTemplate } from "@/features/editing/client"

import {
  defaultRoot,
  fieldLabel,
  initialValues,
  missingRequired,
  previewTarget,
} from "../lib/create-form"
import type { CreateValues } from "../lib/create-form"

export type CreateCaseDialogProps = {
  /** 引擎声明的模板；为空表示引擎没有 `create` 能力。 */
  templates: CreateTemplate[]
  onClose: () => void
  /** 创建成功：父级负责刷新索引并把选中范围切到新文件。 */
  onCreated: (path: string) => void
}

export function CreateCaseDialog({
  templates,
  onClose,
  onCreated,
}: CreateCaseDialogProps) {
  const [templateId, setTemplateId] = React.useState<string | null>(
    templates[0]?.id ?? null
  )
  const [values, setValues] = React.useState<CreateValues>(() =>
    templates[0] ? initialValues(templates[0]) : {}
  )
  const [rootId, setRootId] = React.useState<string | null>(() =>
    templates[0] ? defaultRoot(templates[0]) : null
  )
  const [busy, setBusy] = React.useState(false)
  const [error, setError] = React.useState<string | null>(null)

  const template =
    templates.find((item) => item.id === templateId) ?? templates[0] ?? null

  const selectTemplate = (id: string) => {
    const next = templates.find((item) => item.id === id) ?? null
    setTemplateId(id)
    setValues(next ? initialValues(next) : {})
    setRootId(next ? defaultRoot(next) : null)
    setError(null)
  }

  const submit = async () => {
    if (!template || busy) return
    const missing = missingRequired(template, values)
    if (missing.length) {
      setError(`请填写：${missing.join("、")}`)
      return
    }
    setBusy(true)
    setError(null)
    try {
      const result = await createCase(
        template.id,
        Object.fromEntries(
          Object.entries(values).filter(([, value]) => value.trim() !== "")
        ),
        { rootId }
      )
      onCreated(result.path)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "创建失败")
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog
      open
      onOpenChange={(next) => {
        if (!next) onClose()
      }}
    >
      <DialogContent className="sm:max-w-[520px]">
        <DialogHeader>
          <DialogTitle>新建用例</DialogTitle>
          <DialogDescription>
            表单来自引擎清单；路径由宿主的 authoring 边界校验后写入。
          </DialogDescription>
        </DialogHeader>

        {template === null ? (
          <p className="text-[11px] text-muted-foreground/80">
            当前引擎没有声明 <code>authoring.create</code>，因此没有新建模板。
            在引擎清单里加一段即可，前端不需要改。
          </p>
        ) : (
          <div className="flex flex-col gap-3">
            {templates.length > 1 ? (
              <div className="flex flex-col gap-1">
                <label
                  className="text-[11px] text-muted-foreground"
                  htmlFor="create-template"
                >
                  模板
                </label>
                <select
                  id="create-template"
                  className="h-8 rounded-md border border-border bg-background px-2 text-xs"
                  value={template.id}
                  onChange={(event) => selectTemplate(event.target.value)}
                >
                  {templates.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name}
                    </option>
                  ))}
                </select>
              </div>
            ) : null}

            {template.roots.length > 1 ? (
              <div className="flex flex-col gap-1">
                <label
                  className="text-[11px] text-muted-foreground"
                  htmlFor="create-root"
                >
                  写入根
                </label>
                <select
                  id="create-root"
                  className="h-8 rounded-md border border-border bg-background px-2 text-xs"
                  value={rootId ?? ""}
                  onChange={(event) => setRootId(event.target.value || null)}
                >
                  <option value="">请选择</option>
                  {template.roots.map((item) => (
                    <option key={item.id} value={item.id} disabled={!item.writable}>
                      {item.id} · {item.path || "."}
                    </option>
                  ))}
                </select>
              </div>
            ) : null}

            {template.fields.map((field) => (
              <div className="flex flex-col gap-1" key={field.name}>
                <label
                  className="text-[11px] text-muted-foreground"
                  htmlFor={`create-field-${field.name}`}
                >
                  {fieldLabel(field)}
                  {field.required ? (
                    <span className="ml-0.5 text-destructive">*</span>
                  ) : null}
                </label>
                <Input
                  id={`create-field-${field.name}`}
                  className="h-8 font-mono text-xs"
                  value={values[field.name] ?? ""}
                  autoComplete="off"
                  aria-invalid={
                    field.required && !(values[field.name] ?? "").trim()
                  }
                  aria-describedby={
                    field.help ? `create-field-${field.name}-help` : undefined
                  }
                  onChange={(event) => {
                    const next = event.target.value
                    setValues((prev) => ({ ...prev, [field.name]: next }))
                  }}
                />
                {field.help ? (
                  <p
                    id={`create-field-${field.name}-help`}
                    className="m-0 text-[10px] leading-relaxed text-muted-foreground/70"
                  >
                    {field.help}
                  </p>
                ) : null}
              </div>
            ))}

            <p className="text-[11px] text-muted-foreground/70">
              将创建{" "}
              <code className="font-mono">{previewTarget(template, values)}</code>
            </p>
            {error ? <p className="text-[11px] text-destructive">{error}</p> : null}
          </div>
        )}

        <DialogFooter>
          <Button type="button" size="sm" variant="ghost" onClick={onClose}>
            取消
          </Button>
          <Button
            type="button"
            size="sm"
            disabled={!template || busy}
            onClick={() => void submit()}
          >
            {busy ? "创建中…" : "创建"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
