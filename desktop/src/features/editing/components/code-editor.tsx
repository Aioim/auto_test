/**
 * 可编辑的文本/代码编辑器（CodeMirror 6）。
 *
 * 与旧的「透明 textarea + `<pre>` 高亮层」相比，这里**只有一个排版源**：
 * 光标、选区、字形、输入法组合区都由 CodeMirror 绘制，不再需要两套字体对齐、
 * 滚动同步或 `composing` 状态；文档也归编辑器所有，React state 只描述
 * 「文档与磁盘的关系」（见 `lib/session.ts`），因此 workspace 推送、自动保存、
 * 冲突横幅都不会重写 doc，光标不会被外部渲染挪走。
 *
 * 换行与 BOM 不在客户端：`fs.readText` 返回 LF，`fs.writeText` 由 sidecar 按
 * 原文件恢复（见 `sidecar/autotest_core/services/textio.py`）。
 */

import { EditorState } from "@codemirror/state"
import { EditorView } from "@codemirror/view"
import * as React from "react"

import { Button } from "@/components/ui/button"
import { canEdit, readonlyReason, type EngineProfile } from "@/lib/engine-profile"
import { copyDiagnosticsBundle } from "@/lib/diagnostics"
import { SidecarError } from "@/lib/rpc"
import type { FileContent } from "@/features/workspace/types"
import { loadFileContent } from "@/features/workspace/use-file-source"

import { conflictVersionOf, writeEvidenceOf, writeText } from "../client"
import {
  buildEditorExtensions,
  detectIndentUnit,
  lineStart,
  scrollToLine,
  setHighlightRange,
  setReadOnly,
  type EditorLanguage,
  type TabGuard,
} from "../lib/editor-setup"
import { needsConflictDialog } from "../lib/edit-state"
import { registerEditFlusher } from "../lib/flush-registry"
import { SaveQueue, type SaveJob } from "../lib/save-queue"
import { editorSessionReducer, initialEditorSession } from "../lib/session"

/** 输入停顿后自动保存。 */
const AUTO_SAVE_MS = 800

/** 命令式出口：数据页复制缓冲区、关窗前 flush 都走这里。 */
export type EditorHandle = {
  /** 把未落盘的改动写回；`false` 表示没写成功（冲突时横幅会留在编辑器里）。 */
  flush: () => Promise<boolean>
  /** 当前文档；编辑中复制用（面板里的文件快照可能落后一拍）。 */
  getText: () => string
  /** 容器从 `display:none` 恢复后必须重新测量。 */
  requestMeasure: () => void
}

export type CodeEditorProps = {
  /** 项目相对路径；`null` 表示未选中。 */
  path: string | null
  profile: EngineProfile | null
  language: EditorLanguage
  /** 内容区的无障碍名，例如「用例代码」/「YAML 源」。 */
  ariaLabel: string
  /** 当前区间的行号范围（1-based）；只画底色，不限制可编辑范围。 */
  highlightRange?: { start: number; end: number } | null
  /** 当前区间的底色类名；默认用例页的 `.case-source-hit`。 */
  highlightClassName?: string
  /** 滚动到这一行；配合 `locateKey` / `locateSignal` 变化时触发。 */
  locateLine?: number | null
  /** 当前区间标识：切换区间时重新定位。 */
  locateKey?: string | null
  /** 外部递增：再次点击当前区间时重新定位。 */
  locateSignal?: number
  /** 没有选中文件时的提示。 */
  emptyHint?: React.ReactNode
  /**
   * 面板切到只读片段时置 `false`：隐藏但**不卸载**，文档与光标都保留，
   * 恢复可见时重新测量一次。
   */
  visible?: boolean
  onSaved?: (version: string) => void
  /** 旧路径的最后一次写回失败：组件已经切到别的文件，界面上没有对应横幅。 */
  onFlushError?: (error: unknown, path: string) => void
  handleRef?: React.RefObject<EditorHandle | null>
}

