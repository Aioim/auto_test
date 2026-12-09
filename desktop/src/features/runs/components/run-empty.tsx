/** 运行中心空状态：解释数据从哪来、怎么产生第一次运行。 */

import { CopyIcon, PlayIcon } from "lucide-react"

import { Button } from "@/components/ui/button"
import { formatDateTime } from "../lib/run-format"
import type { RunIndex } from "../types"

const EMPTY_COMMAND =
  "cd engine; .venv\\Scripts\\python -m pytest tests/unit tests/api --alluredir=output/allure-results"

export function RunEmpty({
  index,
  onCopy,
}: {
  index: RunIndex
  onCopy: (text: string, message: string) => void
}) {
  return (
    <div className="flex min-h-0 flex-1 items-center justify-center overflow-auto p-6">
      <div className="w-full max-w-[520px]">
        <div className="flex flex-col items-center text-center">
          <span className="grid size-11 place-items-center rounded-full border border-border bg-muted/50 text-muted-foreground">
            <PlayIcon className="size-5" aria-hidden="true" />
          </span>
          <h2 className="mt-3 mb-0 text-sm font-semibold text-foreground">
            还没有运行记录
          </h2>
          <p className="mt-1 mb-0 text-xs leading-relaxed text-muted-foreground/70">
            运行中心只读聚合{" "}
            <code className="run-mono text-[11px] text-foreground/70">
              {index.source.dir}
            </code>{" "}
            下的 Allure 结果。先跑一次套件，再点页头「重新加载」。
          </p>
        </div>

        <div className="mt-4 rounded-md border border-border bg-muted/25 p-2.5">
          <div className="mb-1.5 flex items-center justify-between gap-2">
            <span className="text-[11px] font-medium text-muted-foreground/80">
              生成 Allure 结果（PowerShell · 在仓库根执行）
            </span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-[24px] gap-1 px-1.5 text-[11px]"
              onClick={() => onCopy(EMPTY_COMMAND, "已复制运行命令")}
            >
              <CopyIcon className="size-3" aria-hidden="true" />
              复制
            </Button>
          </div>
          <pre className="run-pre m-0">{EMPTY_COMMAND}</pre>
        </div>

        <ul className="mt-3 list-disc space-y-1 pl-4 text-[11px] leading-relaxed text-muted-foreground/60">
          {index.notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
          <li>生成时间 {formatDateTime(index.generatedAt)}。</li>
        </ul>
      </div>
    </div>
  )
}
