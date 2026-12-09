/**
 * 左侧 YAML 源面板：把详情里的「源文件」页签提升为常驻列。
 *
 * 范围与用例页的代码面板对齐：默认展示完整文件并高亮当前 group，
 * 也可以只切到当前 group；凭据默认遮罩，复制/定位/换行都在标题栏。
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

import { useWorkspaceState } from "@/features/workspace/store"
import { useFileSource } from "@/features/workspace/use-file-source"

import {
  buildGroupYaml,
  findGroupRange,
  maskYamlSource,
  tokenizeYamlLine,
  type YamlSourceRange,
} from "../lib/yaml-source"
import type { DataGroup } from "../types"

export type DataYamlPanelProps = {
  group: DataGroup | null
  reveal: boolean
  onToggleReveal: () => void
  onCopy: (text: string, message: string) => void
  /** 再次点击当前列表行时递增，用于把源滚到当前 group。 */
  locateSignal?: number
}

type VisibleSource = {
  text: string
  firstLine: number
  range: YamlSourceRange | null
  lineCount: number
}

function sourceOf(
  group: DataGroup,
  scope: "file" | "group",
  reveal: boolean,
  fileSource?: string
): VisibleSource {
  const range = fileSource ? findGroupRange(fileSource, group.group) : null

  if (fileSource && range) {
    if (scope === "file") {
      const text = maskYamlSource(fileSource, reveal)
      return {
        text,
        firstLine: 1,
        range,
        lineCount: text.split("\n").length,
      }
    }

    const lines = maskYamlSource(fileSource, reveal).split("\n")
    const text = lines.slice(range.start - 1, range.end).join("\n")
    return {
      text,
      firstLine: range.start,
      range: null,
      lineCount: text.split("\n").length,
    }
  }

  // 草稿 / 源文件快照缺失时回到递归遮罩的 group 片段，保证不泄露凭据。
  const text = buildGroupYaml(group, { reveal })
  return {
    text,
    firstLine: 1,
    range: null,
    lineCount: text.split("\n").length,
  }
}

