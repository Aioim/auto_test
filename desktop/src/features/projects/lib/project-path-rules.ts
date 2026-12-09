/**
 * 项目路径配置的领域模型与校验规则。
 *
 * 这一层刻意不依赖 React / DOM / localStorage：
 * - 页面与仓库层共用同一套字段、枚举与校验文案；
 * - 可以脱离 UI 直接跑单测（`desktop/tests/project-path-rules.test.ts`）；
 * - 存储层只负责序列化，不自行猜测“什么算合法”。
 *
 * 设计约定（详见 docs/project-path-config-design.md）：
 * - 项目配置只保存「路径」本身，代码语言 / 测试框架 / 数据格式不落库，
 *   由桌面端扫描目录后自动识别（见 `path_inspect.rs`）；
 * - `project.id` 全局唯一；
 * - `path.id` 全局唯一，`path.projectId` 指向所属项目；
 * - `path.kind` 是路径用途：code / testData / testCase；
 * - 同一项目、同一 kind 下，`name` 与规范化后的 `path` 都不允许重复；
 * - 不同 kind 之间允许出现相同路径（例如同一个目录既放数据又放用例）。
 */

export const PATH_KINDS = ["code", "testData", "testCase"] as const
export type PathKind = (typeof PATH_KINDS)[number]

export const PATH_KIND_LABEL: Record<PathKind, string> = {
  code: "代码路径",
  testData: "测试数据路径",
  testCase: "测试用例路径",
}

export const PATH_KIND_DESCRIPTION: Record<PathKind, string> = {
  code: "被测系统或测试框架的源码目录，可分别登记前端、后端、SDK 等。",
  testData: "YAML / JSON / CSV 等测试数据目录，保存后自动识别数据格式。",
  testCase: "pytest / Playwright 等用例目录，保存后自动识别测试框架。",
}

/** 自动识别状态：ok 有结果；warning 目录可读但没识别到对应类型；error 路径不可用。 */
export const INSPECTION_STATUSES = ["ok", "warning", "error"] as const
export type InspectionStatus = (typeof INSPECTION_STATUSES)[number]

export interface DetectionTag {
  /** 稳定 id，例如 python / pytest / yaml。 */
  id: string
  /** 展示名，例如 Python / pytest / YAML。 */
  label: string
  /** 命中的文件数；清单文件命中也记 1。 */
  fileCount: number
  /** 相对被扫描目录的证据路径。 */
  evidence: string[]
}

/** 一次目录扫描的结果。只在内存里保存，不写进项目配置。 */
export interface PathInspection {
  status: InspectionStatus
  checkedAt: string
  resolvedPath: string
  exists: boolean
  isDirectory: boolean
  fileCount: number
  truncated: boolean
  languages: DetectionTag[]
  frameworks: DetectionTag[]
  dataFormats: DetectionTag[]
  warnings: string[]
  message: string
}

/** 字段上限集中在这里，校验、UI 提示和存储清洗共用一份。 */
export const PROJECT_NAME_MAX = 60
export const PROJECT_ROOT_MAX = 1024
export const PATH_NAME_MAX = 60
export const PATH_VALUE_MAX = 1024
export const DESCRIPTION_MAX = 200
export const MAX_PROJECTS = 50
export const MAX_PATHS_PER_KIND = 50
export const MAX_DETECTION_TAGS = 12
export const MAX_EVIDENCE_ITEMS = 4
export const MAX_INSPECTION_WARNINGS = 10

/** 文档版本。v1 曾把 language / format / framework 存在路径上，v2 改为自动识别。 */
export const PROJECT_CONFIG_SCHEMA_VERSION = 2
const SUPPORTED_SCHEMA_VERSIONS = new Set<number>([1, 2])

export interface PathBase {
  /** 全局唯一，`path_<uuid>`；编辑时保持不变。 */
  id: string
  /** 所属项目 id；与包含它的 `project.id` 必须一致。 */
  projectId: string
  kind: PathKind
  /** 项目 + 类型内唯一的展示名。 */
  name: string
  /** 已规范化（统一 `/`、去掉末尾 `/` 与 `.`）的绝对或相对路径。 */
  path: string
  /**
   * 相对路径的解析基准。
   *
   * 空字符串表示项目根目录；绝对路径表示项目外 / 另一个模块的基准目录。
   * 绝对 `path` 不受它影响。
   */
  basePath: string
  description: string
  enabled: boolean
  createdAt: string
  updatedAt: string
}

