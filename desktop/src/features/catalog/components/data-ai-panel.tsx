import * as React from "react"
import {
  ArrowRightIcon,
  ArrowUpIcon,
  CopyIcon,
  DatabaseIcon,
  FileCodeIcon,
  LockIcon,
  PlusIcon,
  SparklesIcon,
  XIcon,
} from "lucide-react"

import {
  AI_COPY_MESSAGE,
  AI_COPY_TEXT,
  DATA_AI_PROMPTS,
  createDataAiAnswer,
  createDataAiSeed,
  type DataAiSummary,
} from "../data/test-data-ai"
import { useFocusReturn } from "@/hooks/use-focus-return"
import { SOURCE_LABEL } from "../data/data-sources"
import type {
  AiParagraph,
  DataAiActionId,
  DataAiMessage,
  DataSourceFilter,
} from "../types"

function InlineRichText({ tokens }: { tokens: AiParagraph }) {
  return (
    <>
      {tokens.map((token, index) => {
        if (typeof token === "string") {
          return <React.Fragment key={index}>{token}</React.Fragment>
        }
        if ("strong" in token) {
          return (
            <strong key={index} className="cat-ai-strong">
              {token.strong}
            </strong>
          )
        }
        return (
          <code key={index} className="cat-ai-code">
            {token.code}
          </code>
        )
      })}
    </>
  )
}

function Paragraphs({ paragraphs }: { paragraphs: AiParagraph[] | undefined }) {
  if (!paragraphs?.length) return null
  return (
    <>
      {paragraphs.map((paragraph, index) => (
        <p key={index}>
          <InlineRichText tokens={paragraph} />
        </p>
      ))}
    </>
  )
}

export type DataAiPanelProps = {
  open: boolean
  env: DataSourceFilter
  contextLabel: string
  summary: DataAiSummary
  onClose: () => void
  onOpenBindings: () => void
  onToast: (message: string) => void
  onCopy: (text: string, message: string) => void
}

