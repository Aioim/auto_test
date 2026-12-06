/**
 * 用例详情：概览 / 源码 / 数据 / 执行 / 代码历史。
 *
 * 概览以“用例说明 → 执行状态 → 定位 → 数据”为主，Git 状态折叠在最后；
 * 没有 sidecar 就不做实时执行，只展示索引快照。
 */

import * as React from "react"
import { cn } from "cn"
import {
  ChevronLeftIcon,
  ChevronRightIcon,
  CircleCheckIcon,
  CircleSlashIcon,
  ClipboardCopyIcon,
  ClockIcon,
  CopyIcon,
  DatabaseIcon,
  FileCodeIcon,
  SquareTerminalIcon,
  TagIcon,
  XIcon,
} from "lucide-react"

import { Button } from "@/components/ui/button"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetTitle,
} from "@/components/ui/sheet"

import { SKIP_KIND_LABEL, SUITE_LABEL } from "../data/case-labels"
import { GitStateBadge } from "../../git/components/git-badge"
import { GitFileSection, GitHistoryList } from "../../git/components/git-panels"
import {
  gitStateOf,
  repoPathOfCase,
  repoPathOfDataFile,
} from "../../git/lib/git-assets"
import {
  formatDuration,
  formatGeneratedAt,
  paramLabel,
} from "../lib/case-health"
import type { CaseItem, DetailTab } from "../types"
import { AssetBadge, MarkerChip, OutcomeBadge } from "./case-badges"
import { CaseSourceView } from "./case-source-view"

const DETAIL_TABS: { key: DetailTab; label: string }[] = [
  { key: "overview", label: "概览" },
  { key: "source", label: "源码" },
  { key: "data", label: "数据" },
  { key: "run", label: "执行" },
  { key: "history", label: "代码历史" },
]

const DETAIL_PANEL_ID = "case-detail-panel"
const detailTabId = (key: DetailTab) => `case-detail-tab-${key}`

export type CaseDetailSheetProps = {
  open: boolean
  onOpenChange: (open: boolean) => void
  item: CaseItem | null
  detailTab: DetailTab
  onDetailTabChange: (tab: DetailTab) => void
  index: number
  total: number
  canPrev: boolean
  canNext: boolean
  onPrev: () => void
  onNext: () => void
  onRestoreFocus: () => void
  onCopy: (text: string, message: string) => void
  /** 跳转到测试数据页并定位到该用例绑定的 group。 */
  onOpenData: (file: string, group: string) => void
  /** 索引快照时间；用于“执行”状态，避免把快照结果说成实时执行。 */
  snapshotAt: string
}

function SectionHead({
  title,
  note,
}: {
  title: string
  note?: React.ReactNode
}) {
  return (
    <div className="mb-1.5 flex items-center justify-between gap-2 text-xs font-semibold tracking-wide text-muted-foreground/70">
      <span>{title}</span>
      {note}
    </div>
  )
}

function Field({
  label,
  children,
}: {
  label: string
  children: React.ReactNode
}) {
  return (
    <div className="flex items-baseline gap-2 py-0.5 text-xs">
      <span className="w-[64px] shrink-0 text-muted-foreground/60">{label}</span>
      <span className="min-w-0 flex-1 break-words text-foreground/85">{children}</span>
    </div>
  )
}

function Chip({ children }: { children: React.ReactNode }) {
  return (
    <span className="inline-flex h-[18px] items-center rounded border border-border bg-muted/40 px-1.5 text-[10px] font-medium whitespace-nowrap text-muted-foreground">
      {children}
    </span>
  )
}

