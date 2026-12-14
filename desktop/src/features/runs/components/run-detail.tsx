/** 运行详情外壳：状态头、关键数字、三个页签（概览 / 用例 / 套件）。 */

import * as React from "react"
import { toast } from "sonner"
import {
  CopyIcon,
  GitCommitHorizontalIcon,
  ListChecksIcon,
  PackageIcon,
  PlayIcon,
  SquareIcon,
  TimerIcon,
} from "lucide-react"

import { Button } from "@/components/ui/button"
import { cn } from "cn"
import { cancelRun } from "@/features/workspace/client"
import type { CaseFilters } from "../lib/run-filters"
import {
  formatBytes,
  formatDateTime,
  formatDuration,
  formatPassRate,
  rerunCommand,
} from "../lib/run-format"
import type { Run, RunIndex } from "../types"
import { RunArtifacts } from "./run-artifacts"
import { RunCases } from "./run-cases"
import { RunLog } from "./run-log"
import { RunOverview } from "./run-overview"
import { RunStatusChip, RunStatusIcon } from "./run-status"
import { RunSuites } from "./run-suites"

export type RunDetailTab = "overview" | "cases" | "suites" | "log"

const TAB_LABEL: Record<RunDetailTab, string> = {
  overview: "概览",
  cases: "用例",
  suites: "套件",
  log: "日志",
}

const MODE_LABEL: Record<string, string> = {
  command: "命令",
  adapter: "Executor",
  none: "仅结果",
  import: "导入",
}

function Stat({
  label,
  value,
  tone,
}: {
  label: string
  value: React.ReactNode
  tone?: "ok" | "bad" | "warn" | "muted"
}) {
  return (
    <div className="run-stat">
      <span className="run-stat-label">{label}</span>
      <span
        className={cn(
          "run-stat-value",
          tone === "ok" && "text-success",
          tone === "bad" && "text-critical",
          tone === "warn" && "text-warning",
          tone === "muted" && "text-muted-foreground/60"
        )}
      >
        {value}
      </span>
    </div>
  )
}

function MetaChip({
  icon,
  children,
  title,
  muted = false,
}: {
  icon: React.ReactNode
  children: React.ReactNode
  title?: string
  muted?: boolean
}) {
  return (
    <span
      title={title}
      className={cn(
        "inline-flex h-[22px] max-w-full items-center gap-1 rounded border px-1.5 text-[11px] whitespace-nowrap",
        muted
          ? "border-dashed border-border bg-transparent text-muted-foreground/60"
          : "border-border bg-muted/40 text-foreground/75"
      )}
    >
      {icon}
      <span className="truncate">{children}</span>
    </span>
  )
}

export type RunDetailProps = {
  run: Run
  index: RunIndex
  tab: RunDetailTab
  onTabChange: (tab: RunDetailTab) => void
  caseFilters: CaseFilters
  onCaseFiltersChange: (patch: Partial<CaseFilters>) => void
  caseSearchRef: React.RefObject<HTMLInputElement | null>
  onCopy: (text: string, message: string) => void
  onOpenSuites: () => void
}

