/**
 * 编辑器会话状态机（纯函数，便于单测）。
 *
 * 状态只描述「文档与磁盘的关系」，不持有文本本身——文本归 CodeMirror 的 doc。
 * 这样异步保存、外部重读、冲突三条路径不会各自改一份 React state：
 *
 *   empty → loading → ready ⇄ dirty → saving → ready
 *                                ↘ conflicted → saving(force) / loading
 *                                ↘ error(write) → saving / loading
 *
 * `dirty` 单独一个布尔：保存期间用户继续输入时，写成功不能把文档误标成干净，
 * 由调用方按「写下去的文本是否等于当前 doc」决定 `saved` 事件携带的值。
 */

export type EditorStatus =
  | "empty"
  | "loading"
  | "ready"
  | "saving"
  | "conflicted"
  | "error"

export type EditorError = {
  message: string
  /** 写失败且证据是「文件只读」：界面给「去掉只读并重试」。 */
  readOnly: boolean
}

export type EditorSessionState = {
  status: EditorStatus
  error: EditorError | null
  conflict: { currentVersion: string | null } | null
  dirty: boolean
}

export type EditorSessionAction =
  | { type: "no-path" }
  | { type: "loading" }
  | { type: "loaded" }
  | { type: "read-failed"; message: string }
  | { type: "changed" }
  | { type: "saving" }
  | { type: "saved"; dirty: boolean }
  | { type: "conflict"; currentVersion: string | null }
  | { type: "save-failed"; message: string; readOnly: boolean }
  | { type: "retry" }

export const initialEditorSession: EditorSessionState = {
  status: "empty",
  error: null,
  conflict: null,
  dirty: false,
}

export function editorSessionReducer(
  state: EditorSessionState,
  action: EditorSessionAction
): EditorSessionState {
  switch (action.type) {
    case "no-path":
      return { status: "empty", error: null, conflict: null, dirty: false }
    case "loading":
      return { status: "loading", error: null, conflict: null, dirty: false }
    case "loaded":
      return { status: "ready", error: null, conflict: null, dirty: false }
    case "read-failed":
      return {
        status: "error",
        error: { message: action.message, readOnly: false },
        conflict: null,
        dirty: false,
      }
    case "changed":
      return { ...state, dirty: true }
    case "saving":
      return { ...state, status: "saving", error: null, conflict: null }
    case "saved":
      return {
        status: "ready",
        error: null,
        conflict: null,
        dirty: action.dirty,
      }
    case "conflict":
      return {
        ...state,
        status: "conflicted",
        conflict: { currentVersion: action.currentVersion },
        dirty: true,
      }
    case "save-failed":
      return {
        ...state,
        status: "error",
        error: { message: action.message, readOnly: action.readOnly },
        conflict: null,
        dirty: true,
      }
    case "retry":
      return { ...state, status: "saving", error: null, conflict: null, dirty: true }
    default:
      return state
  }
}
