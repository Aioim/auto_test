/**
 * 编辑器状态判定（纯函数，便于单测）。
 *
 * 只做三件事：是否脏、保存前能否直写、冲突时展示什么。UI 组件不重复实现
 * 这些规则，否则「脏了却能直接运行」「冲突了却静默覆盖」这类问题会各页一套。
 */

export interface EditSnapshot {
  /** 磁盘上的内容版本（`fs.readText` 的 version）。 */
  version: string | null
  text: string
}

export function isDirty(snapshot: EditSnapshot, buffer: string): boolean {
  return snapshot.text !== buffer
}

/** 保存前是否需要给用户「另存 / 覆盖 / 放弃」三选。 */
export function needsConflictDialog(
  expectedVersion: string | null,
  currentVersion: string | null
): boolean {
  if (!expectedVersion || !currentVersion) return false
  return expectedVersion !== currentVersion
}

export type RunIntentChoice = "save" | "disk" | "cancel"

/**
 * 有未保存改动时点「运行」应该提示什么。
 *
 * 返回 `null` 表示可以直接运行（无脏内容）；否则给出三选文案，
 * 默认推荐「保存并运行」。
 */
export function runIntent(
  dirty: boolean
): { default: RunIntentChoice; choices: RunIntentChoice[]; message: string } | null {
  if (!dirty) return null
  return {
    default: "save",
    choices: ["save", "disk", "cancel"],
    message: "当前文件有未保存的改动：保存并运行 / 运行磁盘版本 / 取消",
  }
}

/** 只读 profile 下不应出现的动作，用于在渲染前兜底。 */
export function allowedActions(profile: string | null | undefined): {
  save: boolean
  create: boolean
  run: boolean
  undo: boolean
} {
  const edit = profile === "full" || profile === "authoring"
  const run = profile === "full" || profile === "runner"
  return { save: edit, create: edit, run, undo: edit }
}
