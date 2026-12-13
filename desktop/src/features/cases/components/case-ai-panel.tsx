import * as React from "react"
import { cn } from "cn"
import {
  ArrowRightIcon,
  ArrowUpIcon,
  CopyIcon,
  FileCodeIcon,
  LockIcon,
  PlusIcon,
  SparklesIcon,
  XIcon,
} from "lucide-react"

import {
  AI_PROMPTS,
  createAnswer,
  createSeedMessages,
  type CaseAiFacts,
} from "../data/case-ai"
import { useFocusReturn } from "@/hooks/use-focus-return"
import type { AiMessage, AiParagraph, AiAction } from "../types"

function InlineRichText({ tokens }: { tokens: AiParagraph }) {
  return (
    <>
      {tokens.map((token, index) => {
        if (typeof token === "string") return <React.Fragment key={index}>{token}</React.Fragment>
        if ("strong" in token) {
          return (
            <strong key={index} className="font-semibold text-foreground">
              {token.strong}
            </strong>
          )
        }
        return (
          <code
            key={index}
            className="rounded bg-muted px-1 py-px font-mono text-xs text-foreground/80"
          >
            {token.code}
          </code>
        )
      })}
    </>
  )
}

export type CaseAiPanelProps = {
  open: boolean
  onClose: () => void
  contextLabel: string
  /** 索引统计：AI 的回答只描述索引里的事实。 */
  facts: CaseAiFacts
  /** 当前打开的用例；没有活动用例时 "打开源码" 不可用。 */
  activeCaseId?: string | null
  onOpenCase: (caseId: string) => void
  onOpenSource: (caseId: string) => void
  onCopy: (text: string, message: string) => void
}