export function DataYamlPanel({
  group,
  reveal,
  onToggleReveal,
  onCopy,
  locateSignal = 0,
}: DataYamlPanelProps) {
  const [scope, setScope] = React.useState<"file" | "group">("file")
  const [wrap, setWrap] = React.useState(true)
  const scrollRef = React.useRef<HTMLDivElement>(null)

  const workspace = useWorkspaceState()
  const fileSource = useFileSource(
    "engine",
    group ? `test_data/test_cases/${group.file}` : null,
    group ? workspace.data?.files[group.file] ?? null : null
  )
  const fileText = fileSource.content?.text
  const canFile = Boolean(
    fileText && group && findGroupRange(fileText, group.group)
  )
  const effectiveScope = scope === "file" && canFile ? "file" : "group"

  const visible = React.useMemo(
    () =>
      group
        ? sourceOf(group, effectiveScope, reveal, fileText)
        : null,
    [effectiveScope, fileText, group, reveal]
  )

  const lines = React.useMemo(
    () => (visible ? visible.text.split("\n") : []),
    [visible]
  )
  const tokens = React.useMemo(
    () => lines.map((line) => tokenizeYamlLine(line)),
    [lines]
  )

  const scrollToGroup = React.useCallback(() => {
    const container = scrollRef.current
    if (!container) return
    const start = visible?.range?.start
    if (effectiveScope === "file" && start) {
      const target = container.querySelector<HTMLElement>(
        `[data-line="${start}"]`
      )
      if (target) {
        const offset =
          target.getBoundingClientRect().top -
          container.getBoundingClientRect().top +
          container.scrollTop
        container.scrollTop = Math.max(
          0,
          offset - Math.round(container.clientHeight * 0.22)
        )
        return
      }
    }
    container.scrollTop = 0
  }, [effectiveScope, visible?.range?.start])

  // 打开 / 切换 group / 点「定位」时，把当前 group 首行放到视口上方约 1/4 处。
  React.useLayoutEffect(() => {
    scrollToGroup()
  }, [group?.id, locateSignal, scrollToGroup])

  if (!group || !visible) {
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
          这里会显示完整的 YAML 源文件。
        </div>
      </div>
    )
  }

  const copyVisible = () => {
    const masked = reveal ? "含凭据原文" : "凭据已遮罩"
    onCopy(
      visible.text,
      effectiveScope === "file"
        ? `已复制 YAML 文件（${masked}）`
        : `已复制 YAML 片段（${masked}）`
    )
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
        <span className="cat-yaml-lines shrink-0 text-[10px] tabular-nums text-muted-foreground/45">
          共 {visible.lineCount} 行
        </span>

        <div className="ml-auto flex shrink-0 items-center gap-0.5">
          {canFile ? (
            <div
              role="group"
              aria-label="YAML 范围"
              className="cat-yaml-scope inline-flex h-[22px] items-center rounded border border-border bg-background p-px"
            >
              <button
                type="button"
                aria-pressed={effectiveScope === "file"}
                onClick={() => setScope("file")}
                className={cn(
                  "h-[18px] rounded-[4px] px-1.5 text-[10px] whitespace-nowrap transition-colors",
                  effectiveScope === "file"
                    ? "bg-muted text-foreground"
                    : "text-muted-foreground hover:text-foreground"
                )}
              >
                整个文件
              </button>
              <button
                type="button"
                aria-pressed={effectiveScope === "group"}
                onClick={() => setScope("group")}
                className={cn(
                  "h-[18px] rounded-[4px] px-1.5 text-[10px] whitespace-nowrap transition-colors",
                  effectiveScope === "group"
                    ? "bg-muted text-foreground"
                    : "text-muted-foreground hover:text-foreground"
                )}
              >
                当前组
              </button>
            </div>
          ) : null}

          <span
            className="cat-yaml-scope mx-0.5 h-3 w-px bg-border"
            aria-hidden="true"
          />

          <PaneTool label="定位到当前数据组" onClick={scrollToGroup}>
            <CrosshairIcon className="size-3" aria-hidden="true" />
          </PaneTool>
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
          <PaneTool
            label={
              effectiveScope === "file"
                ? "复制整个 YAML 文件"
                : "复制当前数据组 YAML"
            }
            onClick={copyVisible}
          >
            <CopyIcon className="size-3" aria-hidden="true" />
          </PaneTool>
        </div>
      </div>

      {group.draft ? (
        <div className="flex flex-none items-center gap-1.5 border-b border-border bg-violet-soft px-3 py-1 text-[10px] text-violet">
          <span className="font-medium">本地草稿</span>
          <span className="text-violet/70">· 源文件快照尚未包含该 group</span>
        </div>
      ) : null}

      <div
        ref={scrollRef}
        tabIndex={0}
        aria-label="YAML 源（可用方向键滚动）"
        className="cat-yaml-scroll min-h-0 flex-1 overflow-auto bg-background"
      >
        <pre
          className={cn(
            "cat-mono m-0 py-2 text-[11px] leading-[1.7]",
            !wrap && "w-max min-w-full"
          )}
        >
          {lines.map((_, index) => {
            const no = visible.firstLine + index
            const inRange =
              visible.range !== null &&
              no >= visible.range.start &&
              no <= visible.range.end
            return (
              <div
                key={no}
                data-line={no}
                className={cn(
                  "flex gap-2 pr-3",
                  inRange && "cat-yaml-hit"
                )}
              >
                <span
                  className={cn(
                    "w-10 shrink-0 pr-1 text-right tabular-nums select-none",
                    inRange
                      ? "text-muted-foreground/70"
                      : "text-muted-foreground/35"
                  )}
                >
                  {no}
                </span>
                <code
                  className={cn(
                    "min-w-0 flex-1 text-foreground/85",
                    wrap
                      ? "whitespace-pre-wrap break-words"
                      : "whitespace-pre"
                  )}
                >
                  {(tokens[index] ?? []).map((token, tokenIndex) => (
                    <span
                      key={tokenIndex}
                      className={
                        token.kind === "plain"
                          ? undefined
                          : `cat-tok-${token.kind}`
                      }
                    >
                      {token.text}
                    </span>
                  ))}
                  {"\u200b"}
                </code>
              </div>
            )
          })}
        </pre>
      </div>
    </div>
  )
}