function RunSummary({
  item,
  snapshotAt,
}: {
  item: CaseItem
  snapshotAt: string
}) {
  const run = item.lastRun
  if (!run) {
    return (
      <div className="flex items-center gap-1.5 rounded-md border border-dashed border-border px-2.5 py-2 text-xs text-muted-foreground/70">
        <ClockIcon className="size-3" aria-hidden="true" />
        未纳入索引快照；e2e 默认不执行
      </div>
    )
  }

  return (
    <div className="rounded-md border border-border bg-background px-2.5 py-2 shadow-xs">
      <div className="flex flex-wrap items-center gap-2">
        <OutcomeBadge run={run} />
        <span className="text-xs text-muted-foreground/70 tabular-nums">
          {formatDuration(run.durationMs)}
        </span>
        <span className="ml-auto text-[11px] text-muted-foreground/60">
          快照 {formatGeneratedAt(snapshotAt)}
        </span>
      </div>
      {run.message ? (
        <pre className="m-0 mt-2 max-h-32 overflow-auto rounded border border-border bg-muted/30 px-2 py-1.5 text-[11px] leading-relaxed whitespace-pre-wrap text-muted-foreground">
          {run.message}
        </pre>
      ) : null}
    </div>
  )
}

function Overview({
  item,
  snapshotAt,
  onOpenData,
  onCopy,
}: {
  item: CaseItem
  snapshotAt: string
  onOpenData: CaseDetailSheetProps["onOpenData"]
  onCopy: CaseDetailSheetProps["onCopy"]
}) {
  const param = paramLabel(item)
  const binding = item.data
  const bindingGit = binding ? gitStateOf(repoPathOfDataFile(binding.file)) : null
  return (
    <div className="space-y-4">
      <section>
        <SectionHead title="用例说明" />
        {item.description || item.doc ? (
          <p className="m-0 text-xs leading-relaxed text-foreground/85">
            {item.description ?? item.doc}
          </p>
        ) : (
          <div className="rounded-md border border-dashed border-border bg-muted/20 px-2.5 py-2 text-xs leading-relaxed text-muted-foreground/70">
            未填写说明。建议补充验证目标、前置条件和预期结果，方便业务方评审。
          </div>
        )}
      </section>

      {item.asset === "business" ? (
        <section>
          <SectionHead title="管理信息" />
          <p className="m-0 rounded-md border border-border bg-muted/20 px-2.5 py-2 text-xs leading-relaxed text-muted-foreground/70">
            负责人 / 优先级 / 需求链接尚未接入；当前索引只有 suite、feature/story 与 marker。
          </p>
        </section>
      ) : null}

      <section>
        <SectionHead title="执行状态" />
        <RunSummary item={item} snapshotAt={snapshotAt} />
      </section>

      <section>
        <SectionHead title="定位" />
        <Field label="目录">
          {SUITE_LABEL[item.suite]}
          <span className="ml-1.5 text-muted-foreground/60">
            {item.file.split("/").slice(0, 2).join("/")}
          </span>
        </Field>
        <Field label="文件">
          <code className="case-sheet-monospace text-xs">{item.file}</code>
        </Field>
        <Field label="行号">
          <code className="case-sheet-monospace text-xs">{item.line}</code>
        </Field>
        <Field label="类 / 函数">
          <code className="case-sheet-monospace text-xs">
            {item.className ? `${item.className}.` : ""}
            {item.func}
          </code>
        </Field>
        {param ? (
          <Field label="参数 id">
            <code className="case-sheet-monospace text-xs">{param}</code>
          </Field>
        ) : null}
      </section>

      <section>
        <SectionHead title="数据绑定" />
        {binding ? (
          <>
            <Field label="YAML">
              <span className="inline-flex min-w-0 flex-wrap items-center gap-1.5">
                <code className="case-sheet-monospace text-xs">
                  {binding.file}#{binding.group}
                </code>
                <GitStateBadge state={bindingGit} />
              </span>
            </Field>
            <Field label="字段">
              {binding.fields.length ? (
                <span className="flex flex-wrap gap-1">
                  {binding.fields.map((field) => (
                    <Chip key={field}>{field}</Chip>
                  ))}
                </span>
              ) : (
                "—"
              )}
            </Field>
            <button
              type="button"
              onClick={() => onOpenData(binding.file, binding.group)}
              className="mt-1 text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
            >
              在测试数据中查看 →
            </button>
          </>
        ) : (
          <p className="m-0 text-xs text-muted-foreground/70">
            未绑定 YAML 数据（没有 <code className="case-sheet-monospace">yaml_data</code> marker）。
          </p>
        )}
      </section>

      <section>
        <SectionHead title="跳过条件" />
        {item.skipInfo ? (
          <div className="rounded-md border border-warning-border bg-warning-soft px-2.5 py-2 text-xs text-warning">
            <div className="flex items-center gap-1.5 font-medium">
              <CircleSlashIcon className="size-3" strokeWidth={2.4} aria-hidden="true" />
              {SKIP_KIND_LABEL[item.skipInfo.kind]}
              <span className="ml-auto text-[10px] font-normal opacity-80">
                {item.skipInfo.source === "static" ? "静态 skipif" : "上次运行跳过"}
              </span>
            </div>
            <p className="mt-1 mb-0 leading-relaxed break-words">
              {item.skipInfo.reason}
            </p>
          </div>
        ) : (
          <div className="flex items-center gap-1.5 rounded-md border border-border bg-muted/20 px-2.5 py-2 text-xs text-muted-foreground">
            <CircleCheckIcon className="size-3 text-success" aria-hidden="true" />
            未发现跳过条件（实际仍可能因环境或网络跳过）
          </div>
        )}
      </section>

      <section>
        <SectionHead
          title="标记"
          note={
            item.markers.length ? (
              <span className="font-normal text-muted-foreground/60">
                pytest -m 可选中
              </span>
            ) : null
          }
        />
        {item.markers.length ? (
          <div className="flex flex-wrap gap-1">
            {item.markers.map((marker) => (
              <MarkerChip key={marker} name={marker} />
            ))}
          </div>
        ) : (
          <p className="m-0 text-xs text-muted-foreground/70">
            没有 marker：<code className="case-sheet-monospace">-m</code> 选不中这条用例。
          </p>
        )}
      </section>

      <section>
        <SectionHead title="Allure 标签" />
        {item.feature || item.story || item.severity ? (
          <>
            <Field label="feature">{item.feature ?? "—"}</Field>
            <Field label="story">{item.story ?? "—"}</Field>
            <Field label="severity">{item.severity ?? "—"}</Field>
          </>
        ) : (
          <p className="m-0 text-xs text-muted-foreground/70">
            未声明 feature / story，报告里只会显示函数名。
          </p>
        )}
      </section>

      <section>
        <SectionHead title="依赖 fixture" />
        {item.fixtures.length ? (
          <div className="flex flex-wrap gap-1">
            {item.fixtures.map((fixture) => (
              <Chip key={fixture}>{fixture}</Chip>
            ))}
          </div>
        ) : (
          <p className="m-0 text-xs text-muted-foreground/70">无额外 fixture。</p>
        )}
      </section>

      <section>
        <details className="group rounded-md border border-border bg-muted/10">
          <summary className="flex cursor-pointer list-none items-center gap-1.5 px-2.5 py-2 text-xs font-semibold tracking-wide text-muted-foreground/70">
            Git 状态
            <GitStateBadge state={item.git} />
            <span className="ml-auto text-[10px] font-normal text-muted-foreground/50 group-open:hidden">
              展开
            </span>
            <span className="ml-auto hidden text-[10px] font-normal text-muted-foreground/50 group-open:inline">
              收起
            </span>
          </summary>
          <div className="border-t border-border px-2.5 py-2">
            <GitFileSection
              path={repoPathOfCase(item.file)}
              state={item.git}
              onCopy={onCopy}
            />
          </div>
        </details>
      </section>
    </div>
  )
}

