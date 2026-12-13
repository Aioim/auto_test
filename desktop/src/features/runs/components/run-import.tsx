/**
 * 「只读导入」入口：把 CI 的结果目录导入运行账本。
 *
 * 导入不启动任何进程、不可再次运行；成功后由父级刷新运行列表。
 */

import * as React from "react"

import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"

import { importRun } from "@/features/workspace/client"

export type RunImportProps = {
  /** 导入成功后调用（父级负责刷新运行列表）。 */
  onImported: (runId: string, message: string) => void
}

const FORMATS = [
  { value: "", label: "按引擎清单" },
  { value: "junit", label: "JUnit" },
] as const

export function RunImport({ onImported }: RunImportProps) {
  const [open, setOpen] = React.useState(false)
  const [dir, setDir] = React.useState("")
  const [format, setFormat] = React.useState<"" | "junit">("")
  const [busy, setBusy] = React.useState(false)
  const [error, setError] = React.useState<string | null>(null)

  const submit = async () => {
    const target = dir.trim()
    if (!target) {
      setError("请填写结果目录（项目相对或绝对路径）")
      return
    }
    setBusy(true)
    setError(null)
    try {
      const result = await importRun(target, format || null)
      const counts = result.counts ?? {}
      const summary = `共 ${counts.total ?? 0} 条 · 通过 ${counts.passed ?? 0} · 失败 ${
        counts.failed ?? 0
      }`
      onImported(result.id, `已导入：${summary}`)
      setDir("")
      setOpen(false)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "导入失败")
    } finally {
      setBusy(false)
    }
  }

  if (!open) {
    return (
      <Button type="button" size="sm" variant="ghost" onClick={() => setOpen(true)}>
        导入结果
      </Button>
    )
  }

  return (
    <div className="flex flex-col gap-1.5 rounded-md border border-border/70 p-2">
      <div className="flex flex-wrap items-center gap-1.5">
        <Input
          aria-label="结果目录"
          placeholder="test-results/ 或 D:/ci/build/test-results"
          value={dir}
          onChange={(event) => setDir(event.target.value)}
          className="h-7 max-w-xs flex-1 font-mono text-[11px]"
        />
        <select
          aria-label="结果格式"
          className="h-7 rounded-md border border-border bg-background px-1 text-[11px]"
          value={format}
          onChange={(event) => setFormat(event.target.value as typeof format)}
        >
          {FORMATS.map((item) => (
            <option key={item.value} value={item.value}>
              {item.label}
            </option>
          ))}
        </select>
        <Button type="button" size="xs" disabled={busy} onClick={() => void submit()}>
          {busy ? "导入中…" : "导入"}
        </Button>
        <Button
          type="button"
          size="xs"
          variant="ghost"
          disabled={busy}
          onClick={() => {
            setOpen(false)
            setError(null)
          }}
        >
          取消
        </Button>
      </div>
      <p className="text-[11px] text-muted-foreground/80">
        只写运行账本、不启动任何进程；导入的运行不能再次运行。
      </p>
      {error ? <p className="text-[11px] text-destructive">{error}</p> : null}
    </div>
  )
}
