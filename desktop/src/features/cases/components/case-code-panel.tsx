/**
 * 左侧用例代码面板。
 *
 * 标题栏与其他三个面板共用 `.pane-head`（src/index.css），和测试数据页同款；
 * 左侧直接显示文件路径，不再重复「用例代码」字样。
 *
 * 页面改成左右结构后，代码不再藏在表格下方的停靠面板里：左边整列铺开
 * 当前用例所在文件，右边是「用例列表 + 导航/详情」。两列都占满内容高度。
 *
 * 「整个文件 / 当前用例」两个视图常驻，只切可见性：切到只读片段不再卸载
 * 编辑器，切回来时光标与未落盘的输入都还在。
 */

import * as React from "react"
import { cn } from "cn"
import {
  CopyIcon,
  CrosshairIcon,
  FileCodeIcon,
  WrapTextIcon,
} from "lucide-react"

import { PaneTool } from "@/components/pane-tool"

import { CodeEditor } from "@/features/editing/components/code-editor"
import { CodeViewer } from "@/features/editing/components/code-viewer"
import {
  openExternally,
  validateCase,
  type EditDiagnostic,
} from "@/features/editing/client"
import { useProjectProfile } from "@/features/editing/use-project-profile"
import { canEdit } from "@/lib/engine-profile"
import { useWorkspaceState } from "@/features/workspace/store"
import { useFileSource } from "@/features/workspace/use-file-source"

import { definitionKey } from "../lib/case-health"
import { caseSourceFromText } from "../lib/case-source"
import { validationSummary } from "../lib/case-validation"
import type { CaseItem } from "../types"

export type CaseCodePanelProps = {
  item: CaseItem | null
  onCopy: (text: string, message: string) => void
  /** 切文件时旧文件最后一次写回失败的提示（编辑器已经卸载，只能在页面上提示）。 */
  onNotify?: (message: string, kind?: "warn") => void
  /** 外部递增：用例列表里再次点击当前用例时，把代码滚回它的首行。 */
  locateSignal?: number
}