/**
 * 一条项目路径。
 *
 * 语言、框架与数据格式由自动识别提供，不属于持久化字段：同一路径的目录内容
 * 随时会变，存一份过期结论比每次重新扫描更糟。
 */
export type ProjectPath = PathBase

export interface Project {
  /** 全局唯一，`prj_<uuid>`。 */
  id: string
  /** 工作区内唯一（大小写不敏感）。 */
  name: string
  /** `"."` 表示以当前工作区为根；其余为绝对路径或项目相对路径。 */
  rootPath: string
  description: string
  createdAt: string
  updatedAt: string
  /** 该项目下的全部路径；归属关系由嵌套结构 + projectId 双重表达。 */
  paths: ProjectPath[]
}

export interface ProjectConfigDocument {
  schemaVersion: typeof PROJECT_CONFIG_SCHEMA_VERSION
  activeProjectId: string | null
  projects: Project[]
  updatedAt: string
}

/** 表单提交的原始项目数据；`description` 可省略。 */
export interface ProjectDraft {
  name: string
  rootPath: string
  description?: string
}

/** 校验通过后的项目数据：字段已 trim、路径已规范化。 */
export interface ProjectInput {
  name: string
  rootPath: string
  description: string
}

/** 表单里的路径草稿：类型 + 路径数据，没有手工填写的语言 / 格式字段。 */
export interface ProjectPathDraft {
  kind: PathKind
  name: string
  path: string
  /** 空字符串 / 省略表示项目根目录；绝对路径表示独立基准。 */
  basePath?: string
  description?: string
  enabled?: boolean
}

/** 校验通过后的路径数据。 */
export interface ProjectPathInput {
  kind: PathKind
  name: string
  path: string
  basePath: string
  description: string
  enabled: boolean
}

/** 字段名 → 中文错误；`_form` 表示不属于具体字段的整体错误。 */
export type FieldErrors = Record<string, string>

export type ValidationResult<T> =
  | { ok: true; value: T }
  | { ok: false; errors: FieldErrors }

export interface DocumentLoadResult {
  document: ProjectConfigDocument
  /** 加载时的自动修复记录；空数组表示原样通过。 */
  warnings: string[]
}

// 控制字符是这里的校验目标（路径 / 名称不允许换行等），不是误匹配。
// eslint-disable-next-line no-control-regex
const CONTROL_CHARS = /[\u0000-\u001f\u007f]/
// eslint-disable-next-line no-control-regex
const CONTROL_CHARS_GLOBAL = /[\u0000-\u001f\u007f]/g
/** 说明允许换行（textarea），只拒绝其余控制字符。 */
// eslint-disable-next-line no-control-regex
const DESCRIPTION_CONTROL_CHARS = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/
const DESCRIPTION_CONTROL_CHARS_GLOBAL =
  // eslint-disable-next-line no-control-regex
  /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g