export function CaseAiPanel({
  open,
  onClose,
  contextLabel,
  facts,
  activeCaseId,
  onOpenCase,
  onOpenSource,
  onCopy,
}: CaseAiPanelProps) {
  const [messages, setMessages] = React.useState<AiMessage[]>(() =>
    createSeedMessages(facts)
  )
  const [draft, setDraft] = React.useState("")
  const [typing, setTyping] = React.useState(false)
  const nextId = React.useRef(100)
  const timer = React.useRef<number | null>(null)
  const inputRef = React.useRef<HTMLTextAreaElement>(null)
  const threadRef = React.useRef<HTMLDivElement>(null)

  useFocusReturn(open, "case-ai-panel")

  const clearTimer = React.useCallback(() => {
    if (timer.current !== null) {
      window.clearTimeout(timer.current)
      timer.current = null
    }
  }, [])

  React.useEffect(() => () => clearTimer(), [clearTimer])

  React.useEffect(() => {
    if (!open) return
    const id = window.setTimeout(() => inputRef.current?.focus(), 30)
    return () => window.clearTimeout(id)
  }, [open])

  React.useEffect(() => {
    if (!open) return
    const node = threadRef.current
    if (node) node.scrollTop = node.scrollHeight
  }, [messages, typing, open])

  const send = (text: string) => {
    const value = text.trim()
    if (!value || typing) return
    clearTimer()

    const meId = nextId.current++
    const typingId = nextId.current++
    setMessages((prev) => [
      ...prev,
      { id: meId, role: "me", text: value },
      { id: typingId, role: "ai", typing: true },
    ])
    setDraft("")
    setTyping(true)
    timer.current = window.setTimeout(() => {
      setMessages((prev) =>
        prev.map((message) =>
          message.id === typingId
            ? createAnswer({ prompt: value, contextLabel, id: typingId, facts })
            : message
        )
      )
      setTyping(false)
    }, 700)
  }

  const startNewChat = () => {
    clearTimer()
    setTyping(false)
    setMessages(createSeedMessages(facts))
    setDraft("")
    inputRef.current?.focus()
  }

  const handleAction = (action: AiAction) => {
    if (action.id === "open-source") {
      if (activeCaseId) onOpenSource(activeCaseId)
      return
    }
    if (action.payload) onCopy(action.payload, "已复制运行命令")
  }

  return (
    <aside
      id="case-ai-panel"
      aria-label="AI 助手"
      aria-hidden={!open}
      inert={!open}
      onKeyDown={(event) => {
        // 输入法组合期间 Esc 用于取消候选，不应关闭面板。
        if (event.nativeEvent.isComposing) return
        if (event.key === "Escape") {
          event.preventDefault()
          onClose()
        }
      }}
      className={cn(
        "case-ai-panel flex min-h-0 shrink-0 flex-col overflow-hidden",
        open ? "flex" : "hidden"
      )}
    >
      <div className="flex h-[46px] flex-none items-center gap-2 border-b border-border px-3">
        <span className="grid size-6 shrink-0 place-items-center rounded-md bg-gradient-to-br from-zinc-700 to-zinc-950 text-white shadow-xs">
          <SparklesIcon className="size-3.5" aria-hidden="true" />
        </span>
        <span className="flex items-center gap-1.5">
          <strong className="text-xs font-semibold tracking-tight">
            AI 助手
          </strong>
          <span className="inline-flex h-[18px] items-center rounded bg-violet-soft px-1 text-xs font-semibold tracking-wide text-violet uppercase">
            beta
          </span>
        </span>
        <div className="ml-auto flex items-center gap-0.5">
          <button
            type="button"
            aria-label="新对话"
            title="新对话"
            onClick={startNewChat}
            className="grid size-6 place-items-center rounded text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <PlusIcon className="size-3.5" aria-hidden="true" />
          </button>
          <button
            type="button"
            aria-label="关闭 AI 助手"
            title="关闭"
            onClick={onClose}
            className="grid size-6 place-items-center rounded text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <XIcon className="size-3.5" aria-hidden="true" />
          </button>
        </div>
      </div>

      <div className="flex flex-none items-center gap-1.5 border-b border-border bg-muted/10 px-3 py-2">
        <span className="shrink-0 text-xs tracking-wide text-muted-foreground/60">
          上下文
        </span>
        <span
          title="当前上下文"
          className="inline-flex h-5 max-w-[190px] min-w-0 items-center gap-1 overflow-hidden rounded-full border border-border bg-background px-1.5 text-xs whitespace-nowrap text-foreground/80"
        >
          <FileCodeIcon className="size-2.5 shrink-0 text-muted-foreground/60" aria-hidden="true" />
          <span className="truncate">{contextLabel}</span>
        </span>
        <span className="inline-flex h-5 items-center rounded-full bg-muted px-1.5 font-mono text-xs text-muted-foreground">
          v2 · {facts.total}
        </span>
      </div>

      <div
        ref={threadRef}
        aria-live="polite"
        className="flex min-h-0 flex-1 flex-col gap-3.5 overflow-y-auto px-3 pt-3.5 pb-1.5"
      >
        {messages.map((message) =>
          message.role === "me" ? (
            <div key={message.id} className="flex min-w-0 flex-row-reverse gap-2">
              <span className="grid size-[22px] shrink-0 place-items-center rounded-full bg-muted text-xs font-semibold text-muted-foreground">
                我
              </span>
              <p className="max-w-[232px] rounded-[10px] rounded-br-[2px] bg-muted px-2.5 py-1.5 text-xs leading-relaxed text-foreground">
                {message.text}
              </p>
            </div>
          ) : (
            <div key={message.id} className="flex min-w-0 gap-2">
              <span className="grid size-[22px] shrink-0 place-items-center rounded-full bg-gradient-to-br from-zinc-700 to-zinc-950 text-white">
                <SparklesIcon className="size-3" aria-hidden="true" />
              </span>
              <div className="min-w-0 flex-1 pt-0.5 text-xs leading-relaxed text-foreground/80">
                {message.typing ? (
                  <span className="inline-flex h-[18px] items-center gap-0.5">
                    <i className="case-ai-dot" />
                    <i className="case-ai-dot" />
                    <i className="case-ai-dot" />
                  </span>
                ) : (
                  <>
                    {message.paragraphs?.map((paragraph, index) => (
                      <p key={index} className="mb-1.5 last:mb-0">
                        <InlineRichText tokens={paragraph} />
                      </p>
                    ))}
                    {message.refs?.length ? (
                      <div className="my-1.5 flex flex-col gap-1">
                        {message.refs.map((ref) => (
                          <button
                            key={ref.caseId}
                            type="button"
                            onClick={() => onOpenCase(ref.caseId)}
                            className="flex w-full items-center gap-1.5 rounded-md border border-border bg-background px-1.5 py-1 text-left text-xs text-foreground/80 transition-colors hover:border-muted-foreground/40 hover:bg-muted/50"
                          >
                            <FileCodeIcon className="size-2.5 shrink-0 text-muted-foreground/60" aria-hidden="true" />
                            <b className="min-w-0 truncate font-medium text-foreground">
                              {ref.name}
                            </b>
                            <span className="ml-auto shrink-0 text-xs whitespace-nowrap text-muted-foreground/60">
                              {ref.meta}
                            </span>
                          </button>
                        ))}
                      </div>
                    ) : null}
                    {message.actions?.length ? (
                      <div className="mt-2 flex flex-wrap gap-1">
                        {message.actions.map((action) => {
                          const ActionIcon =
                            action.id === "open-source"
                              ? ArrowRightIcon
                              : CopyIcon
                          return (
                            <button
                              key={action.id}
                              type="button"
                              onClick={() => handleAction(action)}
                              disabled={
                                action.id === "open-source" && !activeCaseId
                              }
                              title={
                                action.id === "open-source" && !activeCaseId
                                  ? "先打开一条用例"
                                  : undefined
                              }
                              className="inline-flex h-6 items-center gap-1 rounded-md border border-border bg-background px-2 text-xs text-foreground/80 transition-colors hover:border-muted-foreground/40 hover:bg-muted/60 disabled:cursor-not-allowed disabled:opacity-50"
                            >
                              <ActionIcon
                                className="size-2.5"
                                aria-hidden="true"
                              />
                              {action.label}
                            </button>
                          )
                        })}
                      </div>
                    ) : null}
                    {message.source ? (
                      <div className="mt-1.5 flex items-center gap-1 text-xs text-muted-foreground/60">
                        <FileCodeIcon className="size-2.5" aria-hidden="true" />
                        {message.source}
                      </div>
                    ) : null}
                  </>
                )}
              </div>
            </div>
          )
        )}
      </div>

      <div className="flex flex-none flex-wrap gap-1 px-3 pb-2">
        {AI_PROMPTS.map((prompt) => (
          <button
            key={prompt}
            type="button"
            onClick={() => send(prompt)}
            className="h-6 rounded-md border border-dashed border-border bg-background px-2 text-xs text-muted-foreground transition-colors hover:border-muted-foreground/50 hover:bg-muted/40 hover:text-foreground"
          >
            {prompt}
          </button>
        ))}
      </div>

      <form
        className="mx-3 mb-3 flex flex-none flex-col gap-1.5 rounded-xl border border-border bg-background p-2 shadow-xs focus-within:border-muted-foreground/50 focus-within:ring-3 focus-within:ring-ring/10"
        onSubmit={(event) => {
          event.preventDefault()
          send(draft)
        }}
      >
        <textarea
          ref={inputRef}
          rows={2}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            // 中文输入法回车用于选词，不能当成发送。
            if (event.nativeEvent.isComposing || event.keyCode === 229) return
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault()
              send(draft)
            }
          }}
          placeholder="问用例：为什么失败、缺什么断言、先跑哪条…"
          aria-label="向 AI 助手提问"
          className="h-[38px] resize-none border-0 bg-transparent text-xs leading-relaxed text-foreground outline-none placeholder:text-muted-foreground/60"
        />
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1 text-xs text-muted-foreground/60">
            <LockIcon className="size-2.5" aria-hidden="true" />
            只读 · 不直接改用例文件
          </span>
          <button
            type="submit"
            aria-label="发送"
            disabled={!draft.trim() || typing}
            className="grid size-[26px] shrink-0 place-items-center rounded-md bg-foreground text-background transition-opacity disabled:bg-border disabled:text-background disabled:opacity-100"
          >
            <ArrowUpIcon className="size-3.5" aria-hidden="true" />
          </button>
        </div>
      </form>
    </aside>
  )
}
