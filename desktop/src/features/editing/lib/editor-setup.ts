/**
 * CodeMirror 6 的共享配置：语言、主题、行号、缩进、当前区间高亮。
 *
 * 编辑态与只读片段共用同一套排版和配色：光标、选区、字形由同一个编辑器内核
 * 绘制，不再有「透明 textarea 画光标、独立 `<pre>` 画字形」的两套排版。
 * 颜色继续走全局 CSS 变量（`--violet` / `--success` / ...），深浅色主题自动跟随。
 */

import {
  defaultKeymap,
  history,
  historyKeymap,
  indentLess,
  indentMore,
} from "@codemirror/commands"
import { python } from "@codemirror/lang-python"
import { yaml } from "@codemirror/lang-yaml"
import { HighlightStyle, indentUnit, syntaxHighlighting } from "@codemirror/language"
import {
  Compartment,
  EditorState,
  RangeSetBuilder,
  StateEffect,
  StateField,
  type Extension,
} from "@codemirror/state"
import {
  Decoration,
  type DecorationSet,
  EditorView,
  keymap,
  lineNumbers,
} from "@codemirror/view"
import { tags as t } from "@lezer/highlight"

export type EditorLanguage = "yaml" | "python"
export type EditorSize = "md" | "sm"

/** Tab 缩进与「Esc 之后再按 Tab 移出焦点」的共享标记。 */
export type TabGuard = { current: boolean }

const TAB_SIZE = 4
const TAB_UNIT = " ".repeat(TAB_SIZE)
const DEFAULT_INDENT = "    "
const MAX_DETECTED_UNIT = 8

/**
 * 缩进单位：文件以 tab 缩进就用 tab，否则用最小的正缩进宽度（缺省 4 空格）。
 *
 * 用「最小正宽度」而不是众数：4 空格缩进的文件里 8/12 空格的行更多，众数会
 * 推成 8，最小宽度才稳定等于一级缩进。YAML 常见 2 空格，不能一律按 4 处理。
 */
export function detectIndentUnit(text: string): string {
  let tabLines = 0
  let spaceLines = 0
  let minSpaces = 0
  for (const raw of text.split("\n")) {
    const line = raw.endsWith("\r") ? raw.slice(0, -1) : raw
    if (line.trim() === "") continue
    const lead = /^[ \t]*/.exec(line)?.[0] ?? ""
    if (lead === "") continue
    if (lead.includes("\t")) {
      tabLines += 1
      continue
    }
    spaceLines += 1
    if (minSpaces === 0 || lead.length < minSpaces) minSpaces = lead.length
  }
  if (tabLines > 0 && tabLines >= spaceLines) return "\t"
  if (minSpaces >= 1 && minSpaces <= MAX_DETECTED_UNIT) {
    return " ".repeat(minSpaces)
  }
  return DEFAULT_INDENT
}

/** 编辑态 12px/18px、只读片段 11px/1.65；字体由全局 `--editor-mono` 决定。 */
const SIZE_STYLES: Record<EditorSize, { fontSize: string; lineHeight: string }> = {
  md: { fontSize: "12px", lineHeight: "18px" },
  sm: { fontSize: "11px", lineHeight: "1.65" },
}

export function sizeStyle(size: EditorSize): Record<string, string> {
  return {
    "--editor-font-size": SIZE_STYLES[size].fontSize,
    "--editor-line-height": SIZE_STYLES[size].lineHeight,
  }
}

const baseTheme = EditorView.theme({
  "&": {
    height: "100%",
    backgroundColor: "transparent",
    color: "var(--foreground)",
  },
  ".cm-scroller": {
    fontFamily: "var(--editor-mono)",
    fontSize: "var(--editor-font-size, 12px)",
    lineHeight: "var(--editor-line-height, 18px)",
    overflow: "auto",
  },
  ".cm-content": {
    padding: "8px 0",
    caretColor: "var(--foreground)",
  },
  ".cm-line": { padding: "0 10px 0 8px" },
  ".cm-gutters": {
    backgroundColor: "var(--muted)",
    color: "var(--muted-foreground)",
    border: "none",
    borderRight: "1px solid var(--border)",
  },
  ".cm-lineNumbers .cm-gutterElement": {
    minWidth: "24px",
    padding: "0 8px 0 6px",
  },
  ".cm-activeLine": { backgroundColor: "transparent" },
  ".cm-activeLineGutter": { backgroundColor: "transparent" },
  "&.cm-focused": { outline: "none" },
  "&.cm-focused .cm-selectionBackground, .cm-selectionBackground, .cm-content ::selection":
    {
      backgroundColor: "color-mix(in oklab, var(--info) 30%, transparent)",
    },
  ".cm-cursor, .cm-dropCursor": { borderLeftColor: "var(--foreground)" },
  ".cm-panels": {
    backgroundColor: "var(--background)",
    color: "var(--foreground)",
  },
})

const highlightStyle = HighlightStyle.define([
  {
    tag: [
      t.keyword,
      t.controlKeyword,
      t.moduleKeyword,
      t.operatorKeyword,
      t.definitionKeyword,
      t.modifier,
    ],
    color: "var(--violet)",
    fontWeight: "500",
  },
  {
    tag: [t.propertyName, t.definition(t.propertyName)],
    color: "var(--violet)",
  },
  { tag: [t.string, t.special(t.string)], color: "var(--success)" },
  { tag: [t.number, t.bool, t.null], color: "var(--warning)" },
  {
    tag: [t.comment, t.lineComment, t.blockComment],
    color: "var(--muted-foreground)",
    fontStyle: "italic",
  },
  {
    tag: [t.separator, t.punctuation, t.squareBracket, t.brace, t.paren],
    color: "color-mix(in oklab, var(--muted-foreground) 65%, transparent)",
  },
  {
    tag: [
      t.function(t.variableName),
      t.function(t.propertyName),
      t.definition(t.variableName),
      t.definition(t.className),
    ],
    color: "var(--info)",
  },
  { tag: [t.typeName, t.className], color: "var(--info)" },
  { tag: [t.operator], color: "var(--muted-foreground)" },
])

