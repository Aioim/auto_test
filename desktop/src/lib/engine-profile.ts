/**
 * 能力门控的唯一判定入口。
 *
 * 页面不要自己拼 `capabilities.includes(...)`：宿主已经给出 `profile`，
 * 这里只把它翻译成「能不能保存 / 能不能运行 / 能不能新建」。用例、数据、
 * 编辑三个页面共用一套判断，避免只读项目在某一页仍然可写。
 *
 * 只支持 pytest：引擎是应用内置的，用户不需要注册或选择引擎，因此这里的
 * 文案只解释「项目是否可用运行引擎 / 是否只读」，不再引导去「引擎」页。
 */

export type EngineProfile = "readonly" | "runner" | "authoring" | "full"

export const PROFILE_LABEL: Record<EngineProfile, string> = {
  readonly: "只读",
  runner: "只运行",
  authoring: "可编辑",
  full: "完整",
}

export const PROFILE_HINT: Record<EngineProfile, string> = {
  readonly: "项目当前只读：可以看用例与运行记录，不能编辑或运行。",
  runner: "可以浏览与运行，但不能编辑：保存与新建已禁用。",
  authoring: "可以浏览与编辑，但不能运行：运行入口禁用。",
  full: "浏览、编辑、运行全部可用。",
}

/** 能保存文本 / 能新建文件。 */
export function canEdit(profile: EngineProfile | null | undefined): boolean {
  return profile === "full" || profile === "authoring"
}

/** 只读时页面上要给出的解释文案；可写时返回 null。 */
export function readonlyReason(
  profile: EngineProfile | null | undefined
): string | null {
  if (!profile) {
    return "当前项目没有可用的运行引擎：配置用例根或打开一个 pytest 项目后会自动使用内置引擎；其余目录按只读打开。"
  }
  if (profile === "readonly") return PROFILE_HINT.readonly
  if (profile === "runner") return "引擎未声明编辑能力：保存与新建已禁用。"
  return null
}
