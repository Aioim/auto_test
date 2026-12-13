import type { DataGroup, TestBinding } from "../types"
// 显式 `.ts`：这个模块要被 `node --experimental-strip-types` 直接跑测试。
import { isSecretKey } from "./data-issues.ts"

const MASK = "••••••"

/** YAML 的 key 可以是裸词，也可以带引号（`"password": x`）。 */
const KEY_TEXT = String.raw`"[^"]+"|'[^']+'|[A-Za-z_][\w.-]*`

/** 行内对象 / 数组里的 `key: value` 对，用于遮罩内联凭据。 */
const INLINE_PAIR = new RegExp(
  `(${KEY_TEXT})\\s*:\\s*("[^"]*"|'[^']*'|[^,{}\\[\\]\\s]+)`,
  "g"
)

/** 行首 `key:`（可带 `- ` 序列前缀）。 */
const KEY_LINE = new RegExp(`^(\\s*(?:-\\s+)?)(${KEY_TEXT})(\\s*:\\s*)(.*)$`)

/** 块标量头：`|` / `>`，可带 chomping（`-`/`+`）与缩进指示数字。 */
const BLOCK_VALUE = /^[|>][+-]?\d*$/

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
    const line = lines[index]
    if (TOP_LEVEL_KEY.test(line)) {
      endIndex = index - 1
      break
    }
    // 顶格注释紧挨着下一个组时，它是下一段的标题（`# 订单组` 后跟 `orders:`），
    // 不属于当前组。只看「注释块后面确实是下一个组」的情况，组内注释不受影响。
    if (/^#/.test(line)) {
      let probe = index
      while (
        probe < lines.length &&
        (/^#/.test(lines[probe]) || lines[probe].trim() === "")
      ) {
        probe += 1
      }
      if (probe < lines.length && TOP_LEVEL_KEY.test(lines[probe])) {
        endIndex = index - 1
        break
      }
    }
  }
  // 末尾空行不算组内容；高亮和复制都不应该带上一大段空白。
  while (endIndex > startIndex && lines[endIndex].trim() === "") {
    endIndex -= 1
  }
  return { start: startIndex + 1, end: endIndex + 1 }
}

/** 去掉 key 两端的引号（`"password"` → `password`），用于命中凭据表。 */
function bareKey(keyText: string): string {
  const quote = keyText[0]
  if ((quote === '"' || quote === "'") && keyText.length >= 2) {
    return keyText.slice(1, -1)
  }
  return keyText
}

function maskInlineSecrets(line: string): string {
  return line.replace(INLINE_PAIR, (full, keyText: string) =>
    isSecretKey(bareKey(keyText)) ? `${keyText}: ${JSON.stringify(MASK)}` : full
  )
}

function maskYamlLine(line: string): string {
  // 行尾 `\r` 会让 `(.*)$` 匹配不上（`.` 不吃 CR），先摘掉再补回。
  const cr = line.endsWith("\r") ? "\r" : ""
  const text = cr ? line.slice(0, -1) : line
  if (/^\s*#/.test(text)) return line

  const match = text.match(KEY_LINE)
  if (!match) return maskInlineSecrets(text) + cr

  const [, prefix, keyText, , rest] = match
  if (!isSecretKey(bareKey(keyText))) return maskInlineSecrets(text) + cr
  if (!rest.trim() || rest.trim().startsWith("#")) return maskInlineSecrets(text) + cr
  // 块标量（`password: |`）的头行同样换成一个普通标量；正文由 maskYamlSource
  // 按缩进逐行遮掉，否则头行写着「已遮罩」、正文却是明文。
  return `${prefix}${keyText}: ${JSON.stringify(MASK)}${cr}`
}

function leadingSpaces(text: string): number {
  const match = /^ */.exec(text)
  return match ? match[0].length : 0
}

/**
 * 遮罩完整 YAML 源里的明文凭据。
 *
 * 行首 key（裸词或带引号）、嵌套 key、`request_data: { password: "..." }`
 * 这类内联对象、以及 `password: |` 的块标量正文都会被替换；注释行保持原样。
 * 只替换内容、不增删行：只读视图的行号与 findGroupRange 的范围都依赖行号。
 * `reveal` 为显式「显示原文」。
 */
export function maskYamlSource(source: string, reveal: boolean): string {
  if (reveal) return source
  const out: string[] = []
  // >= 0 表示正在遮一个块标量的正文；值是头部行首缩进，正文必须比它更深。
  let blockIndent = -1
  for (const line of source.split("\n")) {
    const cr = line.endsWith("\r") ? "\r" : ""
    const text = cr ? line.slice(0, -1) : line
    const blank = text.trim() === ""
    const indent = leadingSpaces(text)
    if (blockIndent >= 0) {
      if (blank) {
        out.push(line)
        continue
      }
      if (indent > blockIndent) {
        out.push(`${" ".repeat(indent)}${MASK}${cr}`)
        continue
      }
      blockIndent = -1
    }
    const header = text.match(KEY_LINE)
    if (
      header &&
      isSecretKey(bareKey(header[2])) &&
      BLOCK_VALUE.test(header[4].trim())
    ) {
      blockIndent = leadingSpaces(header[1])
    }
    out.push(maskYamlLine(line))
  }
  return out.join("\n")
}

/**
 * 文件里是否有会被遮罩的明文凭据行。
 *
 * 数据页现在默认就是编辑器（读写磁盘原文）；这个函数只用于判断「文件里是否有
 * 明文凭据」——决定「当前组」只读片段是否提供「显示原文」开关。
 */
export function hasPlaintextSecrets(source: string): boolean {
  return maskYamlSource(source, false) !== source
}
