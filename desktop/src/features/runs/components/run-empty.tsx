/** 运行中心空状态：解释数据从哪来、怎么产生第一次运行。 */

import { CopyIcon, PlayIcon } from "lucide-react"

import { Button } from "@/components/ui/button"
import { workspaceProjectRoot, workspacePython } from "@/features/workspace/client"
import { formatDateTime } from "../lib/run-format"
import type { RunIndex } from "../types"

/** 空账本时给一条可复制的真实命令：项目根与解释器来自 `workspace.open`。 */
function runnableCommand(): string {
  const root = workspaceProjectRoot()
  const python = workspacePython()
  const runner = python ? `"${python}" -m pytest` : "python -m pytest"
  return `${root ? `cd "${root}"` : "cd <项目根>"}; ${runner}`
}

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
            运行记录由宿主账本保存（引擎清理自己的结果目录也不会丢）。跑一次套件，
            或从 CI 的结果目录「只读导入」，这里就会出现记录。
          </p>
        </div>

        <div className="mt-4 rounded-md border border-border bg-muted/25 p-2.5">
          <div className="mb-1.5 flex items-center justify-between gap-2">
            <span className="text-[11px] font-medium text-muted-foreground/80">
              手动跑一次（在项目根执行）
            </span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-[24px] gap-1 px-1.5 text-[11px]"
              onClick={() => onCopy(runnableCommand(), "已复制运行命令")}
            >
              <CopyIcon className="size-3" aria-hidden="true" />
              复制
            </Button>
          </div>
          <pre className="run-pre m-0">{runnableCommand()}</pre>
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
