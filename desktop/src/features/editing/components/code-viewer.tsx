/**
 * 只读代码/文本视图（CodeMirror 6）。
 *
 * 与 `CodeEditor` 共用同一套语言、主题、行号和高亮；用于「当前数据组」的
 * YAML 片段与「当前用例」的源码片段，替换掉原先各写一份的 `<pre>` 渲染。
 */

import { EditorState } from "@codemirror/state"
import { EditorView } from "@codemirror/view"
import * as React from "react"
import { cn } from "cn"

import {
  buildEditorExtensions,
  detectIndentUnit,
  scrollToLine,
  setHighlightRange,
  sizeStyle,
  type EditorLanguage,
  type EditorSize,
  type TabGuard,
} from "../lib/editor-setup"

export type CodeViewerProps = {
  text: string
  language: EditorLanguage
  ariaLabel: string
  /** 第一行的绝对行号；只影响行号栏。 */
  startLine?: number
  wrap?: boolean
  size?: EditorSize
  /** 高亮范围（文档内相对行号，1-based）。 */
  highlightRange?: { start: number; end: number } | null
  highlightClassName?: string
  /** 滚到文档内第几行（1-based）；缺省回到首行。 */
  locateLine?: number | null
  /** 外部递增：重新定位。 */
  locateSignal?: number
  className?: string
}

export function CodeViewer({
  text,
  language,
  ariaLabel,
  startLine = 1,
  wrap = false,
  size = "sm",
  highlightRange = null,
  highlightClassName = "case-source-hit",
  locateLine = null,
  locateSignal = 0,
  className,
}: CodeViewerProps) {
  const hostRef = React.useRef<HTMLDivElement | null>(null)
  const viewRef = React.useRef<EditorView | null>(null)
  const tabGuardRef = React.useRef<TabGuard>({ current: false })

  // 片段很短、且切换时本来就要重新定位，直接按配置重建状态最简单也最稳。
  React.useEffect(() => {
    const host = hostRef.current
    if (!host) return
    const state = EditorState.create({
      doc: text,
      extensions: buildEditorExtensions({
        language,
        readOnly: true,
        wrap,
        lineNumbers: true,
        ariaLabel,
        indentUnit: detectIndentUnit(text),
        startLine,
        tabGuard: tabGuardRef.current,
      }),
    })
    const view = new EditorView({ state, parent: host })
    viewRef.current = view
    return () => {
      view.destroy()
      viewRef.current = null
    }
  }, [text, language, wrap, startLine, ariaLabel])

  React.useEffect(() => {
    const view = viewRef.current
    if (!view) return
    view.dispatch({
      effects: setHighlightRange.of(
        highlightRange
          ? {
              start: highlightRange.start,
              end: highlightRange.end,
              className: highlightClassName,
            }
          : null
      ),
    })
  }, [highlightRange, highlightClassName, text, language, wrap, startLine, ariaLabel])

  React.useEffect(() => {
    const view = viewRef.current
    if (!view) return
    scrollToLine(view, locateLine ?? 1)
  }, [locateLine, locateSignal, text, language, wrap, startLine, ariaLabel])

  return (
    <div
      ref={hostRef}
      className={cn("min-h-0 overflow-hidden", className)}
      style={sizeStyle(size) as React.CSSProperties}
      data-readonly-editor={language}
    />
  )
}
