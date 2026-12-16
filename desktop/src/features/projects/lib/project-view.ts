/**
 * 项目配置页的纯展示逻辑。
 *
 * 这一页要回答四个问题：我在哪个项目、它用什么运行环境、它能读写哪些目录、
 * 哪里出了问题。答案分别来自 `project.info`（运行时事实）与 `project.validate`
 * （逐项检查）。这里只负责把载荷整理成可以直接渲染的形状，不碰 React、不发
 * IPC，因此可以用一个 node 测试覆盖。
 *
 * 检查项的 `name` 是宿主的稳定契约（`root` / `projectFile` / `engine` /
 * `tool:<名>` / `root:<id>` / `roots` / `git`），分组只看名字前缀，不解析
 * message 文案——文案改了不该影响页面结构。
 */

export type CheckTone = "ok" | "warn" | "error"

/** 检查项归属，决定页面分组标题。 */
export type CheckKind = "project" | "engine" | "tool" | "root" | "git" | "other"

export interface ProjectCheck {
  name: string
  kind: CheckKind
  /** `root:<id>` 检查对应的根 id；其余为 null。 */
  rootId: string | null
  tone: CheckTone
  message: string
  detail: string | null
}

/** `project.validate` 原始检查项（跨 IPC，字段不可信）。 */
export interface RawProjectCheck {
  name?: unknown
  status?: unknown
  ok?: unknown
  message?: unknown
  detail?: unknown
}

export interface CheckSummary {
  total: number
  ok: number
  warn: number
  error: number
  /** 整体结论：有 error 就是 error，有 warn 就是 warn，否则 ok。 */
  tone: CheckTone
}

const CHECK_KINDS: CheckKind[] = ["project", "engine", "tool", "root", "git", "other"]

function toneOf(raw: RawProjectCheck): CheckTone {
  if (raw.status === "ok" || raw.status === "warn" || raw.status === "error") {
    return raw.status
  }
  if (typeof raw.ok === "boolean") return raw.ok ? "ok" : "error"
  return "warn"
}

export function checkKindOf(name: string): CheckKind {
  // `roots`（复数）是「没有声明任何根」的整体提示，不是某个根。
  if (name === "root" || name === "roots" || name === "projectFile") return "project"
  if (name === "engine") return "engine"
  if (name === "git") return "git"
  if (name.startsWith("tool:")) return "tool"
  if (name.startsWith("root:")) return "root"
  return "other"
}

export function normalizeChecks(
  raw: readonly RawProjectCheck[] | null | undefined
): ProjectCheck[] {
  if (!Array.isArray(raw)) return []
  const checks: ProjectCheck[] = []
  for (const item of raw) {
    if (!item || typeof item !== "object") continue
    const name = typeof item.name === "string" ? item.name.trim() : ""
    if (!name) continue
    const kind = checkKindOf(name)
    checks.push({
      name,
      kind,
      rootId: kind === "root" ? name.slice("root:".length) : null,
      tone: toneOf(item),
      message: typeof item.message === "string" ? item.message : "",
      detail: typeof item.detail === "string" && item.detail ? item.detail : null,
    })
  }
  return checks
}

export function summarizeChecks(checks: readonly ProjectCheck[]): CheckSummary {
  let ok = 0
  let warn = 0
  let error = 0
  for (const check of checks) {
    if (check.tone === "ok") ok += 1
    else if (check.tone === "warn") warn += 1
    else error += 1
  }
  return {
    total: checks.length,
    ok,
    warn,
    error,
    tone: error > 0 ? "error" : warn > 0 ? "warn" : "ok",
  }
}

/** 按分组切分（保持宿主给出的顺序），空分组不出现。 */
export function groupChecks(
  checks: readonly ProjectCheck[]
): { kind: CheckKind; checks: ProjectCheck[] }[] {
  return CHECK_KINDS.map((kind) => ({
    kind,
    checks: checks.filter((check) => check.kind === kind),
  })).filter((group) => group.checks.length > 0)
}

