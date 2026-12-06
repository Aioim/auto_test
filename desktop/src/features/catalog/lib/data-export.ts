/**
 * 测试数据索引的导出载荷。
 *
 * 只导出可公开的元信息：group、字段、绑定、Git 状态。
 * 参数行的具体值可能含凭据/PII，不进入导出；需要值请用详情里的 YAML 复制。
 */

import { GIT_REPO } from "../../git/lib/git-assets"
import type { DataGroup } from "../types"

export function buildIndexExport(groups: DataGroup[]) {
  return {
    generatedAt: new Date().toISOString(),
    gitSnapshotAt: GIT_REPO.available ? GIT_REPO.generatedAt : null,
    gitBranch: GIT_REPO.available ? GIT_REPO.branch : null,
    count: groups.length,
    groups: groups.map((group) => ({
      id: group.id,
      file: group.file,
      path: group.path,
      group: group.group,
      position: group.position,
      form: group.form,
      desc: group.desc,
      rows: group.rows.length,
      fields: group.fields,
      sources: group.sources,
      draft: Boolean(group.draft),
      bindings: group.bindings.map((binding) => ({
        testFile: binding.testFile,
        className: binding.className,
        testName: binding.testName,
        markerLine: binding.markerLine,
      })),
      git: group.git
        ? {
            lifecycle: group.git.lifecycle,
            merged: group.git.merged,
            dirty: group.git.dirty,
            head: group.git.head?.short ?? null,
          }
        : null,
    })),
  }
}
