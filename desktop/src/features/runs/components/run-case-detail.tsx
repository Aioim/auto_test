/**
 * 用例展开行：运行账本里一条用例的完整结果。
 *
 * 数据全部来自 `workspace.runs` / `run.history`（`results/index.py` 组装的账本
 * 文档），因此错误信息 / stdout / 步骤 / 附件都能在页面里看。图片附件按需经
 * sidecar `run.attachment` 读原文件。
 */

import * as React from "react"
import {
  CopyIcon,
  ExternalLinkIcon,
  FileTextIcon,
  ImageIcon,
  LoaderCircleIcon,
} from "lucide-react"

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { cn } from "cn"
import {
  attachmentDataUrl,
  decodeAttachmentText,
  loadRunAttachment,
  type AttachmentData,
} from "../lib/attachment"
import { formatBytes, formatDuration, skipReason, countSteps } from "../lib/run-format"
import type {
  RunAttachment,
  RunCase,
  RunFixture,
  RunParam,
  RunStep,
} from "../types"
import { CaseStatusChip, CaseStatusIcon } from "./run-status"

function ParamChips({ params }: { params: RunParam[] }) {
  if (!params.length) return null
  return (
    <div className="flex flex-wrap gap-1">
      {params.map((param, index) => (
        <span
          key={`${param.name}-${index}`}
          className="run-param"
          title={`${param.name} = ${param.value}`}
        >
          <b>{param.name}</b>
          <span>=</span>
          <span className="run-mono max-w-[240px] truncate">{param.value}</span>
        </span>
      ))}
    </div>
  )
}

