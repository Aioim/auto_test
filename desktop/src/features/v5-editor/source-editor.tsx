/**
 * V5 source editor.
 *
 * Deliberately small for the first file-workflow slice: optimistic version
 * checks, byte/BOM/EOL preserving writes, state-directory undo snapshots,
 * debounced unsaved drafts and Git status/diff. Richer editor integrations
 * come later.
 */

import * as React from "react"
import { toast } from "sonner"
import {
  DiffIcon,
  FileCodeIcon,
  GitBranchIcon,
  HistoryIcon,
  LoaderCircleIcon,
  RefreshCwIcon,
  Redo2Icon,
  RotateCcwIcon,
  SaveIcon,
  ShieldCheckIcon,
  TriangleAlertIcon,
  Undo2Icon,
} from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { cn } from "cn"

import { registerEditFlusher } from "@/lib/edit-flush"
import {
  clearDraft,
  getDraft,
  getGitDiff,
  getGitStatus,
  readSourceFile,
  listSourceSnapshots,
  restoreSourceSnapshot,
  saveDraft,
  StructureError,
  undoSourceFile,
  validateSourceFile,
  writeSourceFile,
  type DraftRecord,
  type FileValidation,
  type GitDiff,
  type GitStatus,
  type SourceFile,
  type SnapshotEntry,
} from "@/features/structure/client"
import { formatScannedAt } from "@/features/structure/lib/view"

export type SourceEditorProps = {
  workspaceId: string
  scopeId: string
  path: string
  line?: number
  onSaved?: () => void
}

type TextHistoryEntry = {
  text: string
  selectionStart: number
  selectionEnd: number
}

const TEXT_HISTORY_LIMIT = 50
const TEXT_HISTORY_MAX_CHARS = 8 * 1024 * 1024
const TEXT_TYPING_SESSION_MS = 600

function trimTextHistory(entries: TextHistoryEntry[]): TextHistoryEntry[] {
  const kept: TextHistoryEntry[] = []
  let total = 0
  for (let index = entries.length - 1; index >= 0; index -= 1) {
    const entry = entries[index]
    if (!entry || kept.length >= TEXT_HISTORY_LIMIT) break
    total += entry.text.length
    if (kept.length > 0 && total > TEXT_HISTORY_MAX_CHARS) break
    kept.push(entry)
  }
  return kept.reverse()
}

function failureMessage(reason: unknown): string {
  if (reason instanceof Error) return reason.message
  if (typeof reason === "string") return reason
  return "源码操作失败"
}

