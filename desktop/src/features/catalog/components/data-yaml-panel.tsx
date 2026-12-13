/**
 * 左侧 YAML 源面板：与用例页的代码面板同一套交互。
 *
 * 「整个文件」默认就是编辑器（行号、YAML 高亮、停顿后自动保存、乐观锁冲突
 * 三选、定位），编辑器自己 `readText` 读写磁盘原文；「当前组」是只读片段，
 * 凭据默认遮罩（可显式显示原文）。遮罩 / 换行只作用于只读片段，编辑器的内容
 * 始终是磁盘原文（LF）。
 *
 * 两个视图都常驻，只切可见性：切到「当前组」不再卸载编辑器，切回来时光标、
 * 滚动位置和未落盘的输入都还在。
 */

import * as React from "react"
import { cn } from "cn"
import {
  CopyIcon,
  CrosshairIcon,
  EyeIcon,
  EyeOffIcon,
  FileCodeIcon,
  WrapTextIcon,
} from "lucide-react"

import { PaneTool } from "@/components/pane-tool"

import { CodeEditor, type EditorHandle } from "@/features/editing/components/code-editor"
import { CodeViewer } from "@/features/editing/components/code-viewer"
import { openExternally } from "@/features/editing/client"
import { useProjectProfile } from "@/features/editing/use-project-profile"
import { canEdit } from "@/lib/engine-profile"
import { useWorkspaceState } from "@/features/workspace/store"
import { useFileSource } from "@/features/workspace/use-file-source"

import {
  findGroupRange,
  hasPlaintextSecrets,
  maskYamlSource,
} from "../lib/yaml-source"
import type { DataGroup } from "../types"

export type DataYamlPanelProps = {
  group: DataGroup | null
  reveal: boolean
  onToggleReveal: () => void
  onCopy: (text: string, message: string) => void
  /** 切文件时旧文件的最后一次写回失败（编辑器已经换了目标，只能在这里提示）。 */
  onNotify?: (message: string, kind?: "warn") => void
  /** 再次点击当前列表行时递增，用于把源滚到当前 group。 */
  locateSignal?: number
}

type Snippet = {
  text: string
  firstLine: number
}

/** 当前组的只读片段：直接从文件快照里切，遮罩只改内容、不增删行。 */
function snippetOf(
  group: DataGroup,
  reveal: boolean,
  fileSource?: string
): Snippet | null {
  if (!fileSource) return null
  const range = findGroupRange(fileSource, group.group)
  if (!range) return null
  const lines = maskYamlSource(fileSource, reveal).split("\n")
  return {
    text: lines.slice(range.start - 1, range.end).join("\n"),
    firstLine: range.start,
  }
}