export function RunDetail({
  run,
  index,
  tab,
  onTabChange,
  caseFilters,
  onCaseFiltersChange,
  caseSearchRef,
  onCopy,
  onOpenSuites,
}: RunDetailProps) {
  const command = rerunCommand(run)
  const total = run.counts.total || 1
  const [canceling, setCanceling] = React.useState(false)

  const cancel = async () => {
    if (canceling) return
    setCanceling(true)
    try {
      await cancelRun(run.id)
      toast.success("已请求取消运行")
    } catch (error: unknown) {
      toast.error(error instanceof Error ? error.message : "取消失败")
    } finally {
      setCanceling(false)
    }
  }

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col bg-background">
      <header className="run-detail-head">
        <div className="flex min-w-0 flex-wrap items-start gap-x-3 gap-y-2">
          <RunStatusIcon status={run.status} className="mt-0.5 size-5" />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="run-detail-title" title={run.id}>
                {run.label}
              </h2>
              <RunStatusChip run={run} />
            </div>
            <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-muted-foreground/70">
              <span className="run-mono">{run.id}</span>
              <span className="text-muted-foreground/35">·</span>
              <span>第 {run.index} 次运行</span>
              <span className="text-muted-foreground/35">·</span>
              <span>{formatDateTime(run.startedAt)}</span>
              <span className="text-muted-foreground/35">·</span>
              <span className="inline-flex items-center gap-1">
                <TimerIcon className="size-3" aria-hidden="true" />
                {formatDuration(run.durationMs)}
              </span>
            </div>
            <div className="mt-1.5 flex flex-wrap items-center gap-1">
              <MetaChip
                icon={<PlayIcon className="size-3" aria-hidden="true" />}
                muted={!run.command}
                title={
                  run.command
                    ? run.command
                    : "这次运行没有记录命令（导入或 Executor 模式）。"
                }
              >
                {run.command ? "已记录命令" : "命令未记录"}
              </MetaChip>
              <MetaChip
                icon={<PlayIcon className="size-3" aria-hidden="true" />}
                muted={!run.mode}
                title="执行方式：命令 / Executor / 仅结果 / 导入"
              >
                执行 {run.mode ? (MODE_LABEL[run.mode] ?? run.mode) : "未记录"}
              </MetaChip>
              <MetaChip
                icon={<ListChecksIcon className="size-3" aria-hidden="true" />}
                muted={!run.env}
                title={
                  run.env
                    ? "来自账本 env 字段"
                    : "账本没有记录环境，不根据当前 .env 推断。"
                }
              >
                环境 {run.env ?? "未记录"}
              </MetaChip>
              <MetaChip
                icon={
                  <GitCommitHorizontalIcon className="size-3" aria-hidden="true" />
                }
                muted={!run.git}
                title={
                  run.git
                    ? "运行时的 Git 引用"
                    : "账本不保存提交；侧栏 HEAD 是最近一次读取仓库时的状态。"
                }
              >
                Git {run.git?.commit ?? "未记录"}
              </MetaChip>
              <MetaChip
                icon={<PackageIcon className="size-3" aria-hidden="true" />}
                title={`结果来源：${run.source.kind} · ${run.source.resultFiles} 个产物`}
              >
                {run.source.resultFiles} 个产物 · {formatBytes(run.artifacts.bytes)}
              </MetaChip>
            </div>
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-1.5">
            {run.status === "running" ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-[28px] gap-1 px-2 text-xs"
                disabled={canceling}
                onClick={() => void cancel()}
              >
                <SquareIcon className="size-3" aria-hidden="true" />
                {canceling ? "取消中…" : "取消"}
              </Button>
            ) : null}
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-[28px] gap-1 px-2 text-xs"
              onClick={() => onCopy(run.id, "已复制运行 ID")}
            >
              <CopyIcon className="size-3" aria-hidden="true" />
              运行 ID
            </Button>
            <Button
              type="button"
              size="sm"
              className="h-[28px] gap-1 px-2 text-xs"
              onClick={() => onCopy(command, "已复制等价重跑命令")}
            >
              <CopyIcon className="size-3" aria-hidden="true" />
              重跑命令
            </Button>
          </div>
        </div>

        <div className="run-stat-strip">
          <Stat label="用例" value={run.counts.total} />
          <Stat label="通过" value={run.counts.passed} tone="ok" />
          <Stat
            label="失败"
            value={run.counts.failed}
            tone={run.counts.failed > 0 ? "bad" : "muted"}
          />
          <Stat
            label="跳过"
            value={run.counts.skipped}
            tone={run.counts.skipped > 0 ? "warn" : "muted"}
          />
          <Stat label="通过率" value={`${formatPassRate(run.passRate)}%`} />
          <Stat label="耗时" value={formatDuration(run.durationMs)} />
          <div className="run-stat-bar" aria-hidden="true">
            <span
              className="run-stat-bar-pass"
              style={{ width: `${(run.counts.passed / total) * 100}%` }}
            />
            <span
              className="run-stat-bar-fail"
              style={{ width: `${(run.counts.failed / total) * 100}%` }}
            />
            <span
              className="run-stat-bar-skip"
              style={{ width: `${(run.counts.skipped / total) * 100}%` }}
            />
          </div>
        </div>
      </header>

      <div className="run-detail-tabs" role="tablist" aria-label="运行详情">
        {(Object.keys(TAB_LABEL) as RunDetailTab[]).map((key) => {
          const active = tab === key
          const count =
            key === "cases"
              ? run.counts.total
              : key === "suites"
                ? run.suites.length
                : null
          return (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => onTabChange(key)}
              className={cn("run-detail-tab", active && "run-detail-tab--active")}
            >
              {TAB_LABEL[key]}
              {count === null ? null : (
                <span className="tabular-nums opacity-60">{count}</span>
              )}
            </button>
          )
        })}
        <span className="ml-auto hidden items-center gap-1 pr-2 text-[10px] text-muted-foreground/45 sm:inline-flex">
          导出时 HEAD {index.repo.commit ?? "不可用"}
        </span>
      </div>

      {tab === "overview" ? (
        <div className="run-overview-scroll">
          <RunOverview
            run={run}
            index={index}
            onCopy={onCopy}
            onOpenCases={(patch) => {
              if (patch) onCaseFiltersChange(patch)
              onTabChange("cases")
            }}
            onOpenSuites={onOpenSuites}
            onOpenCase={(item) => {
              onCaseFiltersChange({
                q: item.name,
                suite: item.suite,
                tab: "all",
              })
              onTabChange("cases")
            }}
          />
          {run.artifactEntries && run.artifactEntries.length > 0 ? (
            <RunArtifacts runId={run.id} entries={run.artifactEntries} />
          ) : null}
        </div>
      ) : null}

      {tab === "cases" ? (
        <RunCases
          key={run.id}
          run={run}
          filters={caseFilters}
          onFiltersChange={onCaseFiltersChange}
          onCopy={onCopy}
          searchRef={caseSearchRef}
        />
      ) : null}

      {tab === "suites" ? (
        <RunSuites
          run={run}
          suites={run.suites}
          activeSuite={caseFilters.suite}
          onOpenSuite={(name) => {
            onCaseFiltersChange({ suite: name, tab: "all", q: "" })
            onTabChange("cases")
          }}
        />
      ) : null}

      {tab === "log" ? <RunLog runId={run.id} /> : null}
    </div>
  )
}