/** 某个根的检查结论；还没体检过时为 null（页面据此显示「未检查」）。 */
export function rootTone(
  checks: readonly ProjectCheck[],
  rootId: string
): CheckTone | null {
  const found = checks.find((check) => check.kind === "root" && check.rootId === rootId)
  return found ? found.tone : null
}

// ---------------------------------------------------------------- 根分组

export const KIND_ORDER = ["code", "testCase", "testData"] as const

export const KIND_LABEL: Record<string, string> = {
  code: "代码",
  testCase: "用例",
  testData: "数据",
}

export const KIND_HINT: Record<string, string> = {
  code: "被测系统 / SDK 源码。引擎声明可写时，编辑器才允许在这里保存。",
  testCase: "pytest / Playwright 等用例目录，用例页与运行中心读这里。",
  testData: "YAML / JSON / CSV 等测试数据目录，数据页读这里。",
}

export interface RootGroup<T> {
  kind: string
  label: string
  hint: string
  roots: T[]
}

/**
 * 按用途分组，顺序固定为 代码 → 用例 → 数据（README 与设计文档的统一顺序），
 * 未知 kind 排在最后，保证页面顺序不随配置里的书写顺序抖动。
 */
const KNOWN_ROOT_KINDS: ReadonlySet<string> = new Set(KIND_ORDER)

export function groupRoots<T extends { kind: string }>(
  roots: readonly T[]
): RootGroup<T>[] {
  const unknownKinds = roots
    .map((root) => root.kind)
    .filter((kind) => !KNOWN_ROOT_KINDS.has(kind))
  const unique = Array.from(new Set<string>([...KIND_ORDER, ...unknownKinds]))
  return unique
    .map((kind) => ({
      kind,
      label: KIND_LABEL[kind] ?? kind,
      hint: KIND_HINT[kind] ?? "未知用途的根。",
      roots: roots.filter((root) => root.kind === kind),
    }))
    .filter((group) => group.roots.length > 0)
}

/** 根的展示路径：根就是项目根时写 `.`，否则写项目相对路径。 */
export function rootRelativeLabel(relative: string | null | undefined): string {
  const text = (relative ?? "").trim()
  return text === "" ? "." : text
}

// ---------------------------------------------------------------- 运行状态

/**
 * 项目是否能用内置 pytest 引擎运行。
 *
 * 引擎是应用级能力，不再是项目配置的一部分：项目只要配置了根（或目录里
 * 有 pytest 证据），打开就自动使用随包引擎，无需绑定、注册或确认信任。
 */
export type RuntimeState =
  /** 项目有可用引擎，可以分析、运行与编辑。 */
  | "ready"
  /** 已配置根，但应用随包引擎不可用：只读。 */
  | "no-engine"
  /** 没有配置根，也没有 pytest 证据：只读。 */
  | "readonly"
  /** 没有打开任何项目。 */
  | "no-project"

export interface RuntimeInput {
  engine: { id: string } | null
  roots?: readonly unknown[]
}

export function runtimeState(project: RuntimeInput | null): RuntimeState {
  if (!project) return "no-project"
  if (project.engine) return "ready"
  return project.roots && project.roots.length > 0 ? "no-engine" : "readonly"
}

export const RUNTIME_HINT: Record<RuntimeState, string> = {
  ready: "",
  "no-engine":
    "项目已配置根，但应用内置的 pytest 引擎不可用：当前以只读方式打开，请检查应用安装或重新打开项目。",
  readonly:
    "当前目录没有可识别的 pytest 用例，也没有配置根：以只读方式打开。在「项目配置」里添加根后即可使用内置引擎。",
  "no-project": "还没有打开项目。",
}

// ---------------------------------------------------------------- 时间

function pad(value: number): string {
  return value < 10 ? `0${value}` : String(value)
}

