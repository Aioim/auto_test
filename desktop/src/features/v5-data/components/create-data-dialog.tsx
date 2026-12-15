import * as React from "react"
import {
  DatabaseZapIcon,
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
  createDataGroup,
  getDataTemplates,
  type DataCreateOutcome,
  type DataTemplate,
  type TestScope,
} from "@/features/structure/client"

export type CreateDataDialogProps = {
  open: boolean
  onOpenChange: (open: boolean) => void
  workspaceId: string
  scope: TestScope
  onCreated: (outcome: DataCreateOutcome) => Promise<void> | void
}

function failureMessage(reason: unknown): string {
  if (reason instanceof Error) return reason.message
  if (typeof reason === "string") return reason
  return "创建数据组失败"
}

const EMPTY_FIELDS: Record<string, string> = {
  file: "",
  group: "",
  desc: "",
  columns: "",
}

export function CreateDataDialog({
  open,
  onOpenChange,
  workspaceId,
  scope,
  onCreated,
}: CreateDataDialogProps) {
  const [templates, setTemplates] = React.useState<DataTemplate[]>([])
  const [templateId, setTemplateId] = React.useState("")
  const [values, setValues] = React.useState<Record<string, string>>(EMPTY_FIELDS)
  const [loading, setLoading] = React.useState(false)
  const [creating, setCreating] = React.useState(false)
  const [error, setError] = React.useState<string | null>(null)

  React.useEffect(() => {
    if (!open) return
    let alive = true
    setLoading(true)
    setError(null)
    setValues(EMPTY_FIELDS)
    void getDataTemplates(workspaceId, scope.id)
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

  const template = templates.find((item) => item.id === templateId) ?? null
  const missingRequired =
    template?.fields.some(
      (field) => field.required && !(values[field.name] ?? "").trim()
    ) ?? true

  const base = scope.dataRoots.find((path) => path.trim()) ?? ""
  const rawFile = (values.file ?? "").trim()
  const fileName =
    rawFile && !/\.ya?ml$/i.test(rawFile) ? `${rawFile}.yaml` : rawFile
  const group = (values.group ?? "").trim()
  const preview = `${base}${base && fileName ? "/" : ""}${fileName}#${group || "<group>"}`

  const submit = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!template || missingRequired || creating) return
    setCreating(true)
    setError(null)
    try {
      const outcome = await createDataGroup(
        workspaceId,
        scope.id,
        template.id,
        {
          file: values.file ?? "",
          group: values.group ?? "",
          desc: values.desc ?? "",
          columns: values.columns ?? "",
        }
      )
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
              <DatabaseZapIcon className="size-4 text-muted-foreground" />
              新建数据组
            </DialogTitle>
            <DialogDescription>
              使用 V5 内置模板在现有数据根下创建单组 YAML 文件；不会创建目录或覆盖文件。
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
                当前作用域没有可用数据模板，或不是 pytest 作用域。
              </div>
            ) : (
              <>
                {template ? (
                  <p className="m-0 text-[10.5px] leading-relaxed text-muted-foreground">
                    {template.description}
                  </p>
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
                      className="h-8 text-xs"
                      autoFocus={field.name === "file"}
                    />
                    <span className="text-[10px] leading-relaxed text-muted-foreground">
                      {field.help}
                    </span>
                  </label>
                ))}
                <div className="break-all rounded-md bg-muted/40 px-2 py-1.5 font-mono text-[10px] text-muted-foreground">
                  {preview}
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
                <DatabaseZapIcon />
              )}
              {creating ? "创建中…" : "创建数据组"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
