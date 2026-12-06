/**
 * 极简 Python 词法高亮：只区分注释 / 字符串 / 关键字 / 装饰器 / 数字。
 *
 * 详情「源码」要显示完整文件，但不引入 highlight.js 这类几 MB 的依赖：
 * 这里按行扫描（跨行三引号字符串保持状态），输出可安全渲染的 token，
 * 而不是拼接 HTML。颜色映射在 `case-page.css` 的 `.tok-*` 里。
 */

export type PyTokenKind =
  | "plain"
  | "comment"
  | "string"
  | "keyword"
  | "decorator"
  | "number"

export interface PyToken {
  kind: PyTokenKind
  text: string
}

const KEYWORDS = new Set([
  "and",
  "as",
  "assert",
  "async",
  "await",
  "break",
  "class",
  "continue",
  "def",
  "del",
  "elif",
  "else",
  "except",
  "False",
  "finally",
  "for",
  "from",
  "global",
  "if",
  "import",
  "in",
  "is",
  "lambda",
  "None",
  "nonlocal",
  "not",
  "or",
  "pass",
  "raise",
  "return",
  "True",
  "try",
  "while",
  "with",
  "yield",
])

const TRIPLE_QUOTES = ['"""', "'''"]

const NUMBER = /^(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?)/
const IDENT = /^[A-Za-z_]\w*/
const DECORATOR = /^@[\w.]*[\w]/

/** 按行返回 token；下标与 `split("\n")` 的行号一一对应。 */
export function tokenizePython(text: string): PyToken[][] {
  const lines = text.replace(/\r\n?/g, "\n").split("\n")
  let openQuote: string | null = null

  return lines.map((line) => {
    const tokens: PyToken[] = []
    let plain = ""

    const push = (kind: PyTokenKind, value: string) => {
      if (!value) return
      if (kind === "plain") {
        plain += value
        return
      }
      if (plain) {
        tokens.push({ kind: "plain", text: plain })
        plain = ""
      }
      const last = tokens[tokens.length - 1]
      if (last && last.kind === kind) last.text += value
      else tokens.push({ kind, text: value })
    }

    let index = 0
    while (index < line.length) {
      if (openQuote) {
        const end = line.indexOf(openQuote, index)
        if (end < 0) {
          push("string", line.slice(index))
          index = line.length
          break
        }
        push("string", line.slice(index, end + 3))
        index = end + 3
        openQuote = null
        continue
      }

      const char = line[index]

      if (char === "#") {
        push("comment", line.slice(index))
        break
      }

      if (char === '"' || char === "'") {
        const triple = line.slice(index, index + 3)
        if (TRIPLE_QUOTES.includes(triple)) {
          const end = line.indexOf(triple, index + 3)
          if (end < 0) {
            push("string", line.slice(index))
            openQuote = triple
            break
          }
          push("string", line.slice(index, end + 3))
          index = end + 3
          continue
        }

        let end = index + 1
        while (end < line.length) {
          if (line[end] === "\\") {
            end += 2
            continue
          }
          if (line[end] === char) {
            end += 1
            break
          }
          end += 1
        }
        push("string", line.slice(index, end))
        index = end
        continue
      }

      // 装饰器只在行首（允许缩进）识别，避免把 a @ b 当成装饰器。
      if (
        char === "@" &&
        line.slice(0, index).trim() === "" &&
        /[\w]/.test(line[index + 1] ?? "")
      ) {
        const match = DECORATOR.exec(line.slice(index))
        if (match) {
          push("decorator", match[0])
          index += match[0].length
          continue
        }
      }

      if (/[0-9]/.test(char) && !/\w/.test(line[index - 1] ?? "")) {
        const match = NUMBER.exec(line.slice(index))
        if (match) {
          push("number", match[0])
          index += match[0].length
          continue
        }
      }

      if (/[A-Za-z_]/.test(char)) {
        const match = IDENT.exec(line.slice(index))
        if (match) {
          push(KEYWORDS.has(match[0]) ? "keyword" : "plain", match[0])
          index += match[0].length
          continue
        }
      }

      push("plain", char)
      index += 1
    }

    if (plain) tokens.push({ kind: "plain", text: plain })
    return tokens
  })
}
