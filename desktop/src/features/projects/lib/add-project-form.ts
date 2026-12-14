/**
 * 「添加项目」表单的纯逻辑。
 *
 * 真实项目的管理方式因团队而异：用例可能拆在 `api/` / `e2e/` / `unit/`，数据可能
 * 分 `test_cases/` / `visual/`，代码可能由多个仓库组成。所以三类路径都是**多值**，
 * 一份表单能把一个工作区描述完。
 *
 * 根 id 不让人填：按路径末级自动生成（项目配置页仍可改），规则与 sidecar 的
 * `_ROOT_ID_RE` 一致，所以这里产出的配置一定能保存。路径校验复用
 * `validateRootDrafts`，保证弹窗、配置页、sidecar 只有一套规则。
 */

// 显式写 `.ts`：这个模块要被 `node --experimental-strip-types` 直接跑测试，
// Node 的 ESM 解析不会自己补扩展名；浏览器/打包侧同样接受（allowImportingTsExtensions）。
import {
  draftRoots,
  normalizeDraftPath,
  validateRootDrafts,
  type ConfigRootDraft,
} from "./project-view.ts"

/**
 * 四类路径字段；`root` 是测试路径（项目根），不属于根清单。
 *
 * `pagePath` 是测试路径下约定俗成的 Page Object 目录。项目配置里没有单独的
 * page 根类型，页面对象也是测试引用的源码，所以保存时归入 `code`。
 */
export type AddPathField = "casePath" | "dataPath" | "codePath" | "pagePath"

/** 弹窗里的一份草稿；每类路径都可以有多行。 */
export interface AddProjectForm {
  root: string
  casePaths: string[]
  dataPaths: string[]
  codePaths: string[]
  pagePaths: string[]
}

const FIELD_KIND: Record<AddPathField, string> = {
  casePath: "testCase",
  dataPath: "testData",
  codePath: "code",
  pagePath: "code",
}

const FIELD_VALUES: Record<AddPathField, keyof AddProjectForm> = {
  casePath: "casePaths",
  dataPath: "dataPaths",
  codePath: "codePaths",
  pagePath: "pagePaths",
}

const FIELD_LABEL: Record<AddPathField, string> = {
  casePath: "测试用例路径",
  dataPath: "测试数据路径",
  codePath: "代码路径",
  pagePath: "Page 目录",
}

export type AddFormError = {
  field: "root" | AddPathField
  /** 多值字段的行号（0 基）；`root` 没有。 */
  index?: number
  message: string
}

const KIND_FALLBACK_ID: Record<string, string> = {
  code: "code",
  testCase: "cases",
  testData: "data",
}

/** 与 sidecar `_ROOT_ID_RE` 的上限一致。 */
const ID_MAX = 32

/** 盘符或根 `/` 开头；UNC 的 `\\server\share` 也认。 */
const ABSOLUTE_PATH_RE = /^(?:[a-zA-Z]:[\\/]|[\\/])/

export function emptyAddForm(): AddProjectForm {
  return {
    root: "",
    // 每类先给一行空输入：不点「添加」也能看到这些项存在。
    casePaths: [""],
    dataPaths: [""],
    codePaths: [""],
    pagePaths: [""],
  }
}

export function pathsOf(form: AddProjectForm, field: AddPathField): string[] {
  return form[FIELD_VALUES[field]] as string[]
}

export function setPath(
  form: AddProjectForm,
  field: AddPathField,
  index: number,
  value: string
): AddProjectForm {
  const key = FIELD_VALUES[field]
  const values = form[key] as string[]
  return {
    ...form,
    [key]: values.map((item, itemIndex) => (itemIndex === index ? value : item)),
  }
}

/** 整组替换多值路径；传空数组时保留一个空行。 */
export function setPaths(
  form: AddProjectForm,
  field: AddPathField,
  values: string[]
): AddProjectForm {
  const key = FIELD_VALUES[field]
  return { ...form, [key]: values.length > 0 ? values : [""] }
}