export function CaseCodePanel({
  item,
  onCopy,
  onNotify,
  locateSignal = 0,
}: CaseCodePanelProps) {
  const workspace = useWorkspaceState()
  const fileUnit = item ? workspace.cases?.files[item.file] ?? null : null
  // 代码面板跟随 cases 投影版本：外部编辑后 watcher 推送新版本，文件重读。
  // 编辑器不跟这个版本：只在切换文件时自己读取。
  const fileSource = useFileSource(
    undefined,
    item?.file ?? null,
    workspace.versions.cases ?? null
  )
  const source = React.useMemo(
    () =>
      item && fileSource.content
        ? caseSourceFromText(
            item,
            fileSource.content.text,
            fileUnit?.ranges[definitionKey(item)] ?? null
          )
        : null,
    [item, fileSource.content, fileUnit]
  )
  const [scope, setScope] = React.useState<"case" | "file">("file")
  const [wrap, setWrap] = React.useState(true)
  const [diagnostics, setDiagnostics] = React.useState<EditDiagnostic[]>([])
  const validationSeq = React.useRef(0)
  const activeFile = item?.file ?? null
  const { profile } = useProjectProfile()
  const [locateTick, setLocateTick] = React.useState(0)
  // 稳定回调：编辑器是 React.memo，否则面板每次渲染都会让它重渲染。
  const reloadSource = fileSource.reload
  React.useEffect(() => {
    // A diagnostic belongs to one file. Switching files must not leave the
    // previous file's syntax error on screen.
    validationSeq.current += 1
    setDiagnostics([])
  }, [activeFile])
  const handleSaved = React.useCallback(() => {
    reloadSource()
    if (!activeFile) return
    const seq = ++validationSeq.current
    void validateCase(activeFile, undefined, { level: "syntax" })
      .then((result) => {
        if (seq !== validationSeq.current) return
        setDiagnostics(result.diagnostics ?? [])
      })
      .catch(() => {
        if (seq !== validationSeq.current) return
        // Validation is advisory; a transient adapter failure must not make a
        // successful save look like a failed write.
        setDiagnostics([])
      })
  }, [reloadSource, activeFile])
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

  if (!item) {
    return (
      <div className="case-code-panel" aria-label="用例代码">
        <div className="pane-head">
          <FileCodeIcon
            className="size-3 shrink-0 text-muted-foreground/70"
            aria-hidden="true"
          />
        </div>
        <div className="flex min-h-0 flex-1 items-center justify-center px-6 text-center text-xs leading-relaxed text-muted-foreground/60">
          从右侧用例列表选择一条用例，
          <br />
          这里会显示完整的源码。
        </div>
      </div>
    )
  }

  const visibleText = source?.body ?? ""
  const firstLine = source?.start ?? 1
  const summary = validationSummary(diagnostics)

  const copySnippet = () => {
    if (!source) {
      onNotify?.("源码尚未读取完成，无法复制当前用例", "warn")
      return
    }
    onCopy(source.body, `已复制用例源码（第 ${source.start}–${source.end} 行）`)
  }

  const copyWholeFile = () => {
    const text = fileSource.content?.text
    if (text === undefined) {
      onNotify?.("源码尚未读取完成，无法复制整个文件", "warn")
      return
    }
    onCopy(text, "已复制完整文件")
  }

  return (
    <div className="case-code-panel" aria-label={`用例代码：${item.displayTitle}`}>
      <div className="pane-head">
        <code className="pane-file" title={item.file}>
          {item.file}
        </code>

        <div className="ml-auto flex shrink-0 items-center gap-0.5">
          <div
            role="group"
            aria-label="源码范围"
            className="case-code-scope inline-flex h-[22px] items-center rounded border border-border bg-background p-px"
          >
            <button
              type="button"
              aria-pressed={scope === "file"}
              title="整个文件：可编辑，停顿后自动保存"
              onClick={() => setScope("file")}
              className={cn(
                "h-[18px] rounded-[4px] px-1.5 text-[10px] whitespace-nowrap transition-colors",
                scope === "file"
                  ? "bg-muted text-foreground"
                  : "text-muted-foreground hover:text-foreground"
              )}
            >
              整个文件
            </button>
            <button
              type="button"
              aria-pressed={scope === "case"}
              title="当前用例：只读片段"
              onClick={() => setScope("case")}
              className={cn(
                "h-[18px] rounded-[4px] px-1.5 text-[10px] whitespace-nowrap transition-colors",
                scope === "case"
                  ? "bg-muted text-foreground"
                  : "text-muted-foreground hover:text-foreground"
              )}
            >
              当前用例
            </button>
          </div>

          <span
            className="case-code-scope mx-0.5 h-3 w-px bg-border"
            aria-hidden="true"
          />

          <PaneTool
            label="定位到当前用例"
            onClick={() => setLocateTick((value) => value + 1)}
          >
            <CrosshairIcon className="size-3" aria-hidden="true" />
          </PaneTool>
          {scope === "case" ? (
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
          ) : null}
          <PaneTool
            label={scope === "case" ? "复制当前用例源码" : "复制整个文件"}
            onClick={scope === "case" ? copySnippet : copyWholeFile}
          >
            <CopyIcon className="size-3" aria-hidden="true" />
          </PaneTool>
          {canEdit(profile) ? null : (
            <button
              type="button"
              disabled={!fileSource.content?.absolutePath}
              title={
                fileSource.content?.absolutePath ??
                "该引擎不支持应用内编辑，且尚未读到文件绝对路径"
              }
              onClick={() => {
                const target = fileSource.content?.absolutePath
                if (!target) return
                void openExternally(target).catch(() => undefined)
              }}
              className="h-[22px] rounded border border-border bg-background px-1.5 text-[10px] whitespace-nowrap text-muted-foreground transition-colors hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
            >
              外部打开
            </button>
          )}
        </div>
      </div>

      {diagnostics.length > 0 ? (
        <div
          role="status"
          className="flex-none border-b border-warning-border bg-warning-soft px-3 py-1.5 text-[11px] leading-relaxed text-warning"
        >
          <div className="font-medium">
            已保存，但语法校验发现 {diagnostics.length} 个问题
          </div>
          <ul className="mt-0.5 m-0 list-disc space-y-0.5 pl-4">
            {summary.shown.map((diagnostic) => (
              <li key={diagnostic.key}>{diagnostic.text}</li>
            ))}
          </ul>
          {summary.hidden > 0 ? (
            <div className="mt-0.5 text-warning/80">
              还有 {summary.hidden} 个问题未展示
            </div>
          ) : null}
        </div>
      ) : null}

      <div className="relative flex min-h-0 flex-1 flex-col">
        <div
          className={scope === "file" ? "flex min-h-0 flex-1 flex-col" : "hidden"}
          aria-hidden={scope !== "file"}
        >
          <CodeEditor
            path={item.file}
            profile={profile}
            language="python"
            ariaLabel="用例代码"
            highlightRange={source ? { start: source.start, end: source.end } : null}
            locateLine={source?.start ?? null}
            locateKey={item.id}
            locateSignal={locateTick + locateSignal}
            visible={scope === "file"}
            onSaved={handleSaved}
            onFlushError={handleFlushError}
          />
        </div>

        <div
          className={scope === "file" ? "hidden" : "flex min-h-0 flex-1 flex-col"}
          aria-hidden={scope === "file"}
        >
          {source ? (
            <CodeViewer
              text={visibleText}
              language="python"
              ariaLabel="用例源码片段"
              startLine={firstLine}
              wrap={wrap}
              size="sm"
              className="min-h-0 flex-1"
              locateLine={1}
            />
          ) : fileSource.status === "error" ? (
            <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-auto px-4 py-3">
              <div className="rounded-md border border-warning-border bg-warning-soft px-2.5 py-2 text-xs leading-relaxed text-warning">
                读取 <code className="case-sheet-monospace">{item.file}</code> 失败：
                {fileSource.error ?? "未知错误"}
              </div>
              <button
                type="button"
                onClick={fileSource.reload}
                className="inline-flex h-7 w-fit items-center rounded border border-border bg-background px-2 text-xs text-foreground/80 hover:bg-muted"
              >
                重试
              </button>
            </div>
          ) : (
            <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-auto px-4 py-3">
              <div className="text-xs text-muted-foreground">正在读取完整源码…</div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
