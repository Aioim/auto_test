/**
 * 源码行渲染：行号 + Python 高亮 + 当前用例范围。
 *
 * 详情 Sheet（整文件、撑满剩余高度）和列表内展开（用例函数 / 整文件、限高滚动）
 * 共用这一个组件，避免两处行号、缩进和高亮规则各写一套。
 */

import * as React from "react"
import { cn } from "cn"

import { tokenizePython, type PyTokenKind } from "../lib/py-tokens"

const TOKEN_CLASS: Record<PyTokenKind, string | undefined> = {
  plain: undefined,
  comment: "tok-comment",
  string: "tok-string",
  keyword: "tok-keyword",
  decorator: "tok-decorator",
  number: "tok-number",
}

export type SourceCodeProps = {
  text: string
  /** 高亮范围（绝对行号，1-based）。 */
  start: number
  end: number
  /** 文本第一行对应的绝对行号；列表内只展开当前函数时不是 1。 */
  firstLine?: number
  wrap: boolean
  /** 是否给当前用例范围加底色；只展示当前函数时可关掉，避免整块泛蓝。 */
  highlight?: boolean
  /** 撑满父容器（详情 Sheet）；否则用 maxHeightClass 限高滚动（列表内展开）。 */
  fill?: boolean
  maxHeightClass?: string
  /** 递增这个值会重新滚到用例首行；详情里的「定位」按钮使用。 */
  locateSignal?: number
}

export function SourceCode({
  text,
  start,
  end,
  firstLine = 1,
  wrap,
  highlight = true,
  fill = false,
  maxHeightClass = "max-h-[340px]",
  locateSignal = 0,
}: SourceCodeProps) {
  const lines = React.useMemo(() => text.split("\n"), [text])
  const tokens = React.useMemo(() => tokenizePython(text), [text])

  const scrollRef = React.useRef<HTMLDivElement>(null)
  const anchorRef = React.useRef<HTMLDivElement>(null)

  // 打开 / 切换范围 / 点「定位」时，把用例首行放到视口上方约 1/4 处。
  React.useLayoutEffect(() => {
    const container = scrollRef.current
    const anchor = anchorRef.current
    if (!container || !anchor) return
    const offset =
      anchor.getBoundingClientRect().top -
      container.getBoundingClientRect().top +
      container.scrollTop
    container.scrollTop = Math.max(
      0,
      offset - Math.round(container.clientHeight * 0.22)
    )
  }, [text, start, firstLine, locateSignal])

  return (
    <div
      ref={scrollRef}
      tabIndex={0}
      aria-label="源码（可用方向键滚动）"
      className={cn(
        "case-source-scroll relative overflow-auto bg-background",
        fill ? "min-h-0 flex-1" : maxHeightClass
      )}
    >
      <pre
        className={cn(
          "case-sheet-monospace m-0 py-2 text-[11px] leading-[1.65]",
          !wrap && "w-max min-w-full"
        )}
      >
        {lines.map((_, index) => {
          const no = firstLine + index
          const inRange = no >= start && no <= end
          const inCase = highlight && inRange
          return (
            <div
              key={no}
              ref={no === start ? anchorRef : undefined}
              className={cn("flex gap-2 pr-3", inCase && "case-source-hit")}
              data-line={no}
            >
              <span
                className={cn(
                  "w-10 shrink-0 pr-1 text-right tabular-nums select-none",
                  inRange
                    ? "text-muted-foreground/70"
                    : "text-muted-foreground/35"
                )}
              >
                {no}
              </span>
              <code
                className={cn(
                  "min-w-0 flex-1 text-foreground/85",
                  wrap ? "whitespace-pre-wrap break-words" : "whitespace-pre"
                )}
              >
                {(tokens[index] ?? []).map((token, tokenIndex) => {
                  const className = TOKEN_CLASS[token.kind]
                  if (!className) return token.text
                  return (
                    <span key={tokenIndex} className={className}>
                      {token.text}
                    </span>
                  )
                })}
                {"\u200b"}
              </code>
            </div>
          )
        })}
      </pre>
    </div>
  )
}