export function addPath(form: AddProjectForm, field: AddPathField): AddProjectForm {
  const key = FIELD_VALUES[field]
  return { ...form, [key]: [...(form[key] as string[]), ""] }
}

/** 删掉一行；删空时保留一个空行，避免整组从界面上消失。 */
export function removePath(
  form: AddProjectForm,
  field: AddPathField,
  index: number
): AddProjectForm {
  const key = FIELD_VALUES[field]
  const next = (form[key] as string[]).filter((_, itemIndex) => itemIndex !== index)
  return { ...form, [key]: next.length > 0 ? next : [""] }
}

export function isAbsolutePath(value: string): boolean {
  return ABSOLUTE_PATH_RE.test(value.trim())
}

/** 路径末级 → 根 id；不合法（数字开头、空）时返回 null。 */
export function idFromPath(value: string): string | null {
  const segments = normalizeDraftPath(value)
    .split("/")
    .filter((segment) => segment !== "" && segment !== ".")
  const last = (segments.at(-1) ?? "").toLowerCase()
  const base = last
    .replace(/[^a-z0-9._-]+/g, "-")
    .replace(/-{2,}/g, "-")
    .replace(/^[-.]+|[-.]+$/g, "")
    .slice(0, ID_MAX)
    .replace(/[-.]+$/, "")
  return /^[a-z]/.test(base) ? base : null
}

/**
 * 给一条根取 id：优先路径末级，其次 kind 的默认名；重复时追加 `-2`、`-3`。
 * 超过 32 位时先截断主干再加后缀，避免生成一个 sidecar 会拒绝的 id。
 */
export function rootIdFor(
  kind: string,
  path: string,
  taken: ReadonlySet<string> = new Set()
): string {
  const fallback = KIND_FALLBACK_ID[kind] ?? "root"
  const base = idFromPath(path) ?? fallback
  if (!taken.has(base)) return base
  for (let index = 2; index < 100; index += 1) {
    const suffix = `-${index}`
    const stem = base.slice(0, ID_MAX - suffix.length).replace(/[-.]+$/, "") || fallback
    const candidate = `${stem}${suffix}`
    if (!taken.has(candidate)) return candidate
  }
  return fallback
}

/** 表单 → 编辑行（空的路径不算根；顺序固定为 用例 → 数据 → 代码）。 */
export function addFormDrafts(form: AddProjectForm): ConfigRootDraft[] {
  const entries: { key: string; kind: string; path: string }[] = []
  const collect = (field: AddPathField) => {
    pathsOf(form, field).forEach((value, index) => {
      const path = normalizeDraftPath(value)
      if (!path) return
      entries.push({
        key: `add-${field}-${index}`,
        kind: FIELD_KIND[field],
        path,
      })
    })
  }
  collect("casePath")
  collect("dataPath")
  collect("codePath")
  collect("pagePath")

  const taken = new Set<string>()
  return entries.map((entry) => {
    const id = rootIdFor(entry.kind, entry.path, taken)
    taken.add(id)
    return { key: entry.key, id, kind: entry.kind, path: entry.path }
  })
}

/** 提交给 `project.config.set` 的根（trim + 归一化 + 自动 id）。 */
export function addFormRoots(
  form: AddProjectForm
): { id: string; kind: string; path: string }[] {
  return draftRoots(addFormDrafts(form))
}

/** 有根才算「配置过的项目」；只填目录表示直接打开（pytest 项目会自动绑定内置引擎）。 */
export function addFormConfigured(form: AddProjectForm): boolean {
  return addFormRoots(form).length > 0
}

/** 单条项目相对路径的校验；合法或为空时返回 null。 */
function relativePathMessage(field: AddPathField, value: string): string | null {
  const path = normalizeDraftPath(value)
  if (!path) return null
  const [error] = validateRootDrafts([
    { key: "probe", id: "probe", kind: FIELD_KIND[field], path },
  ])
  return error?.field === "path" ? error.message : null
}

