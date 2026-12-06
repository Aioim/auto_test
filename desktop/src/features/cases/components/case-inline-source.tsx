/**
 * 列表内联源码：点行首的展开按钮后，直接在用例行下面显示源码与更多元信息。
 *
 * 默认只展开当前用例函数（含装饰器），可切到整个文件；右侧入口仍保留详情 Sheet，
 * 但常用信息（nodeid / marker / fixture / 数据绑定 / 跳过原因 / 上次结果）不再需要
 * 打开侧滑层才能看到。
 */

import * as React from "react"
import { cn } from "cn"
import {
  ChevronUpIcon,
  CopyIcon,
  ExternalLinkIcon,
  FileCodeIcon,
  WrapTextIcon,
} from "lucide-react"

import { SKIP_KIND_LABEL } from "../data/case-labels"
import { caseSourceOf } from "../lib/case-source"
import { formatDuration } from "../lib/case-health"
import type { CaseItem } from "../types"
import { MarkerChip, OutcomeBadge } from "./case-badges"
import { SourceCode } from "./source-code"

function InlineTool({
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
        "grid size-[22px] place-items-center rounded text-muted-foreground/70 transition-colors hover:bg-muted hover:text-foreground",
        active && "bg-muted text-foreground"
      )}
    >
      {children}
    </button>
  )
}

