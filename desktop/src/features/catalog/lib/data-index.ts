import type {
  DataGroup,
  ParamRow,
  RawBinding,
  RawDataGroup,
  TestBinding,
} from "../types"
import { gitStateOf } from "../../git/lib/git-assets"
import type { GitFileState } from "../../git/types"

/**
 * 数据页派生层。
 *
 * 输入是 workspace store 的 data 投影（原始 group + 绑定 + 来源）；这里只
 * 计算页面需要的参数行与字段契约。静态校验（`analyzeGroup`）由
 * `useDataValidation` 增量补齐，避免几千个 group 同步扫行阻塞首屏。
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

export interface TestDataIndexInput {
  groups: RawDataGroup[]
  /** 运行时 Git 文件状态；缺省读模块内的运行时注册表。 */
  gitFiles?: Record<string, GitFileState>
}

export function createTestDataIndex(input: TestDataIndexInput): DataGroup[] {
  return input.groups.map((raw) => {
    const fields = raw.fields ?? Object.keys(raw.rows[0] ?? {})
    const path = `engine/test_data/test_cases/${raw.file}`
    const base: DataGroup = {
      id: `${raw.file}#${raw.group}`,
      file: raw.file,
      path,
      group: raw.group,
      position: raw.position,
      form: raw.form,
      desc: raw.desc,
      rows: toRows(raw.group, raw.rows),
      fields,
      bindings: raw.bindings.map((seed) => toBinding(seed, fields)),
      issues: [],
      // Static validation is the expensive part (all rows + bindings). The
      // page validates the selected group first and fills the rest while idle.
      issuesReady: false,
      sources: raw.sources,
      git: gitStateOf(path, input.gitFiles),
    }
    return base
  })
}