/**
 * 打开时间的人性化展示。
 *
 * 跨机器/跨时区读到的 ISO 时间只按本地时区解释：今天/昨天带时刻，一周内
 * 写「N 天前」，更久只写日期——比一串 ISO 更容易扫读。无法解析时返回空串，
 * 页面据此隐藏这一项，不显示 `Invalid Date`。
 */
export function formatOpenedAt(iso: string | null | undefined, now: Date = new Date()): string {
  if (!iso) return ""
  const at = new Date(iso)
  if (Number.isNaN(at.getTime())) return ""
  const startOfDay = (date: Date) =>
    new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime()
  const days = Math.round((startOfDay(now) - startOfDay(at)) / 86_400_000)
  const time = `${pad(at.getHours())}:${pad(at.getMinutes())}`
  if (days === 0) return `今天 ${time}`
  if (days === 1) return `昨天 ${time}`
  if (days > 1 && days < 7) return `${days} 天前`
  return `${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())}`
}

// ---------------------------------------------------------------- 配置编辑

/** 根的用途选项；顺序与页面展示一致（用例 → 数据 → 代码）。 */
export const ROOT_KIND_OPTIONS = [
  { value: "testCase", label: "用例" },
  { value: "testData", label: "数据" },
  { value: "code", label: "代码" },
] as const

const ROOT_ID_RE = /^[a-z][a-z0-9._-]{0,31}$/
const DRIVE_RE = /^[a-zA-Z]:/

/** 配置编辑器里的一行根；`key` 只用于 React 列表身份，不参与保存。 */
export interface ConfigRootDraft {
  key: string
  id: string
  kind: string
  path: string
}

export type DraftField = "id" | "kind" | "path"

export interface DraftError {
  key: string
  field: DraftField
  message: string
}

let draftSeq = 0

function nextKey(): string {
  draftSeq += 1
  return `root-draft-${draftSeq}`
}

/** 已保存配置 → 编辑行。 */
export function configRootDrafts(
  config: { roots: readonly { id: string; kind: string; path: string }[] } | null
): ConfigRootDraft[] {
  if (!config) return []
  return config.roots.map((root, index) => ({
    key: `saved-${index}-${root.id}`,
    id: root.id,
    kind: root.kind,
    path: root.path,
  }))
}

/** 新行：id 取一个当前没被占用的默认值，路径留空让用户填。 */
export function newRootDraft(
  existing: readonly ConfigRootDraft[],
  kind: string = "testCase"
): ConfigRootDraft {
  const used = new Set(existing.map((draft) => draft.id.trim()))
  let index = existing.length + 1
  let id = `root${index}`
  while (used.has(id)) {
    index += 1
    id = `root${index}`
  }
  return { key: nextKey(), id, kind, path: "" }
}

/**
 * 修正常见的粘贴形式：反斜杠、重复斜杠、`./`。
 *
 * 只做「用户明显想写成这样」的归一化；`..` 与绝对路径原样保留，交给校验明确拒绝，
 * 避免把 `a/../b` 静默折叠成看着在项目内的路径。
 */
export function normalizeDraftPath(value: string): string {
  const text = value.trim().replace(/\\/g, "/")
  // 什么都没填仍算空（交给「必填」校验）；写成 `.` 或 `./` 表示项目根。
  if (!text) return ""
  const parts = text.split("/").filter((part) => part !== "" && part !== ".")
  return parts.join("/") || "."
}

/**
 * 原生目录选择器在 Windows 上返回 `\\?\E:\...`（长路径前缀）或
 * `\\?\UNC\server\share`；显示和比较前统一还原成常规路径。
 */
export function normalizeNativePath(value: string): string {
  if (value.startsWith("\\\\?\\UNC\\")) return `\\\\${value.slice(8)}`
  if (value.startsWith("\\\\?\\")) return value.slice(4)
  return value
}