export const CodeEditor = React.memo(function CodeEditor({
  path,
  profile,
  language,
  ariaLabel,
  highlightRange = null,
  highlightClassName = "case-source-hit",
  locateLine = null,
  locateKey = null,
  locateSignal = 0,
  emptyHint = "选择文件后在这里编辑。",
  visible = true,
  onSaved,
  onFlushError,
  handleRef,
}: CodeEditorProps) {
  const [session, dispatch] = React.useReducer(
    editorSessionReducer,
    initialEditorSession
  )
  // 每次输入 +1：让「停顿 800ms」的计时器重新开始，而不用把整段文本放进 state。
  const [changeTick, setChangeTick] = React.useState(0)

  const hostRef = React.useRef<HTMLDivElement | null>(null)
  const viewRef = React.useRef<EditorView | null>(null)
  const activePathRef = React.useRef<string | null>(null)
  const savedTextRef = React.useRef("")
  const versionsRef = React.useRef(new Map<string, string>())
  const dirtyRef = React.useRef(false)
  const ariaLabelRef = React.useRef(ariaLabel)
  ariaLabelRef.current = ariaLabel
  const tabGuardRef = React.useRef<TabGuard>({ current: false })
  const flushPendingRef = React.useRef<Promise<boolean> | null>(null)
  const locateStateRef = React.useRef<{ key: string | null; signal: number }>({
    key: null,
    signal: 0,
  })
  const pendingLocateRef = React.useRef(true)

  const onSavedRef = React.useRef(onSaved)
  const onFlushErrorRef = React.useRef(onFlushError)
  React.useEffect(() => {
    onSavedRef.current = onSaved
  }, [onSaved])
  React.useEffect(() => {
    onFlushErrorRef.current = onFlushError
  }, [onFlushError])

  // `profile` 晚到（project.info 异步）时只重配置只读，不重建编辑器。
  const readOnly = !canEdit(profile)
  const readOnlyRef = React.useRef(readOnly)
  readOnlyRef.current = readOnly

  // -- save queue -------------------------------------------------------
  const runSaveRef = React.useRef<(job: SaveJob) => Promise<void>>(async () => {})
  const saveErrorRef = React.useRef<(error: unknown, job: SaveJob) => void>(() => {})
  const [queue] = React.useState(
    () =>
      new SaveQueue(
        (job) => runSaveRef.current(job),
        (error, job) => saveErrorRef.current(error, job)
      )
  )
  const enqueueSave = React.useCallback(
    (job: SaveJob) => {
      queue.enqueue(job)
    },
    [queue]
  )
  const enqueueSaveRef = React.useRef(enqueueSave)
  React.useEffect(() => {
    enqueueSaveRef.current = enqueueSave
  }, [enqueueSave])

  const runSave = React.useCallback(async (job: SaveJob) => {
    const expected = job.force
      ? null
      : (versionsRef.current.get(job.path) ?? null)
    const result = await writeText(job.path, job.text, {
      expectedVersion: expected,
      clearReadOnly: job.clearReadOnly,
    })
    versionsRef.current.set(job.path, result.version)
    // 已经切到别的文件：这次写盘只更新版本表，不碰当前界面。
    if (job.path !== activePathRef.current) return
    savedTextRef.current = job.text
    const view = viewRef.current
    const stillDirty = view ? view.state.doc.toString() !== job.text : false
    dirtyRef.current = stillDirty
    dispatch({ type: "saved", dirty: stillDirty })
    onSavedRef.current?.(result.version)
  }, [])

  const handleSaveError = React.useCallback(
    (reason: unknown, job: SaveJob) => {
      if (job.path !== activePathRef.current) {
        // 旧文件的最后一次写回失败：界面已经属于新文件，交给调用方提示。
        onFlushErrorRef.current?.(reason, job.path)
        return
      }
      const current = conflictVersionOf(reason)
      const isConflict =
        (reason instanceof SidecarError && reason.code === "E_CONFLICT") ||
        (current !== null &&
          needsConflictDialog(
            job.force ? null : (versionsRef.current.get(job.path) ?? null),
            current
          ))
      dirtyRef.current = true
      if (isConflict) {
        dispatch({ type: "conflict", currentVersion: current })
        return
      }
      dispatch({
        type: "save-failed",
        message: reason instanceof Error ? reason.message : "保存失败",
        readOnly: writeEvidenceOf(reason)?.readOnly === true,
      })
    },
    []
  )

  React.useLayoutEffect(() => {
    runSaveRef.current = runSave
  }, [runSave])
  React.useLayoutEffect(() => {
    saveErrorRef.current = handleSaveError
  }, [handleSaveError])

  // -- view lifecycle ---------------------------------------------------
  const destroyView = React.useCallback(() => {
    viewRef.current?.destroy()
    viewRef.current = null
  }, [])

  const createView = React.useCallback(
    (content: FileContent, target: string) => {
      const host = hostRef.current
      if (!host) return
      viewRef.current?.destroy()
      savedTextRef.current = content.text
      versionsRef.current.set(target, content.version)
      const state = EditorState.create({
        doc: content.text,
        extensions: buildEditorExtensions({
          language,
          readOnly: readOnlyRef.current,
          wrap: false,
          lineNumbers: true,
          ariaLabel: ariaLabelRef.current,
          indentUnit: detectIndentUnit(content.text),
          tabGuard: tabGuardRef.current,
          onDocChanged: () => {
            dirtyRef.current = true
            dispatch({ type: "changed" })
            setChangeTick((value) => value + 1)
          },
        }),
      })
      viewRef.current = new EditorView({ state, parent: host })
    },
    [language]
  )

  // 只有 `path` 变化才重新读取：workspace 推送、保存回执、切组都不碰 doc。
  React.useEffect(() => {
    if (!path) {
      activePathRef.current = null
      dirtyRef.current = false
      pendingLocateRef.current = true
      dispatch({ type: "no-path" })
      destroyView()
      return
    }
    let cancelled = false
    activePathRef.current = path
    dirtyRef.current = false
    pendingLocateRef.current = true
    dispatch({ type: "loading" })
    void loadFileContent(path)
      .then((content) => {
        if (cancelled) return
        createView(content, path)
        dispatch({ type: "loaded" })
      })
      .catch((reason: unknown) => {
        if (cancelled) return
        destroyView()
        dispatch({
          type: "read-failed",
          message: reason instanceof Error ? reason.message : "读取文件失败",
        })
      })
    return () => {
      cancelled = true
      // 切文件 / 卸载：把最后一版缓冲区直接写回，不等 800ms 防抖。
      const view = viewRef.current
      if (view && dirtyRef.current && activePathRef.current === path) {
        enqueueSaveRef.current({
          path,
          text: view.state.doc.toString(),
          force: false,
          clearReadOnly: false,
        })
      }
      activePathRef.current = null
      dirtyRef.current = false
      destroyView()
    }
  }, [path, createView, destroyView])

  // -- actions ----------------------------------------------------------
  const saveLatest = React.useCallback(
    (force: boolean, clearReadOnly = false) => {
      const view = viewRef.current
      const currentPath = activePathRef.current
      if (!view || !currentPath) return
      const text = view.state.doc.toString()
      if (!force && text === savedTextRef.current) {
        dirtyRef.current = false
        dispatch({ type: "saved", dirty: false })
        return
      }
      dirtyRef.current = true
      dispatch({ type: "saving" })
      queue.enqueue({ path: currentPath, text, force, clearReadOnly })
    },
    [queue]
  )

  const reload = React.useCallback(() => {
    const currentPath = activePathRef.current
    if (!currentPath) return
    pendingLocateRef.current = false
    dirtyRef.current = false
    dispatch({ type: "loading" })
    void loadFileContent(currentPath, { fresh: true })
      .then((content) => {
        createView(content, currentPath)
        dispatch({ type: "loaded" })
      })
      .catch((reason: unknown) => {
        dispatch({
          type: "read-failed",
          message: reason instanceof Error ? reason.message : "读取文件失败",
        })
      })
  }, [createView])

  const flush = React.useCallback((): Promise<boolean> => {
    // 连续触发（比如双击「完成」）共用一个在途结果，避免其中一个 Promise 悬空。
    if (flushPendingRef.current) return flushPendingRef.current
    const view = viewRef.current
    const currentPath = activePathRef.current
    if (!view || !currentPath) return Promise.resolve(true)
    const text = view.state.doc.toString()
    if (text === savedTextRef.current) return Promise.resolve(true)
    const pending = new Promise<boolean>((resolve) => {
      dirtyRef.current = true
      dispatch({ type: "saving" })
      queue.enqueue({
        path: currentPath,
        text,
        force: false,
        clearReadOnly: false,
        done: resolve,
      })
    })
    flushPendingRef.current = pending
    void pending.then(() => {
      if (flushPendingRef.current === pending) flushPendingRef.current = null
    })
    return pending
  }, [queue])

  const handle = React.useMemo<EditorHandle>(
    () => ({
      flush,
      getText: () => viewRef.current?.state.doc.toString() ?? "",
      requestMeasure: () => viewRef.current?.requestMeasure(),
    }),
    [flush]
  )
  React.useEffect(() => {
    if (!handleRef) return
    handleRef.current = handle
    return () => {
      if (handleRef.current === handle) handleRef.current = null
    }
  }, [handle, handleRef])

  // 关窗前主窗口会调用 flushAllEditors()：800ms 防抖窗口里关窗也要兜住。
  React.useEffect(() => registerEditFlusher(flush), [flush])

  // -- auto save --------------------------------------------------------
  React.useEffect(() => {
    if (
      !path ||
      readOnly ||
      session.status !== "ready" ||
      session.conflict !== null ||
      !session.dirty
    ) {
      return
    }
    const timer = window.setTimeout(() => saveLatest(false), AUTO_SAVE_MS)
    return () => window.clearTimeout(timer)
  }, [
    path,
    readOnly,
    session.status,
    session.conflict,
    session.dirty,
    changeTick,
    saveLatest,
  ])

  // -- decorations / locate / visibility --------------------------------
  React.useEffect(() => {
    const view = viewRef.current
    if (!view) return
    view.dispatch({
      effects: setHighlightRange.of(
        highlightRange
          ? {
              start: highlightRange.start,
              end: highlightRange.end,
              className: highlightClassName,
            }
          : null
      ),
    })
  }, [highlightRange, highlightClassName, session.status])

  React.useEffect(() => {
    const view = viewRef.current
    if (!view) return
    setReadOnly(view, readOnly)
  }, [readOnly, session.status])

  React.useEffect(() => {
    const view = viewRef.current
    if (!view || session.status === "loading" || !locateLine) return
    const firstLocate = pendingLocateRef.current
    const keyChanged =
      locateKey !== null && locateKey !== locateStateRef.current.key
    const signalChanged = locateSignal !== locateStateRef.current.signal
    if (!firstLocate && !keyChanged && !signalChanged) return
    locateStateRef.current = { key: locateKey, signal: locateSignal }
    if (firstLocate) {
      // 首次打开：光标落到当前组/用例首行，避免「视口在中间、光标在别处」。
      view.dispatch({ selection: { anchor: lineStart(view, locateLine) } })
      pendingLocateRef.current = false
    }
    scrollToLine(view, locateLine)
  }, [locateLine, locateKey, locateSignal, session.status])

  React.useEffect(() => {
    if (!visible) return
    const frame = window.requestAnimationFrame(() =>
      viewRef.current?.requestMeasure()
    )
    return () => window.cancelAnimationFrame(frame)
  }, [visible])

  if (!path) {
    return (
      <div className="grid h-full place-items-center px-6 text-center text-xs leading-relaxed text-muted-foreground">
        {emptyHint}
      </div>
    )
  }

  const readonlyHint = readonlyReason(profile)

  return (
    <div className="flex h-full min-h-0 flex-col">
      {session.conflict !== null ? (
        <div className="flex flex-wrap items-center gap-2 border-b border-destructive/40 bg-destructive/10 px-2 py-1 text-[11px]">
          <span className="min-w-0 flex-1">
            磁盘上的内容已被其他窗口修改（当前版本{" "}
            {session.conflict.currentVersion ?? "未知"}），自动保存已暂停。
          </span>
          <Button
            type="button"
            size="xs"
            variant="destructive"
            onClick={() => saveLatest(true)}
          >
            覆盖保存
          </Button>
          <Button type="button" size="xs" variant="ghost" onClick={reload}>
            放弃我的改动
          </Button>
        </div>
      ) : null}

      {readonlyHint ? (
        <div className="border-b border-border/70 bg-muted/40 px-2 py-1 text-[11px] text-muted-foreground">
          {readonlyHint} 可在外部编辑器中打开该文件。
        </div>
      ) : null}

      {session.error ? (
        <div className="flex items-center gap-2 px-2 py-1 text-[11px] text-destructive">
          <span className="min-w-0 flex-1">{session.error.message}</span>
          {session.dirty ? (
            // 写失败：缓冲区里还有没落盘的内容，重试一次写盘（不是重读）。
            <Button
              type="button"
              size="xs"
              variant="ghost"
              onClick={() => saveLatest(false)}
            >
              重试保存
            </Button>
          ) : (
            // 读失败：文档已经清空，重试的是读取（不能拿空文档去覆盖文件）。
            <Button type="button" size="xs" variant="ghost" onClick={reload}>
              重新读取
            </Button>
          )}
          {session.error.readOnly && session.dirty ? (
            <Button
              type="button"
              size="xs"
              variant="ghost"
              onClick={() => saveLatest(false, true)}
            >
              去掉只读并重试
            </Button>
          ) : null}
          <Button
            type="button"
            size="xs"
            variant="ghost"
            onClick={() => void copyDiagnosticsBundle()}
          >
            复制诊断包
          </Button>
        </div>
      ) : null}

      {session.status === "loading" ? (
        <div className="border-b border-border/70 bg-muted/30 px-2 py-1 text-[11px] text-muted-foreground">
          正在读取完整文本…
        </div>
      ) : null}

      <div
        ref={hostRef}
        className="relative min-h-0 flex-1 overflow-hidden"
        data-editor-language={language}
      />
    </div>
  )
})
