/**
 * 详情「源码」：渲染完整 `.py` 文件，并定位 / 高亮当前用例。
 *
 * 源码来自 `data/case-sources.ts`（生成文件）：没有 sidecar 读盘时，索引快照是
 * 唯一能保证"页面看到的内容 = 仓库里的文件"的来源。行号来自 AST 导出的定义范围，
 * 参数化用例的多个实例会落到同一段代码上。
 */

import * as React from "react"
import { cn } from "cn"
import {
  ClipboardCopyIcon,
  CopyIcon,
  CrosshairIcon,
  FileCodeIcon,
  WrapTextIcon,
} from "lucide-react"

import { caseSourceOf } from "../lib/case-source"
import { formatGeneratedAt } from "../lib/case-health"
import type { CaseItem } from "../types"
import { SourceCode } from "./source-code"

function SourceTool({
  label,
  active = false,
  pressed,
  onClick,
  children,
}: {
  label: string
  active?: boolean
  pressed?: boolean
  onClick: () => void
  children: React.ReactNode
}) {
  return (
    <button
      type="button"
      aria-label={label}
      aria-pressed={pressed}
      title={label}
      onClick={onClick}
      className={cn(
        "grid size-6 place-items-center rounded text-muted-foreground/70 transition-colors hover:bg-muted hover:text-foreground",
        active && "bg-muted text-foreground"
      )}
    >
      {children}
    </button>
  )
}

export function CaseSourceView({
  item,
  snapshotAt,
  onCopy,
}: {
  item: CaseItem
  snapshotAt: string
  onCopy: (text: string, message: string) => void
}) {
  const source = React.useMemo(() => caseSourceOf(item), [item])
  const [wrap, setWrap] = React.useState(true)
  const [locateTick, setLocateTick] = React.useState(0)

  if (!source) {
    const fallbackStart = Math.max(1, item.line - item.decorators.length)
    return (
      <div className="flex h-full flex-col">
        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-auto px-4 py-3">
          <div className="rounded-md border border-warning-border bg-warning-soft px-2.5 py-2 text-xs leading-relaxed text-warning">
            索引快照没有收录该文件源码。重新生成索引（
            <code className="case-sheet-monospace">export_case_index.py</code>
            ）后即可查看完整文件。
          </div>
          <pre className="case-sheet-monospace m-0 rounded border border-border bg-muted/30 px-2 py-1.5 text-[11px] leading-[1.7] whitespace-pre-wrap text-foreground/85">
            {[
              ...item.decorators.map((line, offset) => ({
                no: fallbackStart + offset,
                text: line,
              })),
              ...item.defLine.map((line, offset) => ({
                no: item.line + offset,
                text: line,
              })),
            ]
              .map((line) => `${line.no}  ${line.text}`)
              .join("\n")}
          </pre>
        </div>
      </div>
    )
  }

  const { start, end, lines } = source

  return (
    <div className="flex h-full flex-col bg-background">
      <div className="flex flex-none flex-col gap-1 border-b border-border bg-muted/20 px-3 py-2">
        <div className="flex min-w-0 items-center gap-1.5">
          <FileCodeIcon
            className="size-3 shrink-0 text-muted-foreground/70"
            aria-hidden="true"
          />
          <code
            className="case-sheet-monospace min-w-0 flex-1 truncate text-[11px] text-foreground/85"
            title={item.file}
          >
            {item.file}
          </code>
          <span className="shrink-0 text-[10px] tabular-nums text-muted-foreground/60">
            共 {lines.length} 行
          </span>
        </div>
        <div className="flex items-center gap-1">
          <span className="text-[11px] text-muted-foreground">
            用例{" "}
            <b className="font-semibold text-foreground/80 tabular-nums">
              {start}–{end}
            </b>{" "}
            行
          </span>
          <div className="ml-auto flex items-center gap-0.5">
            <SourceTool
              label="定位到当前用例"
              onClick={() => setLocateTick((value) => value + 1)}
            >
              <CrosshairIcon className="size-3" aria-hidden="true" />
            </SourceTool>
            <SourceTool
              label={wrap ? "关闭自动换行" : "开启自动换行"}
              active={wrap}
              pressed={wrap}
              onClick={() => setWrap((value) => !value)}
            >
              <WrapTextIcon className="size-3" aria-hidden="true" />
            </SourceTool>
            <SourceTool
              label="复制当前用例源码"
              onClick={() =>
                onCopy(source.body, `已复制用例源码（第 ${start}–${end} 行）`)
              }
            >
              <CopyIcon className="size-3" aria-hidden="true" />
            </SourceTool>
            <SourceTool
              label="复制整个文件"
              onClick={() =>
                onCopy(source.text, `已复制完整文件（${lines.length} 行）`)
              }
            >
              <ClipboardCopyIcon className="size-3" aria-hidden="true" />
            </SourceTool>
          </div>
        </div>
      </div>

      <SourceCode
        text={source.text}
        start={start}
        end={end}
        wrap={wrap}
        fill
        locateSignal={locateTick}
      />

      <div className="flex flex-none items-center gap-2 border-t border-border bg-muted/10 px-3 py-1.5 text-[11px] text-muted-foreground/60">
        <span className="min-w-0 truncate">
          完整文件 · 只读快照（{formatGeneratedAt(snapshotAt)}）
        </span>
        <span className="ml-auto shrink-0 tabular-nums">
          用例 {end - start + 1} 行
        </span>
      </div>
    </div>
  )
}
