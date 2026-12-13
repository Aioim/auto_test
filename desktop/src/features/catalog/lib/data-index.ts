import type {
  DataGroup,
  ParamRow,
  RawBinding,
  RawDataGroup,
  TestBinding,
} from "../types"
import { gitStateOf } from "../../git/lib/git-assets.ts"
import type { GitFileState } from "../../git/types"

/**
 * 数据页派生层。
 *
 * 输入是 workspace store 的 data 投影（原始 group + 绑定 + 来源）；参数行不再
 * 随投影下发，静态校验（`issues`）由 sidecar 按行计算后一起返回；本地草稿仍用
 * `withIssues` 在渲染前计算。
 */

function toBinding(seed: RawBinding, fields: string[]): TestBinding {
  const declared = new Set([...seed.params, ...seed.fixtures])
  return {
    ...seed,
    unusedFields: fields.filter((field) => !declared.has(field)),
  }
}

function toRows(group: string, rows: Record<string, unknown>[]): ParamRow[] {
  return rows.map((values, index) => {
    const label = String(values.desc ?? values.id ?? "").trim()
    return {
      id: `${group}#${index}`,
      index,
      label: label || `${group}_${index}`,
      values,
    }
  })
}

export { toRows }

export interface TestDataIndexInput {
  groups: RawDataGroup[]
  /** 项目相对的数据根（`test_data/test_cases`）。 */
  dataRoot?: string
  /** 运行时 Git 文件状态；缺省读模块内的运行时注册表。 */
  gitFiles?: Record<string, GitFileState>
}

/** Stable identity of a Git state: rebuilds recreate objects, content does not. */
function gitSignature(state: GitFileState | null): string {
  if (!state) return ""
  return [
    state.lifecycle,
    state.status,
    state.dirty ? "1" : "0",
    state.staged ? "1" : "0",
    state.head?.sha ?? "",
    state.remote?.sha ?? "",
  ].join("|")
}

/** Per raw group, keyed by path + git content: unchanged rows keep identity. */
const groupCache = new WeakMap<RawDataGroup, { key: string; group: DataGroup }>()

export function createTestDataIndex(input: TestDataIndexInput): DataGroup[] {
  const dataRoot = (input.dataRoot ?? "").replace(/\/+$/, "")
  return input.groups.map((raw) => {
    const path = dataRoot ? `${dataRoot}/${raw.file}` : raw.file
    const git = gitStateOf(path, input.gitFiles)
    const key = `${path}|${gitSignature(git)}`
    const cached = groupCache.get(raw)
    if (cached !== undefined && cached.key === key) return cached.group

    const rowCount = raw.rowCount ?? raw.labels?.length ?? 0
    const labels =
      raw.labels && raw.labels.length === rowCount
        ? raw.labels
        : Array.from({ length: rowCount }, (_, index) => `${raw.group}_${index}`)
    const base: DataGroup = {
      id: `${raw.file}#${raw.group}`,
      file: raw.file,
      path,
      group: raw.group,
      position: raw.position,
      form: raw.form,
      desc: raw.desc,
      // Rows stay on the sidecar. The list only needs counts/labels/issues;
      // `data.rows` fills this array when a caller needs the YAML snippet.
      rows: [],
      rowCount,
      labels,
      secretPaths: raw.secretPaths ?? [],
      fields: raw.fields ?? [],
      bindings: raw.bindings.map((seed) => toBinding(seed, raw.fields ?? [])),
      bindingsKnown: raw.bindingsKnown === true,
      issues: raw.issues ?? [],
      issuesReady: Array.isArray(raw.issues),
      sources: raw.sources,
      git,
    }
    groupCache.set(raw, { key, group: base })
    return base
  })
}