export function CaseInlineSource({
  item,
  onCopy,
  onOpenDetail,
  onCollapse,
}: {
  item: CaseItem
  onCopy: (text: string, message: string) => void
  onOpenDetail: () => void
  onCollapse: () => void
}) {
  const source = React.useMemo(() => caseSourceOf(item), [item])
  const [scope, setScope] = React.useState<"case" | "file">("case")
  const [wrap, setWrap] = React.useState(true)
  const panelRef = React.useRef<HTMLDivElement>(null)

  // 展开靠近列表底部的行时，把面板拉进视口；已可见则不动。
  React.useLayoutEffect(() => {
    panelRef.current?.scrollIntoView({ block: "nearest" })
  }, [])

  if (!source) {
    return (
      <div className="border-l-2 border-warning/40 bg-warning-soft/40 px-3 py-2.5 text-xs text-warning">
        索引快照没有收录 <code className="case-sheet-monospace">{item.file}</code>{" "}
        的源码。重新生成索引后可在列表里展开查看。
      </div>
    )
  }

  const { start, end, lines } = source
  const run = item.lastRun
  const skip = item.skipInfo
  const failed = run?.state === "failed" || run?.state === "error"
  const firstLine = scope === "case" ? start : 1
  const text = scope === "case" ? source.body : source.text
  const maxHeightClass = scope === "case" ? "max-h-[340px]" : "max-h-[460px]"

  const copyVisible = () => {
    if (scope === "case") {
      onCopy(source.body, `已复制当前用例源码（第 ${start}–${end} 行）`)
    } else {
      onCopy(source.text, `已复制完整文件（${lines.length} 行）`)
    }
  }

  return (
    <div
      ref={panelRef}
      className="case-inline-source"
      data-case-source={item.id}
      role="group"
      aria-label={`${item.displayTitle} 的源码`}
    >
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 border-b border-border/70 px-3 py-1.5">
        <FileCodeIcon
          className="size-3 shrink-0 text-muted-foreground/70"
          aria-hidden="true"
        />
        <code
          className="case-sheet-monospace min-w-0 max-w-[38%] truncate text-[11px] text-foreground/85"
          title={item.file}
        >
          {item.file}
        </code>
        <span className="shrink-0 text-[10px] text-muted-foreground/70 tabular-nums">
          用例 {start}–{end} 行 · 共 {lines.length} 行
        </span>

        <div className="ml-auto flex shrink-0 items-center gap-1">
          <div
            role="group"
            aria-label="源码范围"
            className="inline-flex h-[22px] items-center rounded border border-border bg-background p-px"
          >
            <button
              type="button"
              aria-pressed={scope === "case"}
              onClick={() => setScope("case")}
              className={cn(
                "h-[18px] rounded-[4px] px-1.5 text-[10px] whitespace-nowrap transition-colors",
                scope === "case"
                  ? "bg-muted font-medium text-foreground"
                  : "text-muted-foreground hover:text-foreground"
              )}
            >
              当前用例
            </button>
            <button
              type="button"
              aria-pressed={scope === "file"}
              onClick={() => setScope("file")}
              className={cn(
                "h-[18px] rounded-[4px] px-1.5 text-[10px] whitespace-nowrap transition-colors",
                scope === "file"
                  ? "bg-muted font-medium text-foreground"
                  : "text-muted-foreground hover:text-foreground"
              )}
            >
              整个文件
            </button>
          </div>
          <InlineTool
            label={wrap ? "关闭自动换行" : "开启自动换行"}
            active={wrap}
            pressed={wrap}
            onClick={() => setWrap((value) => !value)}
          >
            <WrapTextIcon className="size-3" aria-hidden="true" />
          </InlineTool>
          <InlineTool
            label={
              scope === "case" ? "复制当前用例源码" : "复制整个文件"
            }
            onClick={copyVisible}
          >
            <CopyIcon className="size-3" aria-hidden="true" />
          </InlineTool>
          <button
            type="button"
            onClick={onOpenDetail}
            title="在详情中查看用例信息"
            className="inline-flex h-[22px] items-center gap-1 rounded border border-border bg-background px-1.5 text-[10px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <ExternalLinkIcon className="size-2.5" aria-hidden="true" />
            详情
          </button>
          <InlineTool label="收起源码" onClick={onCollapse}>
            <ChevronUpIcon className="size-3" aria-hidden="true" />
          </InlineTool>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-border/70 bg-muted/10 px-3 py-1.5 text-[11px] text-muted-foreground">
        <span className="inline-flex min-w-0 items-center gap-1">
          <span className="shrink-0 text-muted-foreground/60">nodeid</span>
          <code
            className="case-sheet-monospace max-w-[56ch] truncate text-foreground/80"
            title={item.id}
          >
            {item.id}
          </code>
          <button
            type="button"
            aria-label="复制 nodeid"
            title="复制 nodeid"
            onClick={() => onCopy(item.id, "已复制 nodeid")}
            className="grid size-4 shrink-0 place-items-center rounded text-muted-foreground/50 hover:bg-muted hover:text-foreground"
          >
            <CopyIcon className="size-2.5" aria-hidden="true" />
          </button>
        </span>

        <span className="inline-flex items-center gap-1">
          <span className="shrink-0 text-muted-foreground/60">标记</span>
          {item.markers.length ? (
            <span className="inline-flex items-center gap-1">
              {item.markers.slice(0, 4).map((marker) => (
                <MarkerChip key={marker} name={marker} compact />
              ))}
              {item.markers.length > 4 ? (
                <span className="text-[10px]">+{item.markers.length - 4}</span>
              ) : null}
            </span>
          ) : (
            <span className="text-muted-foreground/50">无</span>
          )}
        </span>

        {item.fixtures.length ? (
          <span className="inline-flex min-w-0 items-center gap-1">
            <span className="shrink-0 text-muted-foreground/60">fixture</span>
            <code
              className="case-sheet-monospace max-w-[32ch] truncate text-foreground/75"
              title={item.fixtures.join("、")}
            >
              {item.fixtures.join(", ")}
            </code>
          </span>
        ) : null}

        {item.data ? (
          <span className="inline-flex min-w-0 items-center gap-1">
            <span className="shrink-0 text-muted-foreground/60">数据</span>
            <code
              className="case-sheet-monospace max-w-[34ch] truncate text-foreground/75"
              title={`${item.data.file}#${item.data.group}`}
            >
              {item.data.file}#{item.data.group}
            </code>
          </span>
        ) : null}

        {item.feature ? (
          <span className="inline-flex min-w-0 items-center gap-1">
            <span className="shrink-0 text-muted-foreground/60">feature</span>
            <span
              className="max-w-[26ch] truncate text-foreground/75"
              title={`${item.feature}${item.story ? ` / ${item.story}` : ""}`}
            >
              {item.feature}
              {item.story ? ` / ${item.story}` : ""}
            </span>
          </span>
        ) : null}

        {skip ? (
          <span
            className="inline-flex min-w-0 items-center gap-1 text-warning"
            title={skip.reason}
          >
            <span className="shrink-0">跳过 · {SKIP_KIND_LABEL[skip.kind]}</span>
            <span className="max-w-[36ch] truncate">{skip.reason}</span>
          </span>
        ) : run ? (
          <span className="inline-flex min-w-0 items-center gap-1">
            <OutcomeBadge run={run} />
            <span className="shrink-0 tabular-nums">
              {formatDuration(run.durationMs)}
            </span>
            {run.message ? (
              <span
                className={cn(
                  "max-w-[36ch] truncate",
                  failed ? "text-critical" : "text-muted-foreground/70"
                )}
                title={run.message}
              >
                · {run.message}
              </span>
            ) : null}
          </span>
        ) : (
          <span className="text-muted-foreground/60">未纳入运行快照</span>
        )}
      </div>

      <SourceCode
        text={text}
        start={start}
        end={end}
        firstLine={firstLine}
        wrap={wrap}
        highlight={scope === "file"}
        maxHeightClass={maxHeightClass}
      />
    </div>
  )
}