/**
 * 两个项目根是否指向同一目录：忽略 Windows verbatim 前缀、斜杠方向、
 * 末尾斜杠和盘符/UNC 大小写，避免宿主返回的 `E:\...` 与状态里的
 * `\\?\E:\...` 被当成两个项目。
 */
export function sameProjectRoot(
  left: string | null | undefined,
  right: string | null | undefined
): boolean {
  if (!left || !right) return false
  const normalize = (value: string) =>
    normalizeNativePath(value.trim()).replace(/\\/g, "/").replace(/\/+$/, "")
  const a = normalize(left)
  const b = normalize(right)
  if (!a || !b) return false
  if (a === b) return true
  const windows = /^[a-zA-Z]:\//.test(a) || a.startsWith("//")
  return windows && a.toLowerCase() === b.toLowerCase()
}

/**
 * 编辑行的字段校验。
 *
 * 规则与宿主的 `normalize_roots` 一一对应（id 正则、kind 枚举、项目相对
 * POSIX 路径、无 ..），所以在页面里能过的配置一定能被重新打开解析。
 */
export function validateRootDrafts(drafts: readonly ConfigRootDraft[]): DraftError[] {
  const errors: DraftError[] = []
  const seen = new Map<string, string>()
  for (const draft of drafts) {
    const id = draft.id.trim()
    if (!id) {
      errors.push({ key: draft.key, field: "id", message: "根 id 必填" })
    } else if (!ROOT_ID_RE.test(id)) {
      errors.push({
        key: draft.key,
        field: "id",
        message: "小写字母开头，可用 a-z 0-9 . _ -，最长 32 位",
      })
    } else if (seen.has(id)) {
      errors.push({ key: draft.key, field: "id", message: `根 id 重复：${id}` })
    } else {
      seen.set(id, draft.key)
    }

    if (!ROOT_KIND_OPTIONS.some((option) => option.value === draft.kind)) {
      errors.push({ key: draft.key, field: "kind", message: "未知的根类型" })
    }

    const path = draft.path.trim()
    if (!path) {
      errors.push({ key: draft.key, field: "path", message: "路径必填" })
    } else if (path.includes("\\")) {
      errors.push({ key: draft.key, field: "path", message: "用 / 分隔，不要用 \\" })
    } else if (path.startsWith("/") || DRIVE_RE.test(path)) {
      errors.push({ key: draft.key, field: "path", message: "必须是项目相对路径" })
    } else if (path.split("/").some((part) => part === "..")) {
      errors.push({ key: draft.key, field: "path", message: "不能包含 .." })
    }
  }
  return errors
}

/** 按行归并错误，渲染时每行取自己的错误。 */
export function draftErrorsByKey(
  errors: readonly DraftError[]
): Record<string, Partial<Record<DraftField, string>>> {
  const map: Record<string, Partial<Record<DraftField, string>>> = {}
  for (const error of errors) {
    map[error.key] = { ...map[error.key], [error.field]: error.message }
  }
  return map
}

/** 保存时提交的根（trim + 归一化）。 */
export function draftRoots(
  drafts: readonly ConfigRootDraft[]
): { id: string; kind: string; path: string }[] {
  return drafts.map((draft) => ({
    id: draft.id.trim(),
    kind: draft.kind,
    path: normalizeDraftPath(draft.path),
  }))
}

/** 是否有未保存的改动（根的顺序 / 内容）。 */
export function draftsDirty(
  drafts: readonly ConfigRootDraft[],
  config: { roots: readonly { id: string; kind: string; path: string }[] } | null
): boolean {
  const saved = config?.roots ?? []
  if (saved.length !== drafts.length) return true
  return drafts.some((draft, index) => {
    const target = saved[index]
    return (
      draft.id.trim() !== target.id ||
      draft.kind !== target.kind ||
      normalizeDraftPath(draft.path) !== target.path
    )
  })
}
