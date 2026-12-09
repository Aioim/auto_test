/**
 * 左侧用例代码面板。
 *
 * 标题栏与其他三个面板共用 `.pane-head`（src/index.css），和测试数据页同款；
 * 左侧直接显示文件路径，不再重复「用例代码」字样。
 *
 * 页面改成左右结构后，代码不再藏在表格下方的停靠面板里：左边整列铺开
 * 当前用例所在文件，右边是「用例列表 + 导航/详情」。两列都占满内容高度。
 */

import * as React from "react"
import { cn } from "cn"
import {
  CopyIcon,
  CrosshairIcon,
  FileCodeIcon,
  WrapTextIcon,
} from "lucide-react"

import { PaneTool } from "@/components/pane-tool"

import { useWorkspaceState } from "@/features/workspace/store"
import { useFileSource } from "@/features/workspace/use-file-source"

import { definitionKey } from "../lib/case-health"
import { caseSourceFromText } from "../lib/case-source"
import type { CaseItem } from "../types"
import { SourceCode } from "./source-code"

export type CaseCodePanelProps = {
  item: CaseItem | null
  onCopy: (text: string, message: string) => void
  /** 外部递增：用例列表里再次点击当前用例时，把代码滚回它的首行。 */
  locateSignal?: number
}

export function CaseCodePanel({
  item,
  onCopy,
  locateSignal = 0,
}: CaseCodePanelProps) {
  const workspace = useWorkspaceState()
  const fileUnit = item ? workspace.cases?.files[item.file] ?? null : null
  const fileSource = useFileSource(
    "engine",
    item?.file ?? null,
    fileUnit?.sourceHash ?? null
  )
  const source = React.useMemo(
    () =>
      item && fileSource.content
        ? caseSourceFromText(
            item,
            fileSource.content.text,
            fileUnit?.ranges[definitionKey(item)] ?? null
          )
        : null,
    [item, fileSource.content, fileUnit]
  )
  const [scope, setScope] = React.useState<"case" | "file">("file")
  const [wrap, setWrap] = React.useState(true)
  const [locateTick, setLocateTick] = React.useState(0)

  if (!item) {
    return (
      <div className="case-code-panel" aria-label="用例代码">
        <div className="pane-head">
          <FileCodeIcon
            className="size-3 shrink-0 text-muted-foreground/70"
            aria-hidden="true"
          />
        </div>
        <div className="flex min-h-0 flex-1 items-center justify-center px-6 text-center text-xs leading-relaxed text-muted-foreground/60">
          从右侧用例列表选择一条用例，
          <br />
          这里会显示完整的源码。
        </div>
      </div>
    )
  }

  const visibleText =
    source && scope === "case" ? source.body : (source?.text ?? "")
  const firstLine = source && scope === "case" ? source.start : 1
  const sourceLines = source
    ? scope === "case"
      ? source.end - source.start + 1
      : source.lines.length
    : item.defLine.length

  const copyVisible = () => {
    if (!source) {
      const snippet = [...item.decorators, ...item.defLine].join("\n")
      onCopy(snippet, "已复制函数头（索引未收录完整源码）")
      return
    }
    if (scope === "case") {
      onCopy(source.body, `已复制用例源码（第 ${source.start}–${source.end} 行）`)
    } else {
      onCopy(source.text, `已复制完整文件（${source.lines.length} 行）`)
    }
  }

  return (
    <div className="case-code-panel" aria-label={`用例代码：${item.displayTitle}`}>
      <div className="pane-head">
        <code className="pane-file" title={item.file}>
          {item.file}
        </code>
        <span className="case-code-lines shrink-0 text-[10px] tabular-nums text-muted-foreground/45">
          共 {sourceLines} 行
        </span>

        <div className="ml-auto flex shrink-0 items-center gap-0.5">
          <div
            role="group"
            aria-label="源码范围"
            className="case-code-scope inline-flex h-[22px] items-center rounded border border-border bg-background p-px"
          >
            <button
              type="button"
              aria-pressed={scope === "file"}
              onClick={() => setScope("file")}
              className={cn(
                "h-[18px] rounded-[4px] px-1.5 text-[10px] whitespace-nowrap transition-colors",
                scope === "file"
                  ? "bg-muted text-foreground"
                  : "text-muted-foreground hover:text-foreground"
              )}
            >
              整个文件
            </button>
            <button
              type="button"
              aria-pressed={scope === "case"}
              onClick={() => setScope("case")}
              className={cn(
                "h-[18px] rounded-[4px] px-1.5 text-[10px] whitespace-nowrap transition-colors",
                scope === "case"
                  ? "bg-muted text-foreground"
                  : "text-muted-foreground hover:text-foreground"
              )}
            >
              当前用例
            </button>
          </div>

          <span
            className="case-code-scope mx-0.5 h-3 w-px bg-border"
            aria-hidden="true"
          />

          <PaneTool
            label="定位到当前用例"
            onClick={() => setLocateTick((value) => value + 1)}
          >
            <CrosshairIcon className="size-3" aria-hidden="true" />
          </PaneTool>
          <PaneTool
            label={
              wrap
                ? "自动换行：已开启（点击关闭）"
                : "自动换行：已关闭（点击开启）"
            }
            active={wrap}
            pressed={wrap}
            dot
            onClick={() => setWrap((value) => !value)}
          >
            <WrapTextIcon className="size-3" aria-hidden="true" />
          </PaneTool>
          <PaneTool
            label={scope === "case" ? "复制当前用例源码" : "复制整个文件"}
            onClick={copyVisible}
          >
            <CopyIcon className="size-3" aria-hidden="true" />
          </PaneTool>
        </div>
      </div>

      {source ? (
        <SourceCode
          text={visibleText}
          start={source.start}
          end={source.end}
          firstLine={firstLine}
          wrap={wrap}
          highlight={scope === "file"}
          fill
          locateSignal={locateTick + locateSignal}
        />
      ) : fileSource.status === "error" ? (
        <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-auto px-4 py-3">
          <div className="rounded-md border border-warning-border bg-warning-soft px-2.5 py-2 text-xs leading-relaxed text-warning">
            读取 <code className="case-sheet-monospace">{item.file}</code> 失败：
            {fileSource.error ?? "未知错误"}
          </div>
          <button
            type="button"
            onClick={fileSource.reload}
            className="inline-flex h-7 w-fit items-center rounded border border-border bg-background px-2 text-xs text-foreground/80 hover:bg-muted"
          >
            重试
          </button>
        </div>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-auto px-4 py-3">
          <div className="text-xs text-muted-foreground">正在读取完整源码…</div>
          <pre className="case-sheet-monospace m-0 rounded border border-border bg-muted/30 px-2 py-1.5 text-[11px] leading-[1.7] whitespace-pre-wrap text-foreground/85">
            {[...item.decorators, ...item.defLine]
              .map(
                (line, offset) =>
                  `${Math.max(1, item.line - item.decorators.length) + offset}  ${line}`
              )
              .join("\n")}
          </pre>
        </div>
      )}
    </div>
  )
}