/**
 * 表单校验：测试路径（项目根）必须是绝对路径（`project.open` 也这么要求），
 * 三类相对路径复用配置页的规则，同类里不许出现重复目录。
 */
export function validateAddForm(form: AddProjectForm): AddFormError[] {
  const errors: AddFormError[] = []

  const root = form.root.trim()
  if (!root) {
    errors.push({ field: "root", message: "请填写测试路径（项目根目录）" })
  } else if (!isAbsolutePath(root)) {
    errors.push({
      field: "root",
      message: "写绝对路径，例如 E:/qa/demo 或 /home/me/demo",
    })
  }

  const fields: AddPathField[] = [
    "casePath",
    "dataPath",
    "codePath",
    "pagePath",
  ]
  // 用例/数据/代码的 kind 不同，同一条路径可以按不同用途登记；但代码路径与
  // Page 目录最终都会写成 `code` 根，所以还要跨字段查重，避免生成重复根。
  const seenRoots = new Map<
    string,
    { field: AddPathField; index: number }
  >()
  for (const field of fields) {
    const seen = new Map<string, number>()
    pathsOf(form, field).forEach((value, index) => {
      const path = normalizeDraftPath(value)
      if (!path) return
      const message = relativePathMessage(field, value)
      if (message) {
        errors.push({ field, index, message })
        return
      }
      const first = seen.get(path)
      if (first !== undefined) {
        errors.push({
          field,
          index,
          message: `与第 ${first + 1} 条重复`,
        })
        return
      }
      seen.set(path, index)
      const rootKey = `${FIELD_KIND[field]}\u0000${path}`
      const earlier = seenRoots.get(rootKey)
      if (earlier !== undefined) {
        errors.push({
          field,
          index,
          message:
            earlier.field === field
              ? `与第 ${earlier.index + 1} 条重复`
              : `与「${FIELD_LABEL[earlier.field]}」第 ${earlier.index + 1} 条重复`,
        })
        return
      }
      seenRoots.set(rootKey, { field, index })
    })
  }

  return errors
}

/** 按字段取错误；多值字段按行号取。 */
export function addErrorsByField(
  errors: readonly AddFormError[]
): {
  root?: string
  casePaths: Record<number, string>
  dataPaths: Record<number, string>
  codePaths: Record<number, string>
  pagePaths: Record<number, string>
} {
  const result: {
    root?: string
    casePaths: Record<number, string>
    dataPaths: Record<number, string>
    codePaths: Record<number, string>
    pagePaths: Record<number, string>
  } = { casePaths: {}, dataPaths: {}, codePaths: {}, pagePaths: {} }
  for (const error of errors) {
    if (error.field === "root") {
      result.root = error.message
      continue
    }
    const key =
      error.field === "casePath"
        ? "casePaths"
        : error.field === "dataPath"
          ? "dataPaths"
          : error.field === "codePath"
            ? "codePaths"
            : "pagePaths"
    if (error.index !== undefined) result[key][error.index] = error.message
  }
  return result
}

/**
 * 原生选择器返回绝对路径 → 项目相对路径；不在根内返回 null。
 *
 * Windows 盘符大小写不敏感；比较时统一小写，但切片仍用原串，保留用户的写法。
 */
export function relativePathInRoot(root: string, target: string): string | null {
  const normalize = (value: string) =>
    value.trim().replace(/\\/g, "/").replace(/\/+$/, "")
  const base = normalize(root)
  const full = normalize(target)
  if (!base || !full) return null
  const windows = /^[a-zA-Z]:/.test(base) || base.startsWith("//")
  const left = windows ? base.toLowerCase() : base
  const right = windows ? full.toLowerCase() : full
  if (right === left) return "."
  if (!right.startsWith(`${left}/`)) return null
  return full.slice(base.length + 1)
}
