import * as React from "react"
import {
  FilePlus2Icon,
  LoaderCircleIcon,
  TriangleAlertIcon,
} from "lucide-react"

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

import {
  createCase,
  getCaseTemplates,
  type CaseCreateOutcome,
  type CaseTemplate,
  type TestScope,
} from "@/features/structure/client"

export type CreateCaseDialogProps = {
  open: boolean
  onOpenChange: (open: boolean) => void
  workspaceId: string
  scope: TestScope
  onCreated: (outcome: CaseCreateOutcome) => Promise<void> | void
}

function failureMessage(reason: unknown): string {
  if (reason instanceof Error) return reason.message
  if (typeof reason === "string") return reason
  return "创建用例失败"
}

export function CreateCaseDialog({
  open,
  onOpenChange,
  workspaceId,
  scope,
  onCreated,
}: CreateCaseDialogProps) {
  const [templates, setTemplates] = React.useState<CaseTemplate[]>([])
  const [templateId, setTemplateId] = React.useState("")
  const [values, setValues] = React.useState<Record<string, string>>({})
  const [loading, setLoading] = React.useState(false)
  const [creating, setCreating] = React.useState(false)
  const [error, setError] = React.useState<string | null>(null)

  React.useEffect(() => {
    if (!open) return
    let alive = true
    setLoading(true)
    setError(null)
    setValues({})
    void getCaseTemplates(workspaceId, scope.id)
      .then((next) => {
        if (!alive) return
        setTemplates(next)
        setTemplateId(next[0]?.id ?? "")
      })
      .catch((reason: unknown) => {
        if (alive) setError(failureMessage(reason))
      })
      .finally(() => {
        if (alive) setLoading(false)
      })
    return () => {
      alive = false
    }
  }, [open, scope.id, workspaceId])

  React.useEffect(() => {
    setValues({})
    setError(null)
  }, [templateId])

  const template = templates.find((item) => item.id === templateId) ?? null
  const missingRequired =
    template?.fields.some(
      (field) => field.required && !(values[field.name] ?? "").trim()
    ) ?? true

  const base = scope.testPaths.find((path) => path.trim()) ?? ""
  const dataBase = scope.dataRoots.find((path) => path.trim()) ?? ""
  const modulePath = (values.module ?? "").trim().replace(/^\/+|\/+$/g, "")
  const previewName = (values.name ?? "").trim().replace(/^test_/, "") || "<name>"
  const previewFile = `${base}${base && modulePath ? "/" : ""}${modulePath}${base || modulePath ? "/" : ""}test_${previewName}.py`
  const rawDataFile = (values.file ?? "").trim()
  const previewDataFile =
    template?.id === "pytest-yaml-case"
      ? `${dataBase}${dataBase ? "/" : ""}${rawDataFile || `${previewName}.yaml`}`
      : ""
  const previewGroup =
    template?.id === "pytest-yaml-case"
      ? (values.group ?? "").trim() || previewName
      : ""

  const submit = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!template || missingRequired || creating) return
    setCreating(true)
    setError(null)
    try {
      const fields: Record<string, string> = {}
      for (const field of template.fields) {
        fields[field.name] = values[field.name] ?? ""
      }
      const outcome = await createCase(workspaceId, scope.id, template.id, fields)
      await onCreated(outcome)
      onOpenChange(false)
    } catch (reason) {
      setError(failureMessage(reason))
    } finally {
      setCreating(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[520px]">
        <form onSubmit={(event) => void submit(event)}>
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <FilePlus2Icon className="size-4 text-muted-foreground" />
              新建用例
            </DialogTitle>
            <DialogDescription>
              使用 V5 内置模板在现有测试目录下创建文件；不会执行项目代码。
            </DialogDescription>
          </DialogHeader>
          <div className="mt-4 flex flex-col gap-3">
            {loading ? (
              <div className="flex items-center gap-2 text-[11px] text-muted-foreground">
                <LoaderCircleIcon className="size-3.5 animate-spin" />
                读取模板…
              </div>
            ) : templates.length === 0 ? (
              <div className="rounded-lg border border-dashed border-border p-3 text-[11px] leading-relaxed text-muted-foreground">
                当前作用域没有可用模板，或不是 pytest 作用域。
              </div>
            ) : (
              <>
                {templates.length > 1 ? (
                  <label className="flex flex-col gap-1 text-[11px]">
                    <span className="text-muted-foreground">模板</span>
                    <select
                      value={templateId}
                      onChange={(event) => setTemplateId(event.target.value)}
                      className="h-8 rounded-md border border-border bg-background px-2 text-xs text-foreground outline-none"
                    >
                      {templates.map((item) => (
                        <option key={item.id} value={item.id}>
                          {item.name}
                        </option>
                      ))}
                    </select>
                  </label>
                ) : null}
                {template ? (
                  <p className="m-0 text-[10.5px] leading-relaxed text-muted-foreground">
                    {template.description}
                  </p>
                ) : null}
                {template?.capabilities && template.capabilities.length > 0 ? (
                  <details className="rounded-md border border-border/60 bg-muted/30 px-2 py-1.5 text-[10px] leading-relaxed text-muted-foreground">
                    <summary className="cursor-pointer select-none">
                      内置测试能力说明
                    </summary>
                    <ul className="mt-1 flex list-disc flex-col gap-1 pl-4">
                      {template.capabilities.map((note) => (
                        <li key={note}>{note}</li>
                      ))}
                    </ul>
                  </details>
                ) : null}
                {template?.fields.map((field) => (
                  <label
                    key={field.name}
                    className="flex flex-col gap-1 text-[11px]"
                  >
                    <span className="text-muted-foreground">
                      {field.label}
                      {field.required ? " *" : ""}
                    </span>
                    <Input
                      value={values[field.name] ?? ""}
                      onChange={(event) =>
                        setValues((current) => ({
                          ...current,
                          [field.name]: event.target.value,
                        }))
                      }
                      placeholder={field.name === "name" ? "login_success" : undefined}
                      className="h-8 text-xs"
                      autoFocus={field.name === "name"}
                    />
                    <span className="text-[10px] leading-relaxed text-muted-foreground">
                      {field.help}
                    </span>
                  </label>
                ))}
                <div className="flex flex-col gap-1 break-all rounded-md bg-muted/40 px-2 py-1.5 font-mono text-[10px] text-muted-foreground">
                  <span>{previewFile}</span>
                  {previewDataFile ? (
                    <span>
                      {previewDataFile}
                      {previewGroup ? `#${previewGroup}` : ""}
                    </span>
                  ) : null}
                </div>
              </>
            )}
            {error ? (
              <div className="flex items-start gap-2 rounded-lg border border-destructive/30 bg-destructive/5 px-2.5 py-2 text-[11px] text-destructive">
                <TriangleAlertIcon className="mt-0.5 size-3.5 shrink-0" />
                <span>{error}</span>
              </div>
            ) : null}
          </div>
          <DialogFooter className="mt-5">
            <Button
              type="button"
              variant="ghost"
              onClick={() => onOpenChange(false)}
              disabled={creating}
            >
              取消
            </Button>
            <Button
              type="submit"
              disabled={!template || missingRequired || creating || loading}
            >
              {creating ? (
                <LoaderCircleIcon className="animate-spin" />
              ) : (
                <FilePlus2Icon />
              )}
              {creating ? "创建中…" : "创建用例"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
