import type { DataGroup, TestBinding } from "../types"
import { isSecretKey } from "./data-issues"

const MASK = "••••••"

/** 行内对象 / 数组里的 `key: value` 对，用于遮罩内联凭据。 */
const INLINE_PAIR =
  /([A-Za-z_][\w.-]*)\s*:\s*("[^"]*"|'[^']*'|[^,{}[\]\s]+)/g

const TOP_LEVEL_KEY = /^[A-Za-z_][\w.-]*\s*:/

export interface YamlSourceRange {
  /** 1-based，包含。 */
  start: number
  /** 1-based，包含。 */
  end: number
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return (
    Boolean(value) &&
    typeof value === "object" &&
    !Array.isArray(value)
  )
}

/** 字符串统一走 JSON 引号：JSON 是 YAML 1.2 的子集，空串 / 冒号 / 中文都安全。 */
function scalar(value: unknown): string {
  if (value === null || value === undefined) return "null"
  if (typeof value === "string") return JSON.stringify(value)
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value)
  }
  return JSON.stringify(value)
}

function maskSecret(key: string, value: unknown, reveal: boolean): unknown {
  return isSecretKey(key) && !reveal ? MASK : value
}

function objectLines(
  entries: [string, unknown][],
  indent: number,
  reveal: boolean
): string[] {
  const pad = " ".repeat(indent)
  const lines: string[] = []
  entries.forEach(([key, value]) => {
    if (isPlainObject(value)) {
      lines.push(`${pad}${key}:`)
      lines.push(...objectLines(Object.entries(value), indent + 2, reveal))
      return
    }
    if (Array.isArray(value)) {
      lines.push(`${pad}${key}: ${JSON.stringify(value)}`)
      return
    }
    lines.push(`${pad}${key}: ${scalar(maskSecret(key, value, reveal))}`)
  })
  return lines
}

function rowLines(
  values: Record<string, unknown>,
  reveal: boolean
): string[] {
  const entries = Object.entries(values)
  if (!entries.length) return ["  - {}"]
  const [firstKey, firstValue] = entries[0]
  const rest = entries.slice(1)
  const lines: string[] = []

  if (isPlainObject(firstValue)) {
    lines.push(`  - ${firstKey}:`)
    lines.push(...objectLines(Object.entries(firstValue), 6, reveal))
  } else {
    lines.push(`  - ${firstKey}: ${scalar(maskSecret(firstKey, firstValue, reveal))}`)
  }

  rest.forEach(([key, value]) => {
    if (isPlainObject(value)) {
      lines.push(`    ${key}:`)
      lines.push(...objectLines(Object.entries(value), 6, reveal))
      return
    }
    if (Array.isArray(value)) {
      lines.push(`    ${key}: ${JSON.stringify(value)}`)
      return
    }
    lines.push(`    ${key}: ${scalar(maskSecret(key, value, reveal))}`)
  })

  return lines
}

/** 还原某个 group 的 YAML 片段；凭据默认遮罩，`reveal` 才显示原文。 */
export function buildGroupYaml(
  group: DataGroup,
  options: { reveal?: boolean } = {}
): string {
  const reveal = options.reveal ?? false
  const lines = [`${group.group}:`]
  group.rows.forEach((row) => {
    lines.push(...rowLines(row.values, reveal))
    if (group.rows.length > 1 && row !== group.rows[group.rows.length - 1]) {
      // 空行不是 YAML 语义，但读起来更接近源文件。
      lines.push("")
    }
  })
  return lines.join("\n")
}

/** 复制给测试同学的 pytest 引用片段。 */
export function buildBindingSnippet(
  group: DataGroup,
  binding: TestBinding
): string {
  const params = ["self", ...binding.fixtures, ...binding.params].join(", ")
  return [
    `@pytest.mark.yaml_data(file="${group.file}", group="${group.group}")`,
    `class ${binding.className}:`,
    `    def ${binding.testName}(${params}):`,
    "        ...",
  ].join("\n")
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
}

/** 在完整 YAML 文件里找到某个 group 的行范围；找不到返回 null。 */
export function findGroupRange(
  source: string,
  group: string
): YamlSourceRange | null {
  const lines = source.split("\n")
  const matcher = new RegExp(`^${escapeRegExp(group)}\\s*:`)
  const startIndex = lines.findIndex((line) => matcher.test(line))
  if (startIndex < 0) return null

  let endIndex = lines.length - 1
  for (let index = startIndex + 1; index < lines.length; index += 1) {
    if (TOP_LEVEL_KEY.test(lines[index])) {
      endIndex = index - 1
      break
    }
  }
  // 末尾空行不算组内容；高亮和复制都不应该带上一大段空白。
  while (endIndex > startIndex && lines[endIndex].trim() === "") {
    endIndex -= 1
  }
  return { start: startIndex + 1, end: endIndex + 1 }
}

function maskInlineSecrets(line: string): string {
  return line.replace(INLINE_PAIR, (full, key: string) =>
    isSecretKey(key) ? `${key}: ${JSON.stringify(MASK)}` : full
  )
}

function maskYamlLine(line: string): string {
  if (/^\s*#/.test(line)) return line

  const match = line.match(/^(\s*(?:-\s+)?)([A-Za-z_][\w.-]*)\s*:\s*(.*)$/)
  if (match) {
    const [, prefix, key, rest] = match
    if (isSecretKey(key) && rest.trim() && !rest.trim().startsWith("#")) {
      return `${prefix}${key}: ${JSON.stringify(MASK)}`
    }
  }

  return maskInlineSecrets(line)
}

/**
 * 遮罩完整 YAML 源里的明文凭据。
 *
 * 行首 key、嵌套 key、以及 `request_data: { password: "..." }` 这类内联对象
 * 都会被替换；注释行保持原样。`reveal` 为显式「显示原文」。
 */
export function maskYamlSource(source: string, reveal: boolean): string {
  if (reveal) return source
  return source.split("\n").map(maskYamlLine).join("\n")
}

export type YamlTokenKind =
  | "plain"
  | "key"
  | "string"
  | "number"
  | "bool"
  | "comment"
  | "punct"

export interface YamlToken {
  text: string
  kind: YamlTokenKind
}

function valueToken(value: string): YamlToken {
  const trimmed = value.trim()
  if (/^(true|false|null)$/.test(trimmed)) return { text: value, kind: "bool" }
  if (/^-?\d+(\.\d+)?$/.test(trimmed)) return { text: value, kind: "number" }
  return { text: value, kind: "string" }
}

/** 简化 YAML 高亮：注释、key、字符串、数字/布尔、标点。 */
export function tokenizeYamlLine(line: string): YamlToken[] {
  if (/^\s*#/.test(line)) return [{ text: line, kind: "comment" }]

  const match = line.match(/^(\s*)(-\s+)?([A-Za-z_][\w.-]*):(.*)$/)
  if (!match) return [{ text: line, kind: "plain" }]

  const [, indent, dash, key, rest] = match
  const tokens: YamlToken[] = []
  if (indent) tokens.push({ text: indent, kind: "plain" })
  if (dash) tokens.push({ text: dash, kind: "punct" })
  tokens.push({ text: key, kind: "key" })
  tokens.push({ text: ":", kind: "punct" })

  const rawValue = rest.replace(/^\s+/, "")
  if (rawValue) {
    tokens.push({ text: " ", kind: "plain" })
    tokens.push(valueToken(rawValue))
  }
  return tokens
}