/** 跨平台最稳妥的限制：Windows 文件名非法字符 + 路径分隔符之外的控制字符。 */
const WINDOWS_INVALID_CHARS = /[<>"|?*]/

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

function asString(value: unknown): string {
  return typeof value === "string" ? value : ""
}

function isOneOf<T extends string>(value: unknown, list: readonly T[]): value is T {
  return typeof value === "string" && (list as readonly string[]).includes(value)
}

export function isPathKind(value: unknown): value is PathKind {
  return isOneOf(value, PATH_KINDS)
}

export function isInspectionStatus(value: unknown): value is InspectionStatus {
  return isOneOf(value, INSPECTION_STATUSES)
}

/**
 * 规范化路径：统一 `/`、折叠重复分隔符、去掉空段与 `.` 段、去掉末尾 `/`。
 * 单独写 `.` 时保留为 `.`，表示项目根目录本身。
 *
 * 保留 `..` 段，交给 `pathValueError()` 明确拒绝——静默折叠会让
 * `a/../b` 这种“看起来在项目内、实际可能越界”的输入悄悄通过。
 */
export function normalizePathValue(raw: string): string {
  const trimmed = raw.trim()
  if (!trimmed) return ""
  // 路径本身也可以指向项目根目录；项目根字段与路径字段共用这一约定。
  if (trimmed === "." || trimmed === "./" || trimmed === ".\\") return "."
  const value = trimmed.replace(/\\/g, "/")

  let prefix = ""
  if (value.startsWith("//")) prefix = "//"
  else if (value.startsWith("/")) prefix = "/"

  const rest = value
    .slice(prefix.length)
    .replace(/\/+/g, "/")
    .replace(/^\/+|\/+$/g, "")

  const segments = rest.split("/").filter((segment) => segment !== "" && segment !== ".")
  const joined = segments.join("/")
  if (!joined) return prefix
  // `C:` 是盘符根，补回 `/`，否则会被当成相对路径。
  if (/^[A-Za-z]:$/.test(joined)) return `${joined}/`
  return prefix + joined
}

/** 项目根路径允许单独写 `"."`，表示“当前工作区”。 */
export function normalizeProjectRootValue(raw: string): string {
  const trimmed = raw.trim()
  if (trimmed === "." || trimmed === "./" || trimmed === ".\\") return "."
  return normalizePathValue(trimmed)
}

/** 路径查重键：大小写不敏感 + 分隔符不敏感。 */
export function pathIdentity(raw: string): string {
  return normalizePathValue(raw).toLowerCase()
}

/** 判断一个已规范化路径是否是绝对路径（含盘符、POSIX、UNC）。 */
export function isAbsolutePathValue(value: string): boolean {
  return value.startsWith("/") || /^[A-Za-z]:\//.test(value)
}

/**
 * 解析后的路径身份。
 *
 * 绝对路径直接用自身；相对路径先拼上独立的 `basePath`，没有基准时拼项目根。
 * 这样「basePath=D:/shared + fixtures」与「D:/shared/fixtures」会被识别为同一条。
 */
export function resolvePathIdentity(
  project: Pick<Project, "rootPath">,
  basePath: string,
  path: string
): string {
  if (isAbsolutePathValue(path)) return pathIdentity(path)
  const base = basePath || project.rootPath
  if (!base || base === ".") return pathIdentity(path)
  return pathIdentity(`${base.replace(/\/+$/, "")}/${path}`)
}

/**
 * 校验一个**已规范化**的路径值。
 *
 * 规则：
 * - 非空、≤ 1024 字符、无控制字符；
 * - 不允许 `< > " | ? *`；冒号只允许出现在盘符后；
 * - 不允许文件系统根目录；
 * - 不允许任何 `..` 段（相对路径因此不会越过项目根）。
 */
export function pathValueError(value: string): string | null {
  if (!value) return "路径不能为空"
  if (value.length > PATH_VALUE_MAX) return `路径不能超过 ${PATH_VALUE_MAX} 个字符`
  if (CONTROL_CHARS.test(value)) return "路径不能包含换行等控制字符"
  if (WINDOWS_INVALID_CHARS.test(value)) return '路径不能包含 < > " | ? * 等字符'

  const withoutDrive = /^[A-Za-z]:\//.test(value) ? value.slice(2) : value
  if (withoutDrive.includes(":")) return "冒号只能出现在盘符后（如 C:/repo）"

  if (value === "/" || value === "//" || /^[A-Za-z]:\/$/.test(value)) {
    return "不能直接使用文件系统根目录"
  }
  if (value.split("/").includes("..")) {
    return "路径不能包含 ..（相对路径不能越过项目根目录）"
  }
  return null
}

/**
 * 校验项目表单。
 *
 * @param projects 当前工作区内的全部项目（用于查重）
 * @param currentProjectId 编辑时传项目自身 id，避免和自己重名
 */
export function validateProjectInput(
  draft: ProjectDraft,
  projects: readonly Project[],
  currentProjectId?: string
): ValidationResult<ProjectInput> {
  const errors: FieldErrors = {}

  if (!currentProjectId && projects.length >= MAX_PROJECTS) {
    errors._form = `工作区内最多配置 ${MAX_PROJECTS} 个项目`
  }

  const name = draft.name.trim()
  if (!name) {
    errors.name = "请填写项目名称"
  } else if (name.length > PROJECT_NAME_MAX) {
    errors.name = `项目名称不能超过 ${PROJECT_NAME_MAX} 个字符`
  } else if (CONTROL_CHARS.test(name)) {
    errors.name = "项目名称不能包含换行等控制字符"
  } else if (
    projects.some(
      (project) =>
        project.id !== currentProjectId &&
        project.name.toLowerCase() === name.toLowerCase()
    )
  ) {
    errors.name = "工作区内已存在同名项目"
  }

  const rawRoot = draft.rootPath.trim()
  const rootPath = normalizeProjectRootValue(rawRoot)
  if (!rootPath) {
    errors.rootPath = "请填写项目根路径"
  } else if (rootPath.length > PROJECT_ROOT_MAX) {
    errors.rootPath = `项目根路径不能超过 ${PROJECT_ROOT_MAX} 个字符`
  } else if (rootPath !== ".") {
    const rootError = pathValueError(rootPath)
    if (rootError) errors.rootPath = rootError
  }

  const description = (draft.description ?? "").trim()
  if (description.length > DESCRIPTION_MAX) {
    errors.description = `说明不能超过 ${DESCRIPTION_MAX} 个字符`
  } else if (DESCRIPTION_CONTROL_CHARS.test(description)) {
    errors.description = "说明不能包含控制字符"
  }

  if (Object.keys(errors).length > 0) return { ok: false, errors }
  return { ok: true, value: { name, rootPath, description } }
}

/**
 * 校验路径表单。
 *
 * 查重范围是「同一项目 + 同一 kind」：不同类型可以指向同一目录，
 * 同一类型下名称与路径都必须唯一，避免列表里出现无法区分的两条记录。
 * 语言 / 框架 / 数据格式不在这里校验：它们由保存后的目录扫描自动识别。
 *
 * @param currentPathId 编辑时传路径自身 id，避免和自己重名 / 重路径
 */
export function validatePathInput(
  draft: ProjectPathDraft,
  project: Project,
  currentPathId?: string
): ValidationResult<ProjectPathInput> {
  const kind = draft.kind
  if (!isPathKind(kind)) {
    return { ok: false, errors: { _form: "未知的路径类型" } }
  }

  const errors: FieldErrors = {}
  const others = project.paths.filter(
    (path) => path.kind === kind && path.id !== currentPathId
  )

  if (!currentPathId && others.length >= MAX_PATHS_PER_KIND) {
    errors._form = `同一项目下${PATH_KIND_LABEL[kind]}最多 ${MAX_PATHS_PER_KIND} 条`
  }

  const name = draft.name.trim()
  if (!name) {
    errors.name = "请填写路径名称"
  } else if (name.length > PATH_NAME_MAX) {
    errors.name = `路径名称不能超过 ${PATH_NAME_MAX} 个字符`
  } else if (CONTROL_CHARS.test(name)) {
    errors.name = "路径名称不能包含换行等控制字符"
  } else if (others.some((path) => path.name.toLowerCase() === name.toLowerCase())) {
    errors.name = `同一项目下${PATH_KIND_LABEL[kind]}名称重复`
  }

  const path = normalizePathValue(draft.path)
  const basePath = normalizePathValue(draft.basePath ?? "")
  if (basePath) {
    if (!isAbsolutePathValue(basePath)) {
      errors.basePath = "基准目录必须是绝对路径"
    } else {
      const baseError = pathValueError(basePath)
      if (baseError) errors.basePath = baseError
    }
  }

  const pathError = pathValueError(path)
  if (pathError) {
    errors.path = pathError
  } else if (!errors.basePath) {
    const identity = resolvePathIdentity(project, basePath, path)
    const duplicate = others.find(
      (item) =>
        resolvePathIdentity(project, item.basePath, item.path) === identity
    )
    if (duplicate) {
      const displayBase = basePath || project.rootPath
      const display =
        isAbsolutePathValue(path) || displayBase === "."
          ? path
          : `${displayBase.replace(/\/+$/, "")}/${path}`
      errors.path = `同一项目下已存在相同的${PATH_KIND_LABEL[kind]}：${display}`
    }
  }

  const description = (draft.description ?? "").trim()
  if (description.length > DESCRIPTION_MAX) {
    errors.description = `说明不能超过 ${DESCRIPTION_MAX} 个字符`
  } else if (DESCRIPTION_CONTROL_CHARS.test(description)) {
    errors.description = "说明不能包含控制字符"
  }

  if (Object.keys(errors).length > 0) return { ok: false, errors }

  return {
    ok: true,
    value: {
      kind,
      name,
      path,
      basePath,
      description,
      enabled: typeof draft.enabled === "boolean" ? draft.enabled : true,
    },
  }
}

/** 当前类型应该展示哪一类自动识别标签。 */
export function primaryDetectionTags(
  kind: PathKind,
  inspection: PathInspection | null
): DetectionTag[] {
  if (!inspection) return []
  switch (kind) {
    case "code":
      return inspection.languages
    case "testData":
      return inspection.dataFormats
    case "testCase":
      return inspection.frameworks
  }
}

export const PATH_STATUS_FILTERS = [
  "all",
  "detected",
  "pending",
  "issues",
  "disabled",
] as const
export type PathStatusFilter = (typeof PATH_STATUS_FILTERS)[number]

export const PATH_STATUS_FILTER_LABEL: Record<PathStatusFilter, string> = {
  all: "全部状态",
  detected: "已识别",
  pending: "待检测",
  issues: "有异常",
  disabled: "已停用",
}

export interface PathFilterOptions {
  query?: string
  status?: PathStatusFilter
}

/**
 * 项目配置页的路径筛选。
 *
 * 放在领域层而不是组件里：状态定义与搜索字段（名称 / 路径 / 说明 / 识别标签）
 * 是产品规则，需要单测覆盖，也避免页面里出现第二套判断。
 */
export function filterProjectPaths(
  paths: readonly ProjectPath[],
  inspections: Readonly<Record<string, PathInspection>>,
  options: PathFilterOptions = {}
): ProjectPath[] {
  const status = options.status ?? "all"
  const needle = (options.query ?? "").trim().toLowerCase()

  return paths.filter((path) => {
    const inspection = inspections[path.id] ?? null

    switch (status) {
      case "detected":
        if (inspection?.status !== "ok") return false
        break
      case "pending":
        if (!path.enabled || inspection !== null) return false
        break
      case "issues":
        if (!inspection || inspection.status === "ok") return false
        break
      case "disabled":
        if (path.enabled) return false
        break
      case "all":
        break
    }

    if (!needle) return true

    const tags = inspection
      ? [
          ...inspection.languages,
          ...inspection.frameworks,
          ...inspection.dataFormats,
        ]
      : []
    const haystack = [
      path.name,
      path.path,
      path.basePath,
      path.description,
      inspection?.message ?? "",
      ...tags.flatMap((tag) => [tag.label, tag.id]),
    ]
      .join("\n")
      .toLowerCase()
    return haystack.includes(needle)
  })
}

/**
 * 归一化一次 IPC 扫描结果。
 *
 * Rust 侧已经产出固定结构，但 IPC 是 `unknown`，字段没有编译期约束；
 * 这里逐项收窄，非法标签丢弃，整体结构不成立时返回 null（由调用方转成提示）。
 */
export function normalizeInspection(
  raw: unknown,
  checkedAt = new Date().toISOString()
): PathInspection | null {
  if (!isRecord(raw)) return null
  if (!isInspectionStatus(raw.status)) return null

  const tags = (value: unknown): DetectionTag[] => {
    if (!Array.isArray(value)) return []
    const seen = new Set<string>()
    const result: DetectionTag[] = []
    for (const item of value) {
      if (!isRecord(item)) continue
      const id = asString(item.id).trim()
      const label = asString(item.label).trim()
      if (!id || !label || id.length > 40 || label.length > 60) continue
      if (seen.has(id) || result.length >= MAX_DETECTION_TAGS) continue
      const fileCount = Number(item.fileCount)
      const evidence = Array.isArray(item.evidence)
        ? item.evidence
            .map((entry) => asString(entry).trim())
            .filter((entry) => entry.length > 0 && entry.length <= 300)
            .slice(0, MAX_EVIDENCE_ITEMS)
        : []
      seen.add(id)
      result.push({
        id,
        label,
        fileCount:
          Number.isFinite(fileCount) && fileCount >= 0
            ? Math.min(Math.floor(fileCount), 1_000_000)
            : 0,
        evidence,
      })
    }
    return result
  }

  const warnings = Array.isArray(raw.warnings)
    ? raw.warnings
        .map((warning) => asString(warning).trim())
        .filter((warning) => warning.length > 0 && warning.length <= 300)
        .slice(0, MAX_INSPECTION_WARNINGS)
    : []

  const fileCount = Number(raw.fileCount)

  return {
    status: raw.status,
    checkedAt,
    resolvedPath: asString(raw.resolvedPath).slice(0, PATH_VALUE_MAX),
    exists: raw.exists === true,
    isDirectory: raw.isDirectory === true,
    fileCount:
      Number.isFinite(fileCount) && fileCount >= 0
        ? Math.min(Math.floor(fileCount), 1_000_000)
        : 0,
    truncated: raw.truncated === true,
    languages: tags(raw.languages),
    frameworks: tags(raw.frameworks),
    dataFormats: tags(raw.dataFormats),
    warnings,
    message:
      asString(raw.message).trim().slice(0, 300) || "自动识别未返回说明",
  }
}

function cleanText(value: unknown, max: number): string {
  return asString(value)
    .replace(CONTROL_CHARS_GLOBAL, " ")
    .trim()
    .slice(0, max)
}

function cleanDescription(value: unknown): string {
  return asString(value)
    .replace(DESCRIPTION_CONTROL_CHARS_GLOBAL, " ")
    .trim()
    .slice(0, DESCRIPTION_MAX)
}

function validIsoTime(value: unknown): string | null {
  const text = asString(value)
  if (!text) return null
  const time = Date.parse(text)
  if (Number.isNaN(time)) return null
  return new Date(time).toISOString()
}

function sanitizePath(
  raw: unknown,
  projectId: string,
  projectRoot: string,
  now: string,
  pathIds: Set<string>,
  seenNames: Set<string>,
  seenPaths: Set<string>,
  warnings: string[]
): ProjectPath | null {
  if (!isRecord(raw)) {
    warnings.push(`项目 ${projectId} 下有一条路径不是对象，已跳过`)
    return null
  }

  const kind = raw.kind
  if (!isPathKind(kind)) {
    warnings.push(`项目 ${projectId} 下有一条路径类型未知（${String(kind)}），已跳过`)
    return null
  }

  const id = asString(raw.id).trim()
  if (!id) {
    warnings.push(`项目 ${projectId} 下有一条 ${PATH_KIND_LABEL[kind]}缺少 id，已跳过`)
    return null
  }
  if (pathIds.has(id)) {
    warnings.push(`路径 id ${id} 重复，已跳过后一条`)
    return null
  }

  const name = cleanText(raw.name, PATH_NAME_MAX)
  if (!name) {
    warnings.push(`路径 ${id} 缺少名称，已跳过`)
    return null
  }
  const nameKey = `${kind}:${name.toLowerCase()}`
  if (seenNames.has(nameKey)) {
    warnings.push(`路径名称「${name}」在同类型下重复，已跳过`)
    return null
  }

  const pathValue = normalizePathValue(asString(raw.path))
  const pathError = pathValueError(pathValue)
  if (pathError) {
    warnings.push(`路径「${name}」无效：${pathError}，已跳过`)
    return null
  }

  let basePath = normalizePathValue(asString(raw.basePath))
  if (basePath) {
    if (!isAbsolutePathValue(basePath)) {
      warnings.push(`路径「${name}」的基准目录不是绝对路径，已回退为项目根`)
      basePath = ""
    } else {
      const baseError = pathValueError(basePath)
      if (baseError) {
        warnings.push(
          `路径「${name}」的基准目录无效：${baseError}，已回退为项目根`
        )
        basePath = ""
      }
    }
  }

  const pathKey = `${kind}:${resolvePathIdentity(
    { rootPath: projectRoot },
    basePath,
    pathValue
  )}`
  if (seenPaths.has(pathKey)) {
    warnings.push(`路径「${name}」与同类型下的已有路径重复，已跳过`)
    return null
  }

  const rawProjectId = asString(raw.projectId)
  if (rawProjectId && rawProjectId !== projectId) {
    warnings.push(`路径「${name}」的 projectId 与所属项目不一致，已修正`)
  }

  const createdAt = validIsoTime(raw.createdAt) ?? now
  const updatedAt = validIsoTime(raw.updatedAt) ?? createdAt

  pathIds.add(id)
  seenNames.add(nameKey)
  seenPaths.add(pathKey)
  return {
    id,
    projectId,
    kind,
    name,
    path: pathValue,
    basePath,
    description: cleanDescription(raw.description),
    enabled: typeof raw.enabled === "boolean" ? raw.enabled : true,
    createdAt,
    updatedAt,
  }
}

function emptyDocument(now: string): ProjectConfigDocument {
  return {
    schemaVersion: PROJECT_CONFIG_SCHEMA_VERSION,
    activeProjectId: null,
    projects: [],
    updatedAt: now,
  }
}

/**
 * 清洗从存储读出的任意 JSON。
 *
 * 本地配置是用户可编辑的，不能假设结构永远正确：非法项目 / 路径逐条丢弃并
 * 记录 warning，`projectId` 不一致与缺失的 activeProjectId 自动修复，
 * 保证应用始终能打开，而不是白屏。
 *
 * v1 → v2 是结构升级：v1 路径上的 language / format / framework 直接忽略，
 * 不再迁移成手工字段；页面打开后会重新扫描目录。
 */
export function sanitizeDocument(
  raw: unknown,
  now = new Date().toISOString()
): DocumentLoadResult {
  const warnings: string[] = []
  if (!isRecord(raw)) {
    return { document: emptyDocument(now), warnings: ["配置内容不是对象，已重置为空配置"] }
  }
  const version = Number(raw.schemaVersion)
  if (!SUPPORTED_SCHEMA_VERSIONS.has(version)) {
    return {
      document: emptyDocument(now),
      warnings: [`不支持的配置版本：${String(raw.schemaVersion)}，已重置为空配置`],
    }
  }
  if (version === 1) {
    warnings.push("本地配置已从 v1 升级：语言与数据格式不再手工配置，改由系统自动识别")
  }
  if (!Array.isArray(raw.projects)) {
    return { document: emptyDocument(now), warnings: ["projects 不是数组，已重置为空配置"] }
  }

  const projectIds = new Set<string>()
  const projectNames = new Set<string>()
  const pathIds = new Set<string>()
  const projects: Project[] = []

  raw.projects.forEach((rawProject, projectIndex) => {
    if (!isRecord(rawProject)) {
      warnings.push(`第 ${projectIndex + 1} 个项目不是对象，已跳过`)
      return
    }
    const id = asString(rawProject.id).trim()
    if (!id) {
      warnings.push(`第 ${projectIndex + 1} 个项目缺少 id，已跳过`)
      return
    }
    if (projectIds.has(id)) {
      warnings.push(`项目 id ${id} 重复，已跳过后一个`)
      return
    }

    const rawName = cleanText(rawProject.name, PROJECT_NAME_MAX)
    let name = rawName || `未命名项目 ${projectIndex + 1}`
    if (!rawName) warnings.push(`项目 ${id} 缺少名称，已命名为「${name}」`)
    if (projectNames.has(name.toLowerCase())) {
      const original = name
      let suffix = 2
      while (projectNames.has(`${original} (${suffix})`.toLowerCase())) suffix += 1
      name = `${original} (${suffix})`
      warnings.push(`项目名称「${original}」重复，已改名为「${name}」`)
    }
    projectNames.add(name.toLowerCase())

    let rootPath = normalizeProjectRootValue(asString(rawProject.rootPath))
    const rootError =
      rootPath && rootPath !== "." ? pathValueError(rootPath) : null
    if (!rootPath) {
      rootPath = "."
      warnings.push(`项目「${name}」缺少根路径，已回退为“.”`)
    } else if (rootError) {
      rootPath = "."
      warnings.push(`项目「${name}」的根路径无效：${rootError}，已回退为“.”`)
    }

    const createdAt = validIsoTime(rawProject.createdAt) ?? now
    const updatedAt = validIsoTime(rawProject.updatedAt) ?? createdAt
    const project: Project = {
      id,
      name,
      rootPath,
      description: cleanDescription(rawProject.description),
      createdAt,
      updatedAt,
      paths: [],
    }

    const seenNames = new Set<string>()
    const seenPaths = new Set<string>()
    const rawPaths = Array.isArray(rawProject.paths) ? rawProject.paths : []
    if (rawProject.paths !== undefined && !Array.isArray(rawProject.paths)) {
      warnings.push(`项目「${name}」的 paths 不是数组，已忽略`)
    }
    rawPaths.forEach((rawPath) => {
      const path = sanitizePath(
        rawPath,
        id,
        rootPath,
        now,
        pathIds,
        seenNames,
        seenPaths,
        warnings
      )
      if (path) project.paths.push(path)
    })

    projectIds.add(id)
    projects.push(project)
  })

  let activeProjectId =
    typeof raw.activeProjectId === "string" ? raw.activeProjectId : null
  if (activeProjectId && !projects.some((project) => project.id === activeProjectId)) {
    warnings.push(`当前项目 ${activeProjectId} 不存在，已切换到第一个项目`)
    activeProjectId = null
  }
  if (!activeProjectId && projects.length > 0) {
    activeProjectId = projects[0].id
  }

  return {
    document: {
      schemaVersion: PROJECT_CONFIG_SCHEMA_VERSION,
      activeProjectId,
      projects,
      updatedAt: now,
    },
    warnings,
  }
}