function AttachmentPreview({
  attachment,
  dir,
  runId,
  onClose,
}: {
  attachment: RunAttachment | null
  dir: string
  runId: string | null
  onClose: () => void
}) {
  const [loaded, setLoaded] = React.useState<{
    source: string
    data: AttachmentData | null
  } | null>(null)

  // 图片要读字节做 data URL；文本/JSON 只在快照没内联时才按需读。
  const needsBytes = Boolean(
    attachment &&
      attachment.source &&
      (attachment.kind === "image" ||
        (attachment.text == null && attachment.kind !== "binary"))
  )

  React.useEffect(() => {
    if (!attachment || !attachment.source || !needsBytes) return
    let alive = true
    void loadRunAttachment(runId, attachment.source).then((data) => {
      if (!alive) return
      setLoaded({ source: attachment.source, data })
    })
    return () => {
      alive = false
    }
  }, [attachment, dir, runId, needsBytes])

  // 用「已加载的是哪一张」判断状态，而不是在 effect 里同步 setState：
  // 换附件时旧结果自动失效，不需要额外的 loading/failed 布尔值。
  const isImage = attachment?.kind === "image"
  const current =
    loaded && attachment && loaded.source === attachment.source ? loaded : null
  const loading = needsBytes && current === null
  const data = current?.data ?? null
  const image = isImage && data ? attachmentDataUrl(data) : null
  const failed = isImage && !loading && image === null
  const loadedText =
    !isImage && data && attachment?.text == null
      ? decodeAttachmentText(data)
      : null
  const text = attachment?.text ?? loadedText

  const open = attachment !== null
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose()
      }}
    >
      <DialogContent className="max-h-[88vh] max-w-[min(92vw,880px)] overflow-hidden">
        <DialogHeader>
          <DialogTitle className="truncate">
            {attachment?.name ?? "附件"}
          </DialogTitle>
          <DialogDescription className="truncate">
            {attachment
              ? `${attachment.type} · ${formatBytes(attachment.size)}${
                  attachment.source ? ` · ${attachment.source}` : ""
                }`
              : ""}
          </DialogDescription>
        </DialogHeader>

        {attachment?.kind === "image" ? (
          loading ? (
            <div className="flex h-40 items-center justify-center gap-2 text-xs text-muted-foreground">
              <LoaderCircleIcon className="size-4 animate-spin" aria-hidden="true" />
              正在读取图片…
            </div>
          ) : failed || !image ? (
            <div className="flex h-40 flex-col items-center justify-center gap-1 text-xs text-muted-foreground">
              <ImageIcon className="size-6 text-muted-foreground/40" />
              <span>无法预览这张图片</span>
              <span className="run-mono text-[10px] text-muted-foreground/60">
                {attachment.source || "缺少 source"}
              </span>
            </div>
          ) : (
            <div className="flex max-h-[68vh] items-center justify-center overflow-auto rounded-md border border-border bg-muted/20 p-2">
              <img
                src={image}
                alt={attachment.name}
                className="max-h-[64vh] max-w-full object-contain"
              />
            </div>
          )
        ) : text !== null && text !== undefined ? (
          <pre className="run-pre max-h-[64vh] overflow-auto">
            {text || "（空文件）"}
          </pre>
        ) : loading ? (
          <div className="flex h-40 items-center justify-center gap-2 text-xs text-muted-foreground">
            <LoaderCircleIcon className="size-4 animate-spin" aria-hidden="true" />
            正在读取附件…
          </div>
        ) : (
          <div className="flex h-40 flex-col items-center justify-center gap-1 text-xs text-muted-foreground">
            <FileTextIcon className="size-6 text-muted-foreground/40" />
            <span>
              {attachment?.omitted
                ? "文本预算已用尽，本条附件未内联"
                : "该类型附件不内联，只能读取原文件"}
            </span>
            <span className="run-mono text-[10px] text-muted-foreground/60">
              {attachment?.source || "—"}
            </span>
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}

function AttachmentChips({
  attachments,
  dir,
  runId,
}: {
  attachments: RunAttachment[]
  dir: string
  runId: string | null
}) {
  const [active, setActive] = React.useState<RunAttachment | null>(null)
  if (!attachments.length) return null
  return (
    <>
      <div className="flex flex-wrap gap-1">
        {attachments.map((attachment, index) => {
          const previewable =
            attachment.kind !== "binary" && attachment.source !== ""
          const Icon = attachment.kind === "image" ? ImageIcon : FileTextIcon
          return (
            <button
              key={`${attachment.name}-${index}`}
              type="button"
              disabled={!previewable}
              onClick={() => setActive(attachment)}
              className={cn(
                "run-tag",
                previewable &&
                  "cursor-pointer transition-colors hover:border-muted-foreground/50 hover:text-foreground disabled:cursor-default"
              )}
              title={
                previewable
                  ? "查看附件内容"
                  : `${attachment.type} · 无法预览，原文件在 ${attachment.source || "结果目录"}`
              }
            >
              <Icon className="size-3" aria-hidden="true" />
              {attachment.name}
              <span className="text-muted-foreground/50">
                {" "}
                · {formatBytes(attachment.size)}
                {attachment.omitted ? " · 未内联" : ""}
                {attachment.truncated ? " · 已截断" : ""}
              </span>
            </button>
          )
        })}
      </div>
      <AttachmentPreview
        attachment={active}
        dir={dir}
        runId={runId}
        onClose={() => setActive(null)}
      />
    </>
  )
}

function StepList({
  steps,
  dir,
  runId,
  level = 0,
}: {
  steps: RunStep[]
  dir: string
  runId: string | null
  level?: number
}) {
  return (
    <ul
      className={cn(
        "flex min-w-0 flex-col gap-1",
        level > 0 && "mt-1 border-l border-border/70 pl-3"
      )}
    >
      {steps.map((step, index) => (
        <li key={`${step.name}-${index}`} className="min-w-0">
          <div className="flex min-w-0 items-center gap-1.5">
            <CaseStatusIcon status={step.status} />
            <span className="min-w-0 text-[11px] break-words text-foreground/85">
              {step.name || "未命名步骤"}
            </span>
            <span className="ml-auto shrink-0 text-[10px] tabular-nums text-muted-foreground/60">
              {formatDuration(step.durationMs)}
            </span>
          </div>
          {step.parameters.length ? (
            <div className="mt-1 pl-5">
              <ParamChips params={step.parameters} />
            </div>
          ) : null}
          {step.message ? (
            <pre className="run-pre mt-1 ml-5 max-h-[140px] overflow-auto">
              {step.message}
            </pre>
          ) : null}
          {step.attachments.length ? (
            <div className="mt-1 pl-5">
              <AttachmentChips
                attachments={step.attachments}
                dir={dir}
                runId={runId}
              />
            </div>
          ) : null}
          {step.steps.length ? (
            <div className="ml-5">
              <StepList
                steps={step.steps}
                dir={dir}
                runId={runId}
                level={level + 1}
              />
            </div>
          ) : null}
        </li>
      ))}
    </ul>
  )
}

function FixtureGroup({
  kind,
  fixtures,
  dir,
  runId,
}: {
  kind: "before" | "after"
  fixtures: RunFixture[]
  dir: string
  runId: string | null
}) {
  const items = fixtures.filter((fixture) => fixture.kind === kind)
  if (!items.length) return null
  return (
    <div className="mt-1.5">
      <div className="text-[10px] text-muted-foreground/60">
        {kind === "before" ? "前置" : "后置"}（{items.length}）
      </div>
      <ul className="mt-1 flex flex-col gap-1">
        {items.map((fixture, index) => (
          <li key={`${fixture.name}-${index}`} className="min-w-0">
            <div className="flex min-w-0 items-center gap-1.5">
              <CaseStatusIcon status={fixture.status} />
              <span className="run-mono min-w-0 text-[11px] break-words text-foreground/80">
                {fixture.name || "未命名 fixture"}
              </span>
              <span className="ml-auto shrink-0 text-[10px] tabular-nums text-muted-foreground/60">
                {formatDuration(fixture.durationMs)}
              </span>
            </div>
            {fixture.message ? (
              <pre className="run-pre mt-1 ml-5 max-h-[120px] overflow-auto">
                {fixture.message}
              </pre>
            ) : null}
            {fixture.attachments.length ? (
              <div className="mt-1 pl-5">
                <AttachmentChips
                  attachments={fixture.attachments}
                  dir={dir}
                  runId={runId}
                />
              </div>
            ) : null}
            {fixture.steps.length ? (
              <div className="ml-5">
                <StepList steps={fixture.steps} dir={dir} runId={runId} />
              </div>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  )
}

export function CaseDetail({
  item,
  dir,
  runId,
  onCopy,
}: {
  item: RunCase
  dir: string
  /** v2 运行：附件与日志都在账本里，按 runId 读。 */
  runId: string | null
  onCopy: (text: string, message: string) => void
}) {
  const stepCount = countSteps(item.steps)
  const fixtureCount = item.fixtures.length
  return (
    <div className="run-case-detail">
      <div className="flex flex-wrap items-center gap-2">
        <code className="run-mono min-w-0 break-all text-[11px] text-foreground/80">
          {item.id}
        </code>
        <button
          type="button"
          onClick={() => onCopy(item.id, "已复制 nodeid")}
          className="text-button inline-flex shrink-0 items-center gap-0.5 text-[11px] text-muted-foreground/70 hover:text-foreground"
        >
          <CopyIcon className="size-3" aria-hidden="true" />
          复制
        </button>
        <span className="ml-auto flex shrink-0 items-center gap-1.5">
          <CaseStatusChip status={item.status} />
          <span className="text-[11px] tabular-nums text-muted-foreground/60">
            {formatDuration(item.durationMs)}
          </span>
        </span>
      </div>

      {item.description ? (
        <div className="mt-2">
          <div className="mb-1 text-[11px] font-medium text-muted-foreground/70">
            描述
          </div>
          <p className="m-0 text-[11px] leading-5 break-words whitespace-pre-wrap text-foreground/80">
            {item.description}
          </p>
        </div>
      ) : null}

      {item.severity ||
      item.parentSuite ||
      item.subSuite ||
      item.owner ||
      item.layer ||
      item.epic ||
      item.feature ||
      item.story ||
      item.tags.length ? (
        <div className="mt-2 flex flex-wrap items-center gap-1">
          {item.severity ? (
            <span className="run-tag" title="Allure severity 标签">
              严重级别 {item.severity}
            </span>
          ) : null}
          {item.parentSuite || item.subSuite ? (
            <span className="run-tag run-tag--mono" title="Allure 套件层级">
              {[item.parentSuite, item.suite, item.subSuite]
                .filter(Boolean)
                .join(" / ")}
            </span>
          ) : null}
          {item.owner ? <span className="run-tag">负责人 {item.owner}</span> : null}
          {item.layer ? <span className="run-tag">{item.layer}</span> : null}
          {item.epic ? <span className="run-tag">{item.epic}</span> : null}
          {item.feature ? <span className="run-tag">{item.feature}</span> : null}
          {item.story ? <span className="run-tag">{item.story}</span> : null}
          {item.tags.map((tag) => (
            <span key={tag} className="run-tag run-tag--mono">
              {tag}
            </span>
          ))}
        </div>
      ) : null}

      {item.links.length ? (
        <div className="mt-2 flex flex-wrap items-center gap-1">
          {item.links.map((link, index) => (
            <a
              key={`${link.url}-${index}`}
              href={link.url}
              target="_blank"
              rel="noreferrer"
              className="run-tag hover:border-muted-foreground/50 hover:text-foreground"
              title={link.url}
            >
              <ExternalLinkIcon className="size-3" aria-hidden="true" />
              {link.name || link.url}
            </a>
          ))}
        </div>
      ) : null}

      {item.params.length ? (
        <div className="mt-2">
          <ParamChips params={item.params} />
        </div>
      ) : null}

      {stepCount || fixtureCount ? (
        <div className="mt-2">
          <div className="mb-1 flex items-center gap-2 text-[11px] font-medium text-muted-foreground/70">
            {stepCount && fixtureCount
              ? "步骤与前后置"
              : stepCount
                ? "步骤"
                : "前置 / 后置"}
            <span className="font-normal text-muted-foreground/50">
              {[
                stepCount ? `${stepCount} 步` : null,
                fixtureCount ? `${fixtureCount} 个前后置` : null,
              ]
                .filter(Boolean)
                .join(" · ")}
            </span>
          </div>
          {stepCount ? (
            <StepList steps={item.steps} dir={dir} runId={runId} />
          ) : null}
          {fixtureCount ? (
            <>
              <FixtureGroup
                kind="before"
                fixtures={item.fixtures}
                dir={dir}
                runId={runId}
              />
              <FixtureGroup
                kind="after"
                fixtures={item.fixtures}
                dir={dir}
                runId={runId}
              />
            </>
          ) : null}
        </div>
      ) : null}

      {item.message ? (
        <div className="mt-2">
          <div className="mb-1 flex items-center gap-2 text-[11px] font-medium text-muted-foreground/70">
            {item.status === "skipped" ? "跳过原因" : "错误信息"}
            {item.messageTruncated ? (
              <span className="font-normal text-warning">已截断</span>
            ) : null}
          </div>
          <pre className="run-pre m-0 max-h-[160px] overflow-auto">
            {item.status === "skipped" ? skipReason(item.message) : item.message}
          </pre>
        </div>
      ) : null}

      {item.trace ? (
        <div className="mt-2">
          <div className="mb-1 flex items-center gap-2 text-[11px] font-medium text-muted-foreground/70">
            trace
            {item.traceTruncated ? (
              <span className="font-normal text-warning">已截断</span>
            ) : null}
          </div>
          <pre className="run-pre m-0 max-h-[260px] overflow-auto">
            {item.trace}
          </pre>
        </div>
      ) : null}

      {item.stdout ? (
        <div className="mt-2">
          <div className="mb-1 flex items-center gap-2 text-[11px] font-medium text-muted-foreground/70">
            stdout
            {item.stdoutTruncated ? (
              <span className="font-normal text-warning">
                只保留末尾 {item.stdout.length} 字符
              </span>
            ) : null}
          </div>
          <pre className="run-pre m-0 max-h-[220px] overflow-auto">
            {item.stdout}
          </pre>
        </div>
      ) : null}

      {item.attachments.length ? (
        <div className="mt-2">
          <div className="mb-1 text-[11px] font-medium text-muted-foreground/70">
            附件（{item.attachments.length}）
          </div>
          <AttachmentChips
            attachments={item.attachments}
            dir={dir}
            runId={runId}
          />
        </div>
      ) : null}

      <div className="mt-2 text-[10px] text-muted-foreground/45">
        运行账本记录 · {item.file || "—"}
      </div>
    </div>
  )
}