export function DataAiPanel({
  open,
  env,
  contextLabel,
  summary,
  onClose,
  onOpenBindings,
  onToast,
  onCopy,
}: DataAiPanelProps) {
  const [messages, setMessages] = React.useState<DataAiMessage[]>(() =>
    createDataAiSeed(summary)
  )
  const [draft, setDraft] = React.useState("")
  const [typing, setTyping] = React.useState(false)
  const nextId = React.useRef(100)
  const timer = React.useRef<number | null>(null)
  const inputRef = React.useRef<HTMLTextAreaElement>(null)
  const threadRef = React.useRef<HTMLDivElement>(null)

  useFocusReturn(open, "catalog-ai-panel")

  const seedParagraphs: AiParagraph[] = [
    [
      "已加载 ",
      { strong: String(summary.groups) },
      " 个数据组 / ",
      { strong: String(summary.rows) },
      " 条参数行：可以问未绑定数据、数据来源、字段契约、凭据脱敏或 pytest 引用方式。",
    ],
  ]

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
            ? createDataAiAnswer(value, summary, contextLabel, env)
            : message
        )
      )
      setTyping(false)
    }, 700)
  }

  const startNewChat = () => {
    clearTimer()
    setTyping(false)
    setMessages(createDataAiSeed(summary))
    setDraft("")
    inputRef.current?.focus()
  }

  const handleAction = (action: DataAiActionId) => {
    if (action === "open-bindings") {
      onOpenBindings()
      return
    }
    onCopy(AI_COPY_TEXT[action], AI_COPY_MESSAGE[action])
  }

  return (
    <aside
      id="catalog-ai-panel"
      className="cat-ai-panel cat-scope"
      aria-label="AI 助手"
      aria-hidden={!open}
      inert={!open}
      hidden={!open}
      onKeyDown={(event) => {
        // 输入法组合期间 Esc 用于取消候选，不应关闭面板。
        if (event.nativeEvent.isComposing) return
        if (event.key === "Escape") {
          event.preventDefault()
          onClose()
        }
      }}
    >
      <div className="cat-ai-head">
        <span className="cat-ai-mark">
          <SparklesIcon aria-hidden="true" />
        </span>
        <div className="cat-ai-title">
          <strong>AI 助手</strong>
          <span className="cat-ai-beta">beta</span>
        </div>
        <div className="cat-ai-head-actions">
          <button
            type="button"
            className="cat-icon-btn cat-icon-btn-tiny"
            title="新对话"
            aria-label="新对话"
            onClick={startNewChat}
          >
            <PlusIcon aria-hidden="true" />
          </button>
          <button
            type="button"
            className="cat-icon-btn cat-icon-btn-tiny"
            title="关闭"
            aria-label="关闭 AI 助手"
            onClick={onClose}
          >
            <XIcon aria-hidden="true" />
          </button>
        </div>
      </div>

      <div className="cat-ai-context">
        <span className="cat-ai-context-label">上下文</span>
        <span className="cat-ai-chip" title="当前上下文">
          <DatabaseIcon aria-hidden="true" />
          <span>{contextLabel}</span>
        </span>
        <span className="cat-ai-chip env">{SOURCE_LABEL[env]}</span>
      </div>

      <div ref={threadRef} className="cat-ai-thread" aria-live="polite">
        {messages.map((message) => {
          if (message.role === "me") {
            return (
              <div key={message.id} className="cat-ai-msg me">
                <span className="cat-ai-avatar">我</span>
                <div className="cat-ai-bubble">
                  <p>{message.text}</p>
                </div>
              </div>
            )
          }

          return (
            <div key={message.id} className="cat-ai-msg ai">
              <span className="cat-ai-avatar">
                <SparklesIcon aria-hidden="true" />
              </span>
              <div className="cat-ai-bubble">
                {message.typing ? (
                  <span className="cat-ai-typing">
                    <i />
                    <i />
                    <i />
                  </span>
                ) : (
                  <>
                    <Paragraphs
                      paragraphs={
                        message.id === 1 ? seedParagraphs : message.paragraphs
                      }
                    />
                    {message.refs?.length ? (
                      <div className="cat-ai-refs">
                        {message.refs.map((ref) => (
                          <button
                            key={ref.name}
                            type="button"
                            className="cat-ai-ref"
                            onClick={() => onToast(`查看 ${ref.name}`)}
                          >
                            <FileCodeIcon aria-hidden="true" />
                            <b>{ref.name}</b>
                            <span>{ref.meta}</span>
                          </button>
                        ))}
                      </div>
                    ) : null}
                    <Paragraphs paragraphs={message.tail} />
                    {message.actions?.length ? (
                      <div className="cat-ai-actions">
                        {message.actions.map((action) => (
                          <button
                            key={action.id}
                            type="button"
                            className="cat-ai-act"
                            onClick={() => handleAction(action.id)}
                          >
                            {action.id === "open-bindings" ? (
                              <ArrowRightIcon aria-hidden="true" />
                            ) : (
                              <CopyIcon aria-hidden="true" />
                            )}
                            {action.label}
                          </button>
                        ))}
                      </div>
                    ) : null}
                    {message.source ? (
                      <div className="cat-ai-source">
                        <DatabaseIcon aria-hidden="true" />
                        {message.source}
                      </div>
                    ) : null}
                  </>
                )}
              </div>
            </div>
          )
        })}
      </div>

      <div className="cat-ai-prompts">
        {DATA_AI_PROMPTS.map((prompt) => (
          <button
            key={prompt}
            type="button"
            className="cat-ai-prompt"
            onClick={() => send(prompt)}
          >
            {prompt}
          </button>
        ))}
      </div>

      <form
        className="cat-ai-composer"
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
          placeholder="问数据：来源、未绑定、凭据、引用…"
          aria-label="向 AI 助手提问"
        />
        <div className="cat-ai-composer-foot">
          <span className="cat-ai-hint">
            <LockIcon aria-hidden="true" />
            只读 · 不会直接改 Git
          </span>
          <button
            type="submit"
            className="cat-ai-send"
            aria-label="发送"
            disabled={!draft.trim() || typing}
          >
            <ArrowUpIcon aria-hidden="true" />
          </button>
        </div>
      </form>
    </aside>
  )
}