function DataTab({
  item,
  onOpenData,
}: {
  item: CaseItem
  onOpenData: CaseDetailSheetProps["onOpenData"]
}) {
  const binding = item.data
  if (!binding) {
    return (
      <div className="rounded-md border border-dashed border-border px-3 py-6 text-center text-xs text-muted-foreground/70">
        <DatabaseIcon className="mx-auto mb-2 size-5 text-muted-foreground/40" aria-hidden="true" />
        该用例不读取 YAML 数据（没有 <code className="case-sheet-monospace">yaml_data</code> marker）。
      </div>
    )
  }

  const bindingGit = gitStateOf(repoPathOfDataFile(binding.file))

  return (
    <div className="space-y-3">
      <SectionHead title="YAML 数据绑定" />
      <div className="rounded-md border border-border bg-background p-2.5 shadow-xs">
        <div className="flex items-start gap-2">
          <span className="mt-0.5 grid size-6 shrink-0 place-items-center rounded bg-violet-soft text-violet">
            <DatabaseIcon className="size-3" aria-hidden="true" />
          </span>
          <div className="min-w-0">
            <code className="block truncate text-xs font-medium text-foreground">
              {binding.file}#{binding.group}
            </code>
            <span className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground/70">
              {binding.fields.length} 个字段由该 group 提供
              <GitStateBadge state={bindingGit} />
            </span>
          </div>
        </div>
        {binding.fields.length ? (
          <div className="mt-2 flex flex-wrap gap-1 border-t border-dashed border-border pt-2">
            {binding.fields.map((field) => (
              <Chip key={field}>{field}</Chip>
            ))}
          </div>
        ) : null}
      </div>

      <Button
        type="button"
        variant="outline"
        size="sm"
        className="h-[30px] w-full gap-1.5 text-xs"
        onClick={() => onOpenData(binding.file, binding.group)}
      >
        <DatabaseIcon className="size-3" aria-hidden="true" />
        在测试数据中查看
      </Button>

      <p className="m-0 text-[11px] leading-relaxed text-muted-foreground/60">
        字段名必须与测试函数参数名完全一致；缺字段会在收集期报错，多出的字段会被静默忽略。
      </p>
    </div>
  )
}