/** 只读开关做成 compartment：`profile` 晚到时不需要重建编辑器。 */
const readOnlyCompartment = new Compartment()

export function readOnlyExtensions(readOnly: boolean): Extension {
  return [EditorState.readOnly.of(readOnly), EditorView.editable.of(!readOnly)]
}

export function setReadOnly(view: EditorView, readOnly: boolean): void {
  view.dispatch({ effects: readOnlyCompartment.reconfigure(readOnlyExtensions(readOnly)) })
}

// -- 当前区间底色 ---------------------------------------------------------

export interface HighlightRange {
  /** 1-based，包含。 */
  start: number
  /** 1-based，包含。 */
  end: number
  className: string
}

export const setHighlightRange = StateEffect.define<HighlightRange | null>()

function buildHighlight(state: EditorState, spec: HighlightRange | null) {
  if (!spec) return Decoration.none
  const lastLine = state.doc.lines
  const start = Math.max(1, Math.min(spec.start, lastLine))
  const end = Math.max(start, Math.min(spec.end, lastLine))
  const builder = new RangeSetBuilder<Decoration>()
  for (let line = start; line <= end; line += 1) {
    const from = state.doc.line(line).from
    builder.add(from, from, Decoration.line({ class: spec.className }))
  }
  return builder.finish()
}

export const highlightField = StateField.define<DecorationSet>({
  create: () => Decoration.none,
  update(value, transaction) {
    let next = value.map(transaction.changes)
    for (const effect of transaction.effects) {
      if (effect.is(setHighlightRange)) {
        next = buildHighlight(transaction.state, effect.value)
      }
    }
    return next
  },
  provide: (field) => EditorView.decorations.from(field),
})

// -- 缩进 / 焦点逃生口 ----------------------------------------------------

function tabKeymap(guard: TabGuard): Extension {
  return keymap.of([
    {
      key: "Escape",
      run: () => {
        // 让页面自己的 Esc 语义继续工作，只标记「下一次 Tab 放行」。
        guard.current = true
        return false
      },
    },
    {
      key: "Tab",
      run: (view) => {
        if (guard.current) {
          guard.current = false
          return false
        }
        return indentMore(view)
      },
    },
    { key: "Shift-Tab", run: (view) => indentLess(view) },
  ])
}

/** 除 Esc/Tab 外的按键会取消「下一次 Tab 移出焦点」，与旧编辑器一致。 */
const resetTabGuard = (guard: TabGuard): Extension =>
  EditorView.domEventHandlers({
    keydown(event) {
      if (event.key !== "Escape" && event.key !== "Tab") guard.current = false
      return false
    },
  })

export interface EditorSetupOptions {
  language: EditorLanguage
  readOnly: boolean
  wrap: boolean
  lineNumbers: boolean
  /** 内容区的无障碍名（`aria-label`）。 */
  ariaLabel: string
  /** 一级缩进；缺省 4 空格，编辑器按文件实际缩进传入（见 `detectIndentUnit`）。 */
  indentUnit?: string
  /** 只读片段的首行行号；编辑态恒为 1。 */
  startLine?: number
  tabGuard?: TabGuard
  onDocChanged?: () => void
}

export function buildEditorExtensions(options: EditorSetupOptions): Extension[] {
  const guard = options.tabGuard ?? { current: false }
  const extensions: Extension[] = [
    baseTheme,
    syntaxHighlighting(highlightStyle),
    options.language === "yaml" ? yaml() : python(),
    history(),
    indentUnit.of(options.indentUnit ?? TAB_UNIT),
    EditorState.tabSize.of(TAB_SIZE),
    readOnlyCompartment.of(readOnlyExtensions(options.readOnly)),
    EditorView.contentAttributes.of({
      "aria-label": options.ariaLabel,
      "aria-multiline": "true",
    }),
    tabKeymap(guard),
    resetTabGuard(guard),
    keymap.of([...defaultKeymap, ...historyKeymap]),
    highlightField,
  ]
  if (options.lineNumbers) {
    const offset = (options.startLine ?? 1) - 1
    extensions.push(
      lineNumbers({
        formatNumber: (line) => String(line + offset),
      })
    )
  }
  if (options.wrap) extensions.push(EditorView.lineWrapping)
  if (options.onDocChanged) {
    extensions.push(
      EditorView.updateListener.of((update) => {
        if (update.docChanged) options.onDocChanged?.()
      })
    )
  }
  return extensions
}

/** 把某一行滚到视口上方约 1/4 处；只滚动，不碰光标。 */
export function scrollToLine(view: EditorView, line: number, yMargin = 24): void {
  const clamped = Math.max(1, Math.min(line, view.state.doc.lines))
  const position = view.state.doc.line(clamped).from
  view.dispatch({
    effects: EditorView.scrollIntoView(position, { y: "start", yMargin }),
  })
}

/** 1-based 行号 → 该行行首的文档位置（越界时夹到首/末行）。 */
export function lineStart(view: EditorView, line: number): number {
  const clamped = Math.max(1, Math.min(line, view.state.doc.lines))
  return view.state.doc.line(clamped).from
}
