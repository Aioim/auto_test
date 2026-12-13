/** 运行产物列表：点击文本/JSON 附件在本地预览。 */

import * as React from "react"

import { runAttachment } from "@/features/workspace/client"
import { formatBytes } from "../lib/run-format"

interface Entry {
  name: string
  size: number
}

interface Preview {
  name: string
  text: string
  image?: string
}

function decodeBase64(base64: string): string {
  const binary = atob(base64)
  const bytes = Uint8Array.from(binary, (char) => char.charCodeAt(0))
  return new TextDecoder().decode(bytes)
}

function isPreviewable(mime: string): boolean {
  return mime.startsWith("text/") || mime === "application/json" || mime.endsWith("+json")
}

export function RunArtifacts({
  runId,
  entries,
}: {
  runId: string
  entries: Entry[]
}) {
  const [preview, setPreview] = React.useState<Preview | null>(null)
  const [error, setError] = React.useState<string | null>(null)

  const open = React.useCallback(
    async (entry: Entry) => {
      setError(null)
      try {
        const data = await runAttachment(runId, entry.name)
        if (data.mime.startsWith("image/")) {
          setPreview({
            name: entry.name,
            text: "",
            image: `data:${data.mime};base64,${data.base64}`,
          })
          return
        }
        if (!isPreviewable(data.mime)) {
          setPreview({ name: entry.name, text: `（${data.mime} 附件，暂不内联）` })
          return
        }
        setPreview({ name: entry.name, text: decodeBase64(data.base64) })
      } catch (cause: unknown) {
        setError(cause instanceof Error ? cause.message : "附件读取失败")
      }
    },
    [runId]
  )

  return (
    <section className="mx-4 mb-4 rounded-md border border-border/60 p-3">
      <h3 className="mb-2 text-[11px] font-medium text-muted-foreground">
        运行产物
      </h3>
      <ul className="flex flex-col gap-1 font-mono text-[11px]">
        {entries.map((entry) => (
          <li key={entry.name} className="flex items-center justify-between gap-3">
            <button
              type="button"
              className="truncate text-left hover:underline"
              title={entry.name}
              onClick={() => void open(entry)}
            >
              {entry.name}
            </button>
            <span className="shrink-0 text-muted-foreground">
              {formatBytes(entry.size)}
            </span>
          </li>
        ))}
      </ul>
      {error ? <div className="mt-2 text-[11px] text-destructive">{error}</div> : null}
      {preview ? (
        <div className="mt-2">
          <div className="mb-1 text-[11px] text-muted-foreground">{preview.name}</div>
          {preview.image ? (
            <img
              src={preview.image}
              alt={preview.name}
              className="max-h-64 max-w-full rounded-md border border-border/60 object-contain"
            />
          ) : (
            <pre className="max-h-64 overflow-auto rounded-md border border-border/60 bg-muted/30 p-2 font-mono text-[11px] whitespace-pre-wrap">
              {preview.text}
            </pre>
          )}
        </div>
      ) : null}
    </section>
  )
}