function RunTab({ item, snapshotAt }: { item: CaseItem; snapshotAt: string }) {
  return (
    <div className="space-y-3">
      <SectionHead
        title="索引快照中的结果"
        note={
          <span className="text-[11px] font-normal text-muted-foreground/60">
            快照 {formatGeneratedAt(snapshotAt)}
          </span>
        }
      />
      <RunSummary item={item} snapshotAt={snapshotAt} />

      <div>
        <SectionHead title="运行命令" />
        <pre className="case-sheet-monospace m-0 rounded border border-border bg-muted/40 px-2 py-1.5 text-[11px] leading-relaxed whitespace-pre-wrap text-foreground/80">
          {`cd engine\n.venv\\Scripts\\python -m pytest "${item.id}"`}
        </pre>
      </div>

      <p className="m-0 text-[11px] leading-relaxed text-muted-foreground/60">
        页面不执行用例。结果来自生成索引时执行的一次 pytest；e2e 默认不纳入执行范围。
      </p>
    </div>
  )
}

function HistoryView({
  item,
  onCopy,
}: {
  item: CaseItem
  onCopy: CaseDetailSheetProps["onCopy"]
}) {
  return (
    <div className="space-y-3">
      <SectionHead
        title="文件提交历史"
        note={
          <span className="text-[11px] font-normal text-muted-foreground/60">
            按文件 · 最多 10 条
          </span>
        }
      />
      <GitHistoryList state={item.git} onCopy={onCopy} />
    </div>
  )
}