export function SourceEditor({
  workspaceId,
  scopeId,
  path,
  line,
  onSaved,
}: SourceEditorProps) {
  const [file, setFile] = React.useState<SourceFile | null>(null)
  const [draft, setDraft] = React.useState("")
  const [loading, setLoading] = React.useState(true)
  const [saving, setSaving] = React.useState(false)
  const [undoing, setUndoing] = React.useState(false)
  const [error, setError] = React.useState<string | null>(null)
  const [conflict, setConflict] = React.useState(false)
  const [git, setGit] = React.useState<GitStatus | null>(null)
  const [diff, setDiff] = React.useState<GitDiff | null>(null)
  const [showDiff, setShowDiff] = React.useState(false)
  const [showHistory, setShowHistory] = React.useState(false)
  const [snapshots, setSnapshots] = React.useState<SnapshotEntry[]>([])
  const [historyLoading, setHistoryLoading] = React.useState(false)
  const [restoringSnapshot, setRestoringSnapshot] = React.useState<string | null>(
    null
  )
  const [pendingDraft, setPendingDraft] = React.useState<DraftRecord | null>(null)
  const [draftStatus, setDraftStatus] = React.useState<
    "idle" | "saving" | "saved" | "error"
  >("idle")
  const [baseVersionOverride, setBaseVersionOverride] = React.useState<
    string | null
  >(null)
  const [autoSave, setAutoSave] = React.useState(() => {
    if (typeof window === "undefined") return true
    try {
      return window.localStorage.getItem("autotest.v5.editor.autoSave") !== "off"
    } catch {
      return true
    }
  })
  const [autoSavePaused, setAutoSavePaused] = React.useState(false)
  const [validation, setValidation] = React.useState<FileValidation | null>(null)
  const [validationText, setValidationText] = React.useState<string | null>(
    null
  )
  const [validating, setValidating] = React.useState(false)
  const [validationError, setValidationError] = React.useState<string | null>(
    null
  )
  const textareaRef = React.useRef<HTMLTextAreaElement>(null)
  const loadSeq = React.useRef(0)
  const focusKey = React.useRef("")
  const undoStackRef = React.useRef<TextHistoryEntry[]>([])
  const redoStackRef = React.useRef<TextHistoryEntry[]>([])
  const selectionRef = React.useRef({ start: 0, end: 0 })
  const lastTypingAtRef = React.useRef(0)
  const [historyButtons, setHistoryButtons] = React.useState({
    undo: false,
    redo: false,
  })
  const latestRef = React.useRef({
    file: null as SourceFile | null,
    draft: "",
    dirty: false,
    pendingDraft: null as DraftRecord | null,
    baseVersionOverride: null as string | null,
    autoSave: true,
  })

  const syncHistoryButtons = React.useCallback(() => {
    setHistoryButtons({
      undo: undoStackRef.current.length > 0,
      redo: redoStackRef.current.length > 0,
    })
  }, [])

  const resetTextHistory = React.useCallback(() => {
    undoStackRef.current = []
    redoStackRef.current = []
    selectionRef.current = { start: 0, end: 0 }
    lastTypingAtRef.current = 0
    syncHistoryButtons()
  }, [syncHistoryButtons])

  const refreshGit = React.useCallback(async () => {
    try {
      setGit(await getGitStatus(workspaceId, scopeId))
    } catch (reason) {
      setGit({ available: false, reason: failureMessage(reason) })
    }
  }, [scopeId, workspaceId])

  const validateContent = React.useCallback(
    async (text: string) => {
      setValidating(true)
      setValidationError(null)
      try {
        const result = await validateSourceFile(
          workspaceId,
          scopeId,
          path,
          text
        )
        setValidation(result)
        setValidationText(text)
      } catch (reason) {
        setValidation(null)
        setValidationText(null)
        setValidationError(failureMessage(reason))
      } finally {
        setValidating(false)
      }
    },
    [path, scopeId, workspaceId]
  )

  const load = React.useCallback(async () => {
    const seq = ++loadSeq.current
    resetTextHistory()
    setLoading(true)
    setError(null)
    setConflict(false)
    setDiff(null)
    setShowDiff(false)
    setShowHistory(false)
    setSnapshots([])
    setHistoryLoading(false)
    setRestoringSnapshot(null)
    setPendingDraft(null)
    setDraftStatus("idle")
    setBaseVersionOverride(null)
    setAutoSavePaused(false)
    setValidation(null)
    setValidationText(null)
    setValidationError(null)
    try {
      const [next, storedDraft] = await Promise.all([
        readSourceFile(workspaceId, scopeId, path),
        getDraft(workspaceId, scopeId, path).catch(() => null),
      ])
      if (seq !== loadSeq.current) return
      setFile(next)
      setDraft(next.text)
      if (storedDraft && storedDraft.text !== next.text) {
        setPendingDraft(storedDraft)
      } else if (storedDraft) {
        void clearDraft(workspaceId, scopeId, path).catch(() => {})
      }
      void validateContent(next.text)
    } catch (reason) {
      if (seq !== loadSeq.current) return
      setFile(null)
      setDraft("")
      setError(failureMessage(reason))
    } finally {
      if (seq === loadSeq.current) setLoading(false)
    }
    void refreshGit()
  }, [path, refreshGit, resetTextHistory, scopeId, validateContent, workspaceId])

  React.useEffect(() => {
    void load()
  }, [load])

  const dirty = file !== null && draft !== file.text

  const recordTextChange = React.useCallback(
    (next: string) => {
      const now = Date.now()
      if (now - lastTypingAtRef.current > TEXT_TYPING_SESSION_MS) {
        const selection = selectionRef.current
        undoStackRef.current = trimTextHistory([
          ...undoStackRef.current,
          {
            text: draft,
            selectionStart: selection.start,
            selectionEnd: selection.end,
          },
        ])
      }
      redoStackRef.current = []
      lastTypingAtRef.current = now
      setDraft(next)
      syncHistoryButtons()
    },
    [draft, syncHistoryButtons]
  )

  const applyTextHistory = React.useCallback(
    (direction: "undo" | "redo") => {
      const sourceRef = direction === "undo" ? undoStackRef : redoStackRef
      const targetRef = direction === "undo" ? redoStackRef : undoStackRef
      const source = sourceRef.current
      const entry = source[source.length - 1]
      if (!entry) return
      const element = textareaRef.current
      targetRef.current = trimTextHistory([
        ...targetRef.current,
        {
          text: draft,
          selectionStart: element?.selectionStart ?? 0,
          selectionEnd: element?.selectionEnd ?? 0,
        },
      ])
      sourceRef.current = source.slice(0, -1)
      lastTypingAtRef.current = 0
      setDraft(entry.text)
      syncHistoryButtons()
      window.requestAnimationFrame(() => {
        const targetElement = textareaRef.current
        if (!targetElement) return
        targetElement.focus()
        const start = Math.min(entry.selectionStart, entry.text.length)
        const end = Math.min(entry.selectionEnd, entry.text.length)
        targetElement.setSelectionRange(start, end)
      })
    },
    [draft, syncHistoryButtons]
  )

  React.useEffect(() => {
    latestRef.current = {
      file,
      draft,
      dirty,
      pendingDraft,
      baseVersionOverride,
      autoSave,
    }
  }, [autoSave, baseVersionOverride, dirty, draft, file, pendingDraft])

  React.useEffect(() => {
    return registerEditFlusher(async () => {
      const current = latestRef.current
      if (
        !current.file ||
        !current.dirty ||
        !current.file.writable ||
        current.pendingDraft
      ) {
        return true
      }
      if (current.autoSave) {
        try {
          await writeSourceFile(
            workspaceId,
            scopeId,
            path,
            current.draft,
            current.baseVersionOverride ?? current.file.version
          )
          await clearDraft(workspaceId, scopeId, path).catch(() => {})
          return true
        } catch {
          try {
            await saveDraft(
              workspaceId,
              scopeId,
              path,
              current.draft,
              current.baseVersionOverride ?? current.file.version
            )
          } catch {
            // The close handler treats false as "do not silently close".
          }
          return false
        }
      }
      try {
        await saveDraft(
          workspaceId,
          scopeId,
          path,
          current.draft,
          current.baseVersionOverride ?? current.file.version
        )
        return true
      } catch {
        return false
      }
    })
  }, [path, scopeId, workspaceId])

  React.useEffect(() => {
    if (!file || !file.writable || !dirty || pendingDraft) return
    const timer = window.setTimeout(() => {
      setDraftStatus("saving")
      void saveDraft(
        workspaceId,
        scopeId,
        path,
        draft,
        baseVersionOverride ?? file.version
      )
        .then(() => setDraftStatus("saved"))
        .catch(() => setDraftStatus("error"))
    }, 700)
    return () => window.clearTimeout(timer)
  }, [
    baseVersionOverride,
    dirty,
    draft,
    file,
    path,
    pendingDraft,
    scopeId,
    workspaceId,
  ])

  React.useEffect(() => {
    if (!file || loading || !line || line < 1) return
    const key = `${file.path}:${line}`
    if (focusKey.current === key) return
    focusKey.current = key
    const target = textareaRef.current
    if (!target) return
    const lines = file.text.split("\n")
    const lineIndex = Math.min(Math.max(line - 1, 0), Math.max(lines.length - 1, 0))
    let offset = 0
    for (let index = 0; index < lineIndex; index += 1) {
      offset += (lines[index]?.length ?? 0) + 1
    }
    const end = offset + (lines[lineIndex]?.length ?? 0)
    const total = Math.max(file.text.length, 1)
    target.focus()
    target.setSelectionRange(offset, end)
    target.scrollTop = Math.max(
      0,
      Math.round((offset / total) * target.scrollHeight) - target.clientHeight / 3
    )
  }, [file, line, loading])

  const save = React.useCallback(async (auto = false) => {
    if (!file || !dirty || !file.writable || saving) return
    const savedDraft = draft
    setSaving(true)
    setError(null)
    setConflict(false)
    try {
      const next = await writeSourceFile(
        workspaceId,
        scopeId,
        path,
        draft,
        baseVersionOverride ?? file.version
      )
      setFile(next)
      setBaseVersionOverride(null)
      setAutoSavePaused(false)
      if (latestRef.current.draft === savedDraft) {
        setDraft(next.text)
        setDraftStatus("idle")
        void clearDraft(workspaceId, scopeId, path).catch(() => {})
      }
      if (!auto) toast.success("已保存")
      if (!auto) void validateContent(next.text)
      onSaved?.()
      void refreshGit()
    } catch (reason) {
      setAutoSavePaused(true)
      if (reason instanceof StructureError && reason.code === "E_V5_FILE_CONFLICT") {
        setConflict(true)
        setError("文件已被其他窗口或进程修改，请先重新读取后再保存。")
      } else {
        setError(failureMessage(reason))
      }
    } finally {
      setSaving(false)
    }
  }, [
    baseVersionOverride,
    dirty,
    draft,
    file,
    onSaved,
    path,
    refreshGit,
    saving,
    scopeId,
    validateContent,
    workspaceId,
  ])

  React.useEffect(() => {
    if (!autoSave || autoSavePaused || saving || undoing || pendingDraft) return
    if (!file?.writable || !dirty) return
    const timer = window.setTimeout(() => {
      void save(true)
    }, 900)
    return () => window.clearTimeout(timer)
  }, [
    autoSave,
    autoSavePaused,
    dirty,
    file?.writable,
    pendingDraft,
    save,
    saving,
    undoing,
  ])

  const undo = React.useCallback(async () => {
    if (!file || !file.writable || undoing) return
    setUndoing(true)
    setError(null)
    setConflict(false)
    try {
      const next = await undoSourceFile(workspaceId, scopeId, path)
      setFile(next)
      setDraft(next.text)
      resetTextHistory()
      setBaseVersionOverride(null)
      setAutoSavePaused(false)
      setDraftStatus("idle")
      void clearDraft(workspaceId, scopeId, path).catch(() => {})
      toast.success("已撤销上次保存")
      void validateContent(next.text)
      onSaved?.()
      void refreshGit()
    } catch (reason) {
      if (reason instanceof StructureError && reason.code === "E_V5_NO_SNAPSHOT") {
        setError("没有可撤销的保存快照。")
      } else {
        setError(failureMessage(reason))
      }
    } finally {
      setUndoing(false)
    }
  }, [
    file,
    onSaved,
    path,
    refreshGit,
    resetTextHistory,
    scopeId,
    undoing,
    validateContent,
    workspaceId,
  ])

  const loadHistory = React.useCallback(async () => {
    if (!file) return
    setHistoryLoading(true)
    try {
      setSnapshots(await listSourceSnapshots(workspaceId, scopeId, path))
    } catch (reason) {
      setError(failureMessage(reason))
    } finally {
      setHistoryLoading(false)
    }
  }, [file, path, scopeId, workspaceId])

  const toggleHistory = React.useCallback(() => {
    if (showHistory) {
      setShowHistory(false)
      return
    }
    setShowHistory(true)
    void loadHistory()
  }, [loadHistory, showHistory])

  const restore = React.useCallback(
    async (snapshot: SnapshotEntry) => {
      if (
        !file?.writable ||
        dirty ||
        pendingDraft ||
        restoringSnapshot ||
        undoing
      ) {
        return
      }
      setRestoringSnapshot(snapshot.id)
      setError(null)
      setConflict(false)
      try {
        const next = await restoreSourceSnapshot(
          workspaceId,
          scopeId,
          path,
          snapshot.id
        )
        setFile(next)
        setDraft(next.text)
        resetTextHistory()
        setBaseVersionOverride(null)
        setAutoSavePaused(false)
        setDraftStatus("idle")
        void clearDraft(workspaceId, scopeId, path).catch(() => {})
        toast.success("已恢复历史版本")
        void validateContent(next.text)
        onSaved?.()
        void refreshGit()
        await loadHistory()
      } catch (reason) {
        if (reason instanceof StructureError && reason.code === "E_V5_NO_SNAPSHOT") {
          setError("保存快照不存在或已过期。")
        } else {
          setError(failureMessage(reason))
        }
      } finally {
        setRestoringSnapshot(null)
      }
    },
    [
      dirty,
      file?.writable,
      loadHistory,
      onSaved,
      path,
      pendingDraft,
      refreshGit,
      resetTextHistory,
      restoringSnapshot,
      scopeId,
      undoing,
      validateContent,
      workspaceId,
    ]
  )

  const reload = React.useCallback(() => {
    if (
      dirty &&
      !window.confirm(
        "重新读取会丢弃当前缓冲区；草稿仍保留在草稿区，之后可以恢复。继续？"
      )
    ) {
      return
    }
    void load()
  }, [dirty, load])

  const restoreDraft = React.useCallback(() => {
    if (!pendingDraft) return
    setDraft(pendingDraft.text)
    resetTextHistory()
    setBaseVersionOverride(pendingDraft.baseVersion ?? null)
    setPendingDraft(null)
    setDraftStatus("saved")
  }, [pendingDraft, resetTextHistory])

  const discardDraft = React.useCallback(async () => {
    if (!pendingDraft) return
    try {
      await clearDraft(workspaceId, scopeId, path)
      setPendingDraft(null)
      setDraftStatus("idle")
    } catch (reason) {
      setError(failureMessage(reason))
    }
  }, [path, pendingDraft, scopeId, workspaceId])

  const toggleAutoSave = React.useCallback(() => {
    const next = !autoSave
    setAutoSave(next)
    setAutoSavePaused(false)
    try {
      window.localStorage.setItem(
        "autotest.v5.editor.autoSave",
        next ? "on" : "off"
      )
    } catch {
      // A locked-down webview can deny localStorage; the in-memory preference
      // still applies for this editor session.
    }
  }, [autoSave])

  const toggleDiff = React.useCallback(async () => {
    if (showDiff) {
      setShowDiff(false)
      return
    }
    setShowDiff(true)
    if (diff) return
    try {
      setDiff(await getGitDiff(workspaceId, scopeId, path))
    } catch (reason) {
      setError(failureMessage(reason))
    }
  }, [diff, path, scopeId, showDiff, workspaceId])

  const lineCount = draft.split("\n").length
  const canUndoText = historyButtons.undo
  const canRedoText = historyButtons.redo
  const validationStale =
    validation !== null &&
    validationText !== null &&
    validationText !== draft
  const validationKindLabel =
    validation?.kind === "python"
      ? "Python 语法"
      : validation?.kind === "yaml"
        ? "YAML 语法"
        : validation?.kind === "json"
          ? "JSON 语法"
          : "当前文件类型"

  return (
    <section className="rounded-2xl border border-border/80 bg-background p-4">
      <div className="flex flex-wrap items-start gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <FileCodeIcon className="size-4 text-muted-foreground" />
            <h3 className="m-0 min-w-0 break-all font-mono text-[12px] font-semibold">
              {file?.path ?? path}
            </h3>
            {loading ? (
              <LoaderCircleIcon className="size-3.5 animate-spin text-muted-foreground" />
            ) : null}
            {dirty ? (
              <Badge
                variant="outline"
                className="h-[20px] border-amber-500/30 bg-amber-500/10 px-1.5 text-[10px] text-amber-700 dark:text-amber-300"
              >
                未保存
              </Badge>
            ) : null}
            {file && !file.writable ? (
              <Badge
                variant="outline"
                className="h-[20px] px-1.5 text-[10px] text-muted-foreground"
                title={file.readOnlyReason ?? undefined}
              >
                只读
              </Badge>
            ) : null}
            {git?.available ? (
              <span className="inline-flex items-center gap-1 text-[10.5px] text-muted-foreground">
                <GitBranchIcon className="size-3" />
                {git.branch ?? "HEAD"}
                {git.dirty ? " · 有改动" : " · 干净"}
              </span>
            ) : null}
          </div>
          {file && !file.writable && file.readOnlyReason ? (
            <div className="mt-1 text-[10.5px] leading-relaxed text-muted-foreground">
              {file.readOnlyReason}
            </div>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center justify-end gap-1.5">
          <label
            className="inline-flex cursor-pointer items-center gap-1 text-[10.5px] text-muted-foreground"
            title="编辑停止 900ms 后自动保存到文件；关闭时仍会先补存草稿在失败场景"
          >
            <input
              type="checkbox"
              checked={autoSave}
              onChange={toggleAutoSave}
              disabled={!file?.writable || loading}
              className="size-3 accent-foreground"
            />
            自动保存
          </label>
          {autoSavePaused ? (
            <Badge
              variant="outline"
              className="h-[18px] border-amber-500/30 bg-amber-500/10 px-1 text-[9.5px] text-amber-700 dark:text-amber-300"
            >
              自动保存暂停
            </Badge>
          ) : null}
          <Button
            size="xs"
            onClick={() => void save()}
            disabled={!dirty || !file?.writable || saving || loading}
            title="保存（Ctrl/Cmd+S）；保留原文件 BOM/EOL"
          >
            {saving ? (
              <LoaderCircleIcon className="animate-spin" />
            ) : (
              <SaveIcon />
            )}
            {saving ? "保存中…" : "保存"}
          </Button>
          <Button
            size="icon-xs"
            variant="ghost"
            onClick={() => applyTextHistory("undo")}
            disabled={
              !file?.writable ||
              loading ||
              saving ||
              undoing ||
              Boolean(pendingDraft) ||
              Boolean(restoringSnapshot) ||
              !canUndoText
            }
            title="撤销编辑（Ctrl/Cmd+Z）"
          >
            <Undo2Icon />
          </Button>
          <Button
            size="icon-xs"
            variant="ghost"
            onClick={() => applyTextHistory("redo")}
            disabled={
              !file?.writable ||
              loading ||
              saving ||
              undoing ||
              Boolean(pendingDraft) ||
              Boolean(restoringSnapshot) ||
              !canRedoText
            }
            title="重做编辑（Ctrl/Cmd+Shift+Z 或 Ctrl+Y）"
          >
            <Redo2Icon />
          </Button>
          <Button
            size="xs"
            variant="outline"
            onClick={() => void undo()}
            disabled={
              !file?.writable ||
              undoing ||
              loading ||
              dirty ||
              Boolean(pendingDraft)
            }
            title="恢复上次保存前的文件快照"
          >
            {undoing ? (
              <LoaderCircleIcon className="animate-spin" />
            ) : (
              <Undo2Icon />
            )}
            撤销保存
          </Button>
          <Button
            size="xs"
            variant="ghost"
            onClick={toggleHistory}
            disabled={loading}
            title="查看状态目录中的保存快照"
          >
            <HistoryIcon />
            {showHistory ? "收起历史" : "历史"}
          </Button>
          <Button
            size="xs"
            variant="ghost"
            onClick={reload}
            disabled={loading || saving || undoing}
            title="放弃未保存修改并重新读取"
          >
            <RotateCcwIcon />
            重读
          </Button>
          {git?.available ? (
            <Button
              size="xs"
              variant="ghost"
              onClick={() => void toggleDiff()}
              disabled={loading}
              title="查看当前文件的 Git diff"
            >
              <DiffIcon />
              {showDiff ? "收起差异" : "差异"}
            </Button>
          ) : null}
          <Button
            size="xs"
            variant="ghost"
            onClick={() => void validateContent(draft)}
            disabled={loading || validating}
            title="校验当前缓冲区：编译 Python / 解析 YAML/JSON；不执行项目代码"
          >
            {validating ? (
              <LoaderCircleIcon className="animate-spin" />
            ) : (
              <ShieldCheckIcon />
            )}
            校验
          </Button>
        </div>
      </div>

      {showHistory ? (
        <section className="mt-2 flex max-h-48 flex-col gap-1.5 overflow-auto rounded-lg border border-border bg-muted/20 px-3 py-2">
          <div className="flex items-center gap-2 text-[10.5px]">
            <HistoryIcon className="size-3.5 text-muted-foreground" />
            <span className="font-medium">保存历史</span>
            <span className="text-muted-foreground">
              状态目录快照；恢复前会先保存当前内容。
            </span>
            <span className="flex-1" />
            <Button
              size="xs"
              variant="ghost"
              onClick={() => void loadHistory()}
              disabled={historyLoading}
            >
              {historyLoading ? (
                <LoaderCircleIcon className="animate-spin" />
              ) : (
                <RefreshCwIcon />
              )}
              刷新
            </Button>
          </div>
          {dirty || pendingDraft ? (
            <p className="m-0 text-[10.5px] text-amber-700 dark:text-amber-300">
              当前有未保存修改或待恢复草稿；保存或重读后再恢复历史版本。
            </p>
          ) : null}
          {snapshots.length === 0 ? (
            <p className="m-0 text-[10.5px] text-muted-foreground">
              {historyLoading ? "读取历史…" : "还没有保存快照。"}
            </p>
          ) : (
            snapshots.map((snapshot) => (
              <div
                key={snapshot.id}
                className="flex items-center gap-2 text-[10.5px]"
              >
                <span className="font-mono text-muted-foreground">
                  {snapshot.id}
                </span>
                <span className="text-muted-foreground">
                  {formatScannedAt(snapshot.savedAt)}
                </span>
                <span className="text-muted-foreground">{snapshot.size} B</span>
                <span className="flex-1" />
                <Button
                  size="xs"
                  variant="outline"
                  onClick={() => void restore(snapshot)}
                  disabled={
                    !file?.writable ||
                    dirty ||
                    Boolean(pendingDraft) ||
                    Boolean(restoringSnapshot) ||
                    undoing
                  }
                >
                  {restoringSnapshot === snapshot.id ? (
                    <LoaderCircleIcon className="animate-spin" />
                  ) : (
                    <RotateCcwIcon />
                  )}
                  恢复
                </Button>
              </div>
            ))
          )}
        </section>
      ) : null}

      {error ? (
        <div className="mt-2 flex items-start gap-2 rounded-lg border border-destructive/30 bg-destructive/5 px-2.5 py-2 text-[11px] text-destructive">
          <TriangleAlertIcon className="mt-0.5 size-3.5 shrink-0" />
          <span className="min-w-0 flex-1">{error}</span>
          {conflict ? (
            <button
              type="button"
              className="shrink-0 underline-offset-2 hover:underline"
              onClick={reload}
            >
              重新读取
            </button>
          ) : null}
        </div>
      ) : null}

      {pendingDraft ? (
        <div className="mt-2 rounded-lg border border-amber-500/30 bg-amber-500/5 px-2.5 py-2 text-[11px] leading-relaxed text-amber-900 dark:text-amber-200">
          <div className="flex flex-wrap items-center gap-2">
            <span>
              发现未落盘草稿，保存于 {formatScannedAt(pendingDraft.updatedAt)}，基于版本{" "}
              <span className="font-mono">
                {(pendingDraft.baseVersion ?? "unknown").slice(0, 8)}
              </span>
              。
            </span>
            {pendingDraft.baseVersion &&
            file &&
            pendingDraft.baseVersion !== file.version ? (
              <Badge
                variant="outline"
                className="h-[18px] border-amber-500/40 bg-amber-500/10 px-1 text-[9.5px] text-amber-800 dark:text-amber-200"
              >
                基于旧版本
              </Badge>
            ) : null}
            <span className="ml-auto flex items-center gap-1.5">
              <Button size="xs" variant="outline" onClick={restoreDraft}>
                恢复草稿
              </Button>
              <Button
                size="xs"
                variant="ghost"
                onClick={() => void discardDraft()}
              >
                丢弃草稿
              </Button>
            </span>
          </div>
          {pendingDraft.baseVersion &&
          file &&
          pendingDraft.baseVersion !== file.version ? (
            <div className="mt-1 text-[10.5px] text-amber-800/80 dark:text-amber-200/80">
              文件在草稿保存后已经变化。恢复草稿并保存时会按草稿的基线版本做冲突检查。
            </div>
          ) : null}
        </div>
      ) : null}

      <div className="relative mt-2">
        {loading && !file ? (
          <div className="flex h-60 items-center justify-center rounded-lg border border-border/70 bg-muted/20 text-[11px] text-muted-foreground">
            <LoaderCircleIcon className="mr-1.5 size-3.5 animate-spin" />
            读取源码…
          </div>
        ) : (
          <textarea
            ref={textareaRef}
            value={draft}
            onChange={(event) => recordTextChange(event.target.value)}
            onSelect={(event) => {
              selectionRef.current = {
                start: event.currentTarget.selectionStart,
                end: event.currentTarget.selectionEnd,
              }
            }}
            onKeyDown={(event) => {
              const modifier = event.ctrlKey || event.metaKey
              const key = event.key.toLowerCase()
              if (modifier && key === "s") {
                event.preventDefault()
                void save()
                return
              }
              if (modifier && key === "z") {
                event.preventDefault()
                applyTextHistory(event.shiftKey ? "redo" : "undo")
                return
              }
              if (modifier && key === "y") {
                event.preventDefault()
                applyTextHistory("redo")
              }
            }}
            readOnly={!file?.writable || loading || Boolean(pendingDraft)}
            spellCheck={false}
            wrap="off"
            className={cn(
              "min-h-[320px] w-full resize-y rounded-lg border border-border/70 bg-muted/20 p-3 font-mono text-[11px] leading-relaxed text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring/40",
              !file?.writable && "cursor-default opacity-80"
            )}
            aria-label={`源码 ${file?.path ?? path}`}
          />
        )}
      </div>
      <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-muted-foreground">
        <span>{lineCount} 行</span>
        {file ? <span>{file.size} 字节</span> : null}
        {file ? (
          <span>
            {file.eol.toUpperCase()}
            {file.bom ? " · UTF-8 BOM" : " · UTF-8"}
          </span>
        ) : null}
        {file ? <span>版本 {file.version.slice(0, 8)}</span> : null}
        {file?.writable ? <span>可编辑</span> : null}
        {draftStatus === "saving" ? (
          <span>草稿保存中…</span>
        ) : draftStatus === "saved" ? (
          <span>草稿已保存</span>
        ) : draftStatus === "error" ? (
          <span className="text-amber-700 dark:text-amber-300">草稿保存失败</span>
        ) : null}
        {git && !git.available ? (
          <span title={git.reason ?? undefined}>未发现 Git 仓库</span>
        ) : null}
      </div>

      <div className="mt-2 rounded-lg border border-border/70 bg-muted/20 px-2.5 py-2">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px]">
          <ShieldCheckIcon className="size-3.5 text-muted-foreground" />
          <span className="font-medium text-muted-foreground">语法校验</span>
          {validation ? (
            <span className="text-[10px] text-muted-foreground">
              {validationKindLabel}
              {validation.checkedAt
                ? ` · ${formatScannedAt(validation.checkedAt)}`
                : ""}
            </span>
          ) : null}
          {validationStale ? (
            <Badge
              variant="outline"
              className="h-[18px] border-amber-500/30 bg-amber-500/10 px-1 text-[9.5px] text-amber-700 dark:text-amber-300"
            >
              内容已变化
            </Badge>
          ) : null}
        </div>
        {validationError ? (
          <div className="mt-1.5 flex items-start gap-1.5 text-[10.5px] leading-relaxed text-destructive">
            <TriangleAlertIcon className="mt-0.5 size-3 shrink-0" />
            <span>{validationError}</span>
          </div>
        ) : validating ? (
          <div className="mt-1.5 text-[10.5px] text-muted-foreground">
            <LoaderCircleIcon className="mr-1 inline size-3 animate-spin" />
            校验中…
          </div>
        ) : !validation ? (
          <div className="mt-1.5 text-[10.5px] text-muted-foreground">
            尚未校验；点击“校验”检查当前缓冲区。
          </div>
        ) : validation.kind === "text" ? (
          <div className="mt-1.5 text-[10.5px] text-muted-foreground">
            该文件类型暂不提供语法校验。
          </div>
        ) : validation.diagnostics.length === 0 ? (
          <div className="mt-1.5 text-[10.5px] text-emerald-700 dark:text-emerald-300">
            未发现语法问题。
          </div>
        ) : (
          <div className="mt-1.5 flex flex-col gap-1">
            {validation.diagnostics.map((diagnostic, index) => (
              <div
                key={`${diagnostic.code}:${diagnostic.line}:${diagnostic.column}:${index}`}
                className="flex items-start gap-2 text-[10.5px] leading-relaxed"
              >
                <Badge
                  variant="outline"
                  className={cn(
                    "h-[18px] shrink-0 px-1 text-[9.5px]",
                    diagnostic.severity === "error"
                      ? "border-red-500/30 bg-red-500/10 text-red-700 dark:text-red-300"
                      : "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300"
                  )}
                >
                  {diagnostic.code}
                </Badge>
                <span className="min-w-0 flex-1 break-words text-foreground">
                  {diagnostic.line > 0
                    ? `第 ${diagnostic.line} 行${diagnostic.column > 0 ? `第 ${diagnostic.column} 列` : ""}：`
                    : ""}
                  {diagnostic.message}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      {showDiff ? (
        <div className="mt-3 border-t border-border/60 pt-2.5">
          <div className="flex items-center gap-1.5 text-[11px] font-medium text-muted-foreground">
            <DiffIcon className="size-3.5" />
            当前文件 Git diff
          </div>
          {!diff ? (
            <div className="mt-2 text-[10.5px] text-muted-foreground">
              <LoaderCircleIcon className="mr-1 inline size-3 animate-spin" />
              读取差异…
            </div>
          ) : !diff.available ? (
            <div className="mt-2 text-[10.5px] text-muted-foreground">
              {diff.reason ?? "无法读取 Git diff。"}
            </div>
          ) : diff.patch.trim() === "" ? (
            <div className="mt-2 text-[10.5px] text-muted-foreground">
              {diff.tracked === false
                ? "该文件尚未被 Git 跟踪，当前没有 tracked diff。"
                : "当前文件没有未提交改动。"}
            </div>
          ) : (
            <pre className="m-0 mt-2 max-h-80 overflow-auto whitespace-pre rounded-lg bg-muted/30 p-3 font-mono text-[10px] leading-relaxed text-muted-foreground">
              {diff.patch}
            </pre>
          )}
          {diff?.truncated ? (
            <div className="mt-1 text-[10px] text-muted-foreground">
              差异超过 512KB，已截断。
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  )
}
