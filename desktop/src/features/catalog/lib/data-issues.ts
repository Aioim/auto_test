import type {
  DataGroup,
  DataIssue,
  IssueLevel,
  ParamRow,
} from "../types"

const SECRET_KEYS = new Set([
  "password",
  "passwd",
  "pwd",
  "secret",
  "token",
  "access_token",
  "api_key",
  "apikey",
  "private_key",
])

const PII_KEYS = new Set([
  "email",
  "e_mail",
  "phone",
  "mobile",
  "username",
  "user_name",
  "address",
  "id_card",
  "real_name",
])

export type FieldKind = "plain" | "secret" | "pii"

/** 敏感 key 的统一判断入口：参数行展示、YAML 遮罩都走这里，避免规则漂移。 */
export function isSecretKey(field: string): boolean {
  return SECRET_KEYS.has(field.toLowerCase())
}

export function fieldKind(field: string): FieldKind {
  const key = field.toLowerCase()
  if (SECRET_KEYS.has(key)) return "secret"
  if (PII_KEYS.has(key)) return "pii"
  return "plain"
}

function isFilled(value: unknown): boolean {
  if (value === null || value === undefined) return false
  if (typeof value === "string") return value.trim().length > 0
  if (Array.isArray(value)) return value.length > 0
  if (typeof value === "object") return Object.keys(value as object).length > 0
  return true
}

/** 递归找出嵌套结构里的明文凭据路径，例如 `request_data.password`。 */
export function secretPaths(value: unknown, prefix = ""): string[] {
  if (!value || typeof value !== "object") return []
  const paths: string[] = []
  for (const [key, child] of Object.entries(value as Record<string, unknown>)) {
    const path = prefix ? `${prefix}.${key}` : key
    if (isSecretKey(key) && isFilled(child)) {
      paths.push(path)
    } else if (child && typeof child === "object") {
      paths.push(...secretPaths(child, path))
    }
  }
  return paths
}

// 表格每行都会渲染凭据标记；校验分片更新会触发多次渲染，不能每次都重扫
// 全部参数行。group 对象在验证后会替换，WeakMap 随旧对象一起回收。
const secretCache = new WeakMap<DataGroup, string[]>()

/** group 内出现过的明文凭据路径（去重、稳定顺序）。 */
export function secretFields(group: DataGroup): string[] {
  const cached = secretCache.get(group)
  if (cached) return cached
  const found = new Set<string>()
  group.rows.forEach((row) => {
    secretPaths(row.values).forEach((path) => found.add(path))
  })
  const result = [...found]
  secretCache.set(group, result)
  return result
}

export function issueLevelOf(group: DataGroup): IssueLevel | null {
  if (!group.issuesReady) return null
  if (group.issues.some((issue) => issue.level === "error")) return "error"
  if (group.issues.length) return "warn"
  return null
}

export function issueCount(group: DataGroup): number {
  return group.issuesReady ? group.issues.length : 0
}

function rowLabel(row: ParamRow): string {
  return row.label || `第 ${row.index + 1} 行`
}

/**
 * 静态校验：只报「从 YAML 结构就能确定」的问题，与 `conftest.py` 的规则对齐。
 *
 * 语法 / 重复键 / 10MB 上限由加载器在读取时校验，这里不重复实现，
 * 页面上以「加载器校验」单独说明；字段一致性、参数覆盖、明文凭据、
 * 用例 ID 退化则是本页每天要看的可操作项。
 */
export function analyzeGroup(group: DataGroup): DataIssue[] {
  const issues: DataIssue[] = []

  if (!group.rows.length) {
    issues.push({
      code: "empty-group",
      level: "error",
      message: "group 为空；加载器会直接报 usage error（不允许空组）",
    })
  }

  for (const row of group.rows) {
    const keys = Object.keys(row.values)
    const missing = group.fields.filter((field) => !keys.includes(field))
    const extra = keys.filter((field) => !group.fields.includes(field))
    if (missing.length || extra.length) {
      const detail = [
        missing.length ? `缺 ${missing.join("、")}` : "",
        extra.length ? `多 ${extra.join("、")}` : "",
      ]
        .filter(Boolean)
        .join("；")
      issues.push({
        code: "field-mismatch",
        level: "error",
        message: `「${rowLabel(row)}」字段与组内首行不一致（${detail}）`,
        row: row.index,
      })
    }
  }

  group.bindings.forEach((binding) => {
    const provided = new Set([...binding.params, ...binding.fixtures])
    const missing = group.fields.filter((field) => !provided.has(field))
    if (missing.length) {
      issues.push({
        code: "param-mismatch",
        level: "error",
        message: `${binding.testFile}::${binding.testName} 未声明字段 ${missing.join("、")}，收集期会报 missing fixture`,
      })
    }
    binding.unusedFields.forEach((field) => {
      issues.push({
        code: "param-mismatch",
        level: "warn",
        message: `测试函数没有参数 ${field}，该字段会被静默忽略`,
      })
    })
  })

  const secrets = secretFields(group)
  if (secrets.length) {
    issues.push({
      code: "plaintext-secret",
      level: "warn",
      message: `明文凭据：${secrets.join("、")}；建议改成 secret 引用，避免把演示写法带进真实数据`,
    })
  }

  if (!group.fields.includes("desc") && !group.fields.includes("id")) {
    issues.push({
      code: "missing-identity",
      level: "warn",
      message: "缺少 desc / id；pytest case id 会退化为 group_序号，失败后不好定位",
    })
  }

  return issues
}

/** 重新计算校验结果（本地草稿 / 运行「校验」时使用）。 */
export function withIssues(group: DataGroup): DataGroup {
  const secretPaths = secretFields(group)
  return {
    ...group,
    issues: analyzeGroup(group),
    issuesReady: true,
    secretPaths,
  }
}

/** 邮箱 / 用户名等 PII 的脱敏预览。 */
function maskPii(value: string): string {
  if (value.includes("@")) {
    const [name, domain] = value.split("@")
    return `${name.slice(0, 1)}***@${domain}`
  }
  if (value.length <= 2) return "**"
  return `${value.slice(0, 1)}***${value.slice(-1)}`
}

const MASK = "••••••"

/** 值 → 单行文本；凭据与 PII 默认脱敏，`reveal` 为显式「显示原文」。 */
export function displayValue(
  field: string,
  value: unknown,
  reveal: boolean
): string {
  if (value === null || value === undefined) return "null"
  const kind = fieldKind(field)
  if (kind === "secret" && !reveal) return MASK
  if (kind === "pii" && !reveal && typeof value === "string") {
    return maskPii(value)
  }
  if (typeof value === "string") return value
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value)
  }
  return JSON.stringify(redactDeep(value, reveal))
}

/** 嵌套对象展示时同样遮住密码等凭据与 PII 字段。 */
export function redactDeep(value: unknown, reveal: boolean): unknown {
  if (Array.isArray(value)) {
    return value.map((item) => redactDeep(item, reveal))
  }
  if (value && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value as Record<string, unknown>).map(([key, child]) => {
        if (!reveal) {
          if (isSecretKey(key)) return [key, MASK]
          if (PII_KEYS.has(key.toLowerCase()) && typeof child === "string") {
            return [key, maskPii(child)]
          }
        }
        return [key, redactDeep(child, reveal)]
      })
    )
  }
  return value
}