export function CaseDetailSheet({
  open,
  onOpenChange,
  item,
  detailTab,
  onDetailTabChange,
  index,
  total,
  canPrev,
  canNext,
  onPrev,
  onNext,
  onRestoreFocus,
  onCopy,
  onOpenData,
  snapshotAt,
}: CaseDetailSheetProps) {
  const closeRef = React.useRef<HTMLButtonElement>(null)

  if (!item) {
    return (
      <Sheet open={false} onOpenChange={onOpenChange}>
        <SheetContent side="right" className="hidden" />
      </Sheet>
    )
  }

  const binding = item.data

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side="right"
        showCloseButton={false}
        overlayClassName="case-detail-overlay"
        className={cn(
          "case-detail-sheet gap-0 overflow-hidden p-0",
          detailTab === "source" && "case-detail-sheet--source"
        )}
        aria-label="用例详情"
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          closeRef.current?.focus()
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          onRestoreFocus()
        }}
      >
        <SheetTitle className="sr-only">用例详情：{item.displayTitle}</SheetTitle>
        <SheetDescription className="sr-only">
          {item.id}
        </SheetDescription>

        <div className="flex flex-none flex-col border-b border-border px-4 pt-3 pb-2.5">
          <div className="flex min-h-5 flex-wrap items-center gap-x-1.5 gap-y-1">
            <span className="shrink-0 text-xs tracking-wide whitespace-nowrap text-muted-foreground/60">
              用例详情
            </span>
            <span className="inline-flex h-[18px] items-center rounded border border-border bg-muted/50 px-1.5 text-[10px] font-medium text-muted-foreground">
              {SUITE_LABEL[item.suite]}
            </span>
            <AssetBadge kind={item.asset} />
            <GitStateBadge state={item.git} />
            {item.lastRun ? <OutcomeBadge run={item.lastRun} /> : null}
            <div className="ml-auto flex items-center gap-0.5">
              <span className="mr-0.5 text-xs tabular-nums text-muted-foreground/70">
                {index + 1} / {total}
              </span>
              <button
                type="button"
                aria-label="上一条用例"
                title="上一条"
                disabled={!canPrev}
                onClick={onPrev}
                className="grid size-6 place-items-center rounded text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-30"
              >
                <ChevronLeftIcon className="size-3.5" aria-hidden="true" />
              </button>
              <button
                type="button"
                aria-label="下一条用例"
                title="下一条"
                disabled={!canNext}
                onClick={onNext}
                className="grid size-6 place-items-center rounded text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-30"
              >
                <ChevronRightIcon className="size-3.5" aria-hidden="true" />
              </button>
              <button
                ref={closeRef}
                type="button"
                aria-label="关闭详情"
                onClick={() => onOpenChange(false)}
                className="grid size-6 place-items-center rounded text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                <XIcon className="size-3.5" aria-hidden="true" />
              </button>
            </div>
          </div>

          <h2
            className="mt-1.5 mb-0.5 text-[17px] leading-tight font-semibold tracking-tight"
            title={item.title}
          >
            {item.displayTitle}
          </h2>

          <div className="flex min-w-0 items-center gap-1">
            <code className="truncate text-xs text-muted-foreground/80">
              {item.id}
            </code>
            <button
              type="button"
              aria-label="复制 nodeid"
              title="复制 nodeid"
              onClick={() => onCopy(item.id, "已复制 nodeid")}
              className="grid size-5 shrink-0 place-items-center rounded text-muted-foreground/60 hover:bg-muted hover:text-foreground"
            >
              <CopyIcon className="size-2.5" aria-hidden="true" />
            </button>
          </div>

          <div className="mt-1.5 flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground/60">
            <FileCodeIcon className="size-3 shrink-0" aria-hidden="true" />
            <code className="truncate">
              {item.file}:{item.line}
            </code>
            <button
              type="button"
              aria-label="复制 路径:行"
              title="复制 路径:行"
              onClick={() => onCopy(`${item.file}:${item.line}`, "已复制 路径:行")}
              className="grid size-5 shrink-0 place-items-center rounded text-muted-foreground/60 hover:bg-muted hover:text-foreground"
            >
              <CopyIcon className="size-2.5" aria-hidden="true" />
            </button>
          </div>

          {item.markers.length || item.feature || item.story ? (
            <div className="mt-2 flex flex-wrap items-center gap-1">
              {item.markers.map((marker) => (
                <MarkerChip key={marker} name={marker} />
              ))}
              {item.feature ? (
                <span className="inline-flex h-[17px] items-center gap-1 rounded border border-border bg-muted/40 px-1.5 text-[10px] text-muted-foreground">
                  <TagIcon className="size-2.5" aria-hidden="true" />
                  {item.feature}
                  {item.story ? ` / ${item.story}` : ""}
                </span>
              ) : null}
            </div>
          ) : null}
        </div>

        <div
          role="tablist"
          aria-label="用例详情"
          className="flex h-[38px] flex-none items-center gap-px border-b border-border bg-muted/10 px-2.5"
        >
          {DETAIL_TABS.map((tab, tabIndex) => {
            const active = detailTab === tab.key
            return (
              <button
                key={tab.key}
                id={detailTabId(tab.key)}
                type="button"
                role="tab"
                aria-selected={active}
                aria-controls={DETAIL_PANEL_ID}
                tabIndex={active ? 0 : -1}
                onClick={() => onDetailTabChange(tab.key)}
                onKeyDown={(event) => {
                  const delta =
                    event.key === "ArrowRight"
                      ? 1
                      : event.key === "ArrowLeft"
                        ? -1
                        : 0
                  if (!delta) {
                    if (event.key !== "Home" && event.key !== "End") return
                    event.preventDefault()
                    const target =
                      event.key === "Home"
                        ? DETAIL_TABS[0]
                        : DETAIL_TABS[DETAIL_TABS.length - 1]
                    onDetailTabChange(target.key)
                    document.getElementById(detailTabId(target.key))?.focus()
                    return
                  }
                  event.preventDefault()
                  const next =
                    DETAIL_TABS[
                      (tabIndex + delta + DETAIL_TABS.length) % DETAIL_TABS.length
                    ]
                  onDetailTabChange(next.key)
                  document.getElementById(detailTabId(next.key))?.focus()
                }}
                className={cn(
                  "relative inline-flex h-full items-center gap-1 px-1.5 text-xs whitespace-nowrap transition-colors",
                  active
                    ? "font-medium text-foreground"
                    : "text-muted-foreground hover:text-foreground"
                )}
              >
                {tab.label}
                {tab.key === "data" && item.data ? (
                  <span className="size-1 rounded-full bg-violet" aria-hidden="true" />
                ) : null}
                {active ? (
                  <span className="absolute right-1.5 bottom-[-1px] left-1.5 h-0.5 rounded-t bg-foreground" />
                ) : null}
              </button>
            )
          })}
        </div>

        <div
          role="tabpanel"
          id={DETAIL_PANEL_ID}
          aria-labelledby={detailTabId(detailTab)}
          tabIndex={-1}
          key={item.id}
          className={cn(
            "min-h-0 flex-1",
            detailTab === "source" ? "overflow-hidden" : "overflow-y-auto px-4 py-3"
          )}
        >
          {detailTab === "overview" ? (
            <Overview
              item={item}
              snapshotAt={snapshotAt}
              onOpenData={onOpenData}
              onCopy={onCopy}
            />
          ) : detailTab === "source" ? (
            <CaseSourceView item={item} snapshotAt={snapshotAt} onCopy={onCopy} />
          ) : detailTab === "data" ? (
            <DataTab item={item} onOpenData={onOpenData} />
          ) : detailTab === "history" ? (
            <HistoryView item={item} onCopy={onCopy} />
          ) : (
            <RunTab item={item} snapshotAt={snapshotAt} />
          )}
        </div>

        <div className="flex flex-none items-center gap-1.5 border-t border-border bg-background px-3 py-2.5">
          <Button
            type="button"
            size="sm"
            className="h-[30px] flex-1 gap-1 text-xs"
            onClick={() => onCopy(`cd engine\n.venv\\Scripts\\python -m pytest "${item.id}"`, "已复制运行命令")}
          >
            <SquareTerminalIcon className="size-3" aria-hidden="true" />
            复制运行命令
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={!binding}
            title={binding ? "在测试数据中查看绑定的 group" : "该用例未绑定 YAML 数据"}
            onClick={() => binding && onOpenData(binding.file, binding.group)}
            className="h-[30px] gap-1 px-2.5 text-xs"
          >
            <DatabaseIcon className="size-3" aria-hidden="true" />
            数据
          </Button>
          <button
            type="button"
            aria-label="复制 nodeid"
            title="复制 nodeid"
            onClick={() => onCopy(item.id, "已复制 nodeid")}
            className="grid size-[30px] shrink-0 place-items-center rounded-md border border-border bg-background text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <ClipboardCopyIcon className="size-3.5" aria-hidden="true" />
          </button>
        </div>
      </SheetContent>
    </Sheet>
  )
}