export function DataYamlPanel({
  group,
  reveal,
  onToggleReveal,
  onCopy,
  onNotify,
  locateSignal = 0,
}: DataYamlPanelProps) {
  // 「整个文件」与用例页一样默认就是编辑器，不再有「编辑 / 完成」开关。
  const [scope, setScope] = React.useState<"file" | "group">("file")
  const [wrap, setWrap] = React.useState(true)
  const [locateTick, setLocateTick] = React.useState(0)
  const editorRef = React.useRef<EditorHandle | null>(null)

  const workspace = useWorkspaceState()
  const { profile } = useProjectProfile()
  // YAML 片段跟随 data 投影版本：文件变化后重读，避免显示旧内容。
  // 编辑器不跟这个版本：只在切换文件时自己读取。
  const fileSource = useFileSource(
    undefined,
    group ? group.path : null,
    workspace.versions.data ?? null
  )
  const fileText = fileSource.content?.text

  // 草稿 group 还没进任何文件：保持只读片段，不打开编辑器去读一个不存在的文件。
  const isDraft = group?.draft === true
  const showFile = scope === "file" && !isDraft
  // 当前 group 在文件里的行范围：只用于编辑器高亮与定位；改过 group 名之后为 null。
  const fileRange = React.useMemo(
    () => (fileText && group ? findGroupRange(fileText, group.group) : null),
    [fileText, group]
  )
  const hasSecrets = React.useMemo(
    () => (fileText ? hasPlaintextSecrets(fileText) : false),
    [fileText]
  )
  const editable = canEdit(profile)
  const snippet = React.useMemo(
    () => (group && !showFile ? snippetOf(group, reveal, fileText) : null),
    [fileText, group, reveal, showFile]
  )
  // 稳定回调：编辑器是 React.memo，否则面板每次渲染都会让它重渲染。
  const reloadSource = fileSource.reload
  const handleSaved = React.useCallback(() => {
    reloadSource()
  }, [reloadSource])
  const handleFlushError = React.useCallback(
    (reason: unknown, path: string) => {
      onNotify?.(
        `${path} 的改动保存失败：${
          reason instanceof Error ? reason.message : "未知错误"
        }`,
        "warn"
      )
    },
    [onNotify]
  )

  if (!group) {
    return (
      <div className="cat-yaml-panel" aria-label="YAML 源">
        <div className="pane-head">
          <FileCodeIcon
            className="size-3 shrink-0 text-muted-foreground/70"
            aria-hidden="true"
          />
          <span className="pane-title">YAML 源</span>
        </div>
        <div className="flex min-h-0 flex-1 items-center justify-center px-6 text-center text-xs leading-relaxed text-muted-foreground/60">
          从数据列表选择一个数据组，
          <br />
          这里会显示并编辑完整的 YAML 源文件。
        </div>
      </div>
    )
  }

  const copyVisible = () => {
    if (showFile) {
      // 复制编辑器里的文档：面板的文件快照可能落后不到 800ms 的自动保存。
      onCopy(
        editorRef.current?.getText() ?? fileText ?? "",
        "已复制 YAML 文件（原文）"
      )
      return
    }
    const masked = reveal ? "含凭据原文" : "凭据已遮罩"
    onCopy(snippet?.text ?? "", `已复制 YAML 片段（${masked}）`)
  }

  const locate = () => setLocateTick((value) => value + 1)

  const openExternal = () => {
    const target = fileSource.content?.absolutePath
    if (!target) return
    void openExternally(target).catch(() => undefined)
  }

  return (
    <div
      className="cat-yaml-panel"
      aria-label={`YAML 源：${group.file}#${group.group}`}
    >
      <div className="pane-head">
        <FileCodeIcon
          className="size-3 shrink-0 text-muted-foreground/70"
          aria-hidden="true"
        />
        <code className="cat-yaml-file pane-file" title={`${group.path}#${group.group}`}>
          {group.file}
        </code>

        <div className="ml-auto flex shrink-0 items-center gap-0.5">
          {isDraft ? null : (
            <div
              role="group"
              aria-label="YAML 范围"
              className="cat-yaml-scope inline-flex h-[22px] items-center rounded border border-border bg-background p-px"
            >
              <button
                type="button"
                aria-pressed={showFile}
                title="整个文件：可编辑，停顿后自动保存"
                onClick={() => setScope("file")}
                className={cn(
                  "h-[18px] rounded-[4px] px-1.5 text-[10px] whitespace-nowrap transition-colors",
                  showFile
                    ? "bg-muted text-foreground"
                    : "text-muted-foreground hover:text-foreground"
                )}
              >
                整个文件
              </button>
              <button
                type="button"
                aria-pressed={!showFile}
                title="当前组：只读片段"
                onClick={() => setScope("group")}
                className={cn(
                  "h-[18px] rounded-[4px] px-1.5 text-[10px] whitespace-nowrap transition-colors",
                  !showFile
                    ? "bg-muted text-foreground"
                    : "text-muted-foreground hover:text-foreground"
                )}
              >
                当前组
              </button>
            </div>
          )}

          <span
            className="cat-yaml-scope mx-0.5 h-3 w-px bg-border"
            aria-hidden="true"
          />

          <PaneTool label="定位到当前数据组" onClick={locate}>
            <CrosshairIcon className="size-3" aria-hidden="true" />
          </PaneTool>
          {showFile ? null : (
            <PaneTool
              label={
                wrap
                  ? "自动换行：已开启（点击关闭）"
                  : "自动换行：已关闭（点击开启）"
              }
              active={wrap}
              pressed={wrap}
              dot
              onClick={() => setWrap((value) => !value)}
            >
              <WrapTextIcon className="size-3" aria-hidden="true" />
            </PaneTool>
          )}
          {!showFile && hasSecrets ? (
            <PaneTool
              label={reveal ? "遮罩凭据" : "显示凭据原文"}
              active={reveal}
              pressed={reveal}
              onClick={onToggleReveal}
            >
              {reveal ? (
                <EyeOffIcon className="size-3" aria-hidden="true" />
              ) : (
                <EyeIcon className="size-3" aria-hidden="true" />
              )}
            </PaneTool>
          ) : null}
          <PaneTool
            label={showFile ? "复制整个 YAML 文件" : "复制当前数据组 YAML"}
            onClick={copyVisible}
          >
            <CopyIcon className="size-3" aria-hidden="true" />
          </PaneTool>
          {editable ? null : (
            <button
              type="button"
              disabled={!fileSource.content?.absolutePath}
              title={
                fileSource.content?.absolutePath ??
                "该引擎不支持应用内编辑，且尚未读到文件绝对路径"
              }
              onClick={openExternal}
              className="h-[22px] rounded border border-border bg-background px-1.5 text-[10px] whitespace-nowrap text-muted-foreground transition-colors hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
            >
              外部打开
            </button>
          )}
        </div>
      </div>

      {group.draft ? (
        <div className="flex flex-none items-center gap-1.5 border-b border-border bg-violet-soft px-3 py-1 text-[10px] text-violet">
          <span className="font-medium">本地草稿</span>
          <span className="text-violet/70">· 源文件快照尚未包含该 group</span>
        </div>
      ) : null}

      <div className="relative flex min-h-0 flex-1 flex-col">
        <div
          className={showFile ? "flex min-h-0 flex-1 flex-col" : "hidden"}
          aria-hidden={!showFile}
        >
          <CodeEditor
            handleRef={editorRef}
            // 草稿还没有落到任何文件：不打开编辑器去读一个不存在的路径。
            path={isDraft ? null : group.path}
            profile={profile}
            language="yaml"
            ariaLabel="YAML 源"
            highlightRange={fileRange}
            highlightClassName="cat-yaml-hit"
            locateLine={fileRange?.start ?? null}
            locateKey={group.id}
            locateSignal={locateSignal + locateTick}
            visible={showFile}
            onSaved={handleSaved}
            onFlushError={handleFlushError}
          />
        </div>

        <div
          className={showFile ? "hidden" : "flex min-h-0 flex-1 flex-col"}
          aria-hidden={showFile}
        >
          {snippet ? (
            <CodeViewer
              text={snippet.text}
              language="yaml"
              ariaLabel="YAML 片段"
              startLine={snippet.firstLine}
              wrap={wrap}
              size="sm"
              className="min-h-0 flex-1"
              locateLine={1}
            />
          ) : (
            <div className="flex min-h-0 flex-1 items-center justify-center px-6 text-center text-xs leading-relaxed text-muted-foreground/60">
              {fileSource.status === "error"
                ? `读取 ${group.file} 失败：${fileSource.error ?? "未知错误"}`
                : "正在读取该数据组的源码…"}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
