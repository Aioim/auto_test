/** 运行详情「概览」：结论、套件分布、需要关注、最慢用例、运行信息与重跑命令。 */

import {
  ArrowRightIcon,
  CircleCheckIcon,
  CopyIcon,
  InfoIcon,
  TriangleAlertIcon,
} from "lucide-react"

import { Button } from "@/components/ui/button"
import { cn } from "cn"
import type { CaseFilters } from "../lib/run-filters"
import {
  formatBytes,
  formatDateTime,
  formatDuration,
  formatPassRate,
  rerunCommand,
  runTone,
  shortMessage,
  skipGroups,
  skipReason,
  slowestCases,
} from "../lib/run-format"
import type { Run, RunCase, RunIndex } from "../types"
import { CaseStatusIcon, RunStatusIcon } from "./run-status"

function PanelHead({
  title,
  note,
  action,
}: {
  title: string
  note?: string
  action?: React.ReactNode
}) {
  return (
    <div className="flex min-h-[30px] items-center gap-2 border-b border-border px-3 py-1.5">
      <span className="text-xs font-semibold text-foreground/85">{title}</span>
      {note ? (
        <span className="min-w-0 truncate text-[11px] text-muted-foreground/60">
          {note}
        </span>
      ) : null}
      {action ? <div className="ml-auto shrink-0">{action}</div> : null}
    </div>
  )
}

function Fact({
  label,
  value,
  mono = false,
  title,
}: {
  label: string
  value: React.ReactNode
  mono?: boolean
  title?: string
}) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-0.5 text-xs">
      <span className="shrink-0 text-muted-foreground/70">{label}</span>
      <span
        title={title}
        className={cn(
          "min-w-0 truncate text-right font-medium text-foreground/85",
          mono && "run-mono text-[11px]"
        )}
      >
        {value}
      </span>
    </div>
  )
}

export type RunOverviewProps = {
  run: Run
  index: RunIndex
  onCopy: (text: string, message: string) => void
  onOpenCases: (filters?: Partial<CaseFilters>) => void
  onOpenSuites: () => void
  onOpenCase: (item: RunCase) => void
}

export function RunOverview({
  run,
  index,
  onCopy,
  onOpenCases,
  onOpenSuites,
  onOpenCase,
}: RunOverviewProps) {
  const tone = runTone(run)
  const failures = run.cases.filter(
    (item) => item.status === "failed" || item.status === "broken"
  )
  const skips = skipGroups(run)
  const suites = run.suites.slice(0, 8)
  const slowest = slowestCases(run, 6)
  const command = rerunCommand(run)
  const failedCount = Math.max(run.counts.failed, failures.length)
  const headline =
    run.status === "running"
      ? "运行中"
      : run.status === "canceled"
        ? "运行已取消"
        : run.counts.total > 0 && run.counts.passed === 0 && run.counts.unknown > 0
          ? `结果未匹配到用例 · ${run.counts.unknown} 条未知`
          : failedCount > 0
            ? `${failedCount} 条用例失败`
            : run.status === "unknown"
              ? "结果未知"
              : run.counts.skipped > 0
                ? `全部通过 · ${run.counts.skipped} 条跳过`
                : "全部通过"

  return (
    <div className="run-overview">
      <section
        className={cn("run-verdict", `run-verdict--${tone}`)}
        aria-label="运行结论"
      >
        <div className="flex min-w-0 items-start gap-2.5">
          <RunStatusIcon status={run.status} className="mt-0.5 size-5" />
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="m-0 text-sm font-semibold text-foreground">
                {headline}
              </h2>
              <span className="text-[11px] text-muted-foreground/70">
                {run.counts.total} 条用例 · {formatDuration(run.durationMs)}
              </span>
            </div>
            <p className="mt-0.5 mb-0 text-[11px] leading-relaxed text-muted-foreground/70">
              {run.label} · 开始于 {formatDateTime(run.startedAt)} · 第{" "}
              {run.index} 次运行
            </p>
          </div>
        </div>

        <div className="ml-auto flex shrink-0 items-center gap-3">
          <div className="text-right">
            <div className="text-[18px] leading-none font-semibold tabular-nums text-foreground">
              {formatPassRate(run.passRate)}%
            </div>
            <div className="mt-0.5 text-[10px] tracking-wide text-muted-foreground/60">
              通过率
            </div>
          </div>
          <div className="run-rate-track w-[96px]" aria-hidden="true">
            <span
              className="run-rate-fill"
              style={{ width: `${run.passRate}%` }}
            />
          </div>
        </div>
      </section>

      <div className="run-overview-grid">
        <section className="run-panel">
          <PanelHead
            title="套件分布"
            note={`${run.suites.length} 个套件`}
            action={
              <button
                type="button"
                onClick={onOpenSuites}
                className="text-button inline-flex items-center gap-0.5 text-[11px] text-muted-foreground transition-colors hover:text-foreground"
              >
                查看全部
                <ArrowRightIcon className="size-3" aria-hidden="true" />
              </button>
            }
          />
          <div className="px-3 py-2">
            {suites.map((suite) => {
              const suiteRate = suite.total
                ? Math.round((suite.passed / suite.total) * 100)
                : 0
              return (
                <button
                  key={suite.name}
                  type="button"
                  onClick={() =>
                    onOpenCases({
                      tab: "all",
                      suite: suite.name,
                      q: "",
                      sort: "default",
                    })
                  }
                  className="run-suite-row"
                  title={`${suite.total} 条 · 通过 ${suite.passed} · 跳过 ${suite.skipped} · ${formatDuration(suite.durationMs)}`}
                >
                  <span className="run-mono min-w-0 truncate text-[11px] text-foreground/80">
                    {suite.name}
                  </span>
                  <span className="run-suite-bar-wrap">
                    <span className="run-suite-bar">
                      <span
                        className="run-suite-bar-pass"
                        style={{ width: `${suiteRate}%` }}
                      />
                      <span
                        className="run-suite-bar-skip"
                        style={{
                          width: `${suite.total ? (suite.skipped / suite.total) * 100 : 0}%`,
                        }}
                      />
                    </span>
                  </span>
                  <span className="w-8 shrink-0 text-right text-[11px] tabular-nums text-muted-foreground/70">
                    {suite.total}
                  </span>
                  <span className="w-10 shrink-0 text-right text-[11px] tabular-nums text-muted-foreground/50">
                    {formatDuration(suite.durationMs)}
                  </span>
                </button>
              )
            })}
            {run.suites.length > suites.length ? (
              <button
                type="button"
                onClick={onOpenSuites}
                className="text-button mt-1 text-[11px] text-muted-foreground/70 hover:text-foreground"
              >
                还有 {run.suites.length - suites.length} 个套件
              </button>
            ) : null}
          </div>
        </section>

        <section className="run-panel">
          <PanelHead
            title="需要关注"
            note={failures.length ? `${failures.length} 条失败` : `${skips.length} 类跳过原因`}
          />
          <div className="px-3 py-2">
            {failures.length ? (
              <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
                {failures.slice(0, 4).map((item) => (
                  <li key={item.id}>
                    <button
                      type="button"
                      onClick={() => onOpenCase(item)}
                      className="flex w-full items-start gap-1.5 rounded px-1 py-1 text-left transition-colors hover:bg-critical-soft/60"
                    >
                      <CaseStatusIcon status={item.status} className="mt-0.5" />
                      <span className="min-w-0">
                        <span className="block truncate text-[11px] font-medium text-foreground/85">
                          {item.name}
                        </span>
                        <span className="block truncate text-[11px] text-muted-foreground/65">
                          {shortMessage(item.message) || "没有错误信息"}
                        </span>
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            ) : skips.length ? (
              <ul className="m-0 flex list-none flex-col gap-2 p-0">
                {skips.slice(0, 3).map((group) => (
                  <li key={group.message} className="flex items-start gap-1.5">
                    <TriangleAlertIcon
                      className="mt-0.5 size-3.5 shrink-0 text-warning"
                      aria-hidden="true"
                    />
                    <div className="min-w-0">
                      <div className="text-[11px] font-medium text-foreground/85">
                        {group.count} 条 · {skipReason(group.message)}
                      </div>
                      <div className="mt-0.5 text-[11px] text-muted-foreground/60">
                        跳过不等于失败：由 skipif 或 fixture 在运行期判定。
                      </div>
                    </div>
                  </li>
                ))}
                {skips.length > 3 ? (
                  <li className="text-[11px] text-muted-foreground/60">
                    还有 {skips.length - 3} 类原因
                  </li>
                ) : null}
              </ul>
            ) : (
              <div className="flex items-center gap-1.5 text-[11px] text-success">
                <CircleCheckIcon className="size-3.5" aria-hidden="true" />
                没有失败，也没有跳过。
              </div>
            )}
          </div>
        </section>

        <section className="run-panel">
          <PanelHead title="最慢用例" note="按单条耗时" />
          <div className="px-2 py-1.5">
            {slowest.length === 0 ? (
              <p className="m-0 px-1 py-2 text-[11px] text-muted-foreground/60">
                所有用例耗时都低于 1ms，没有可比较的慢用例。
              </p>
            ) : (
              <ol className="m-0 flex list-none flex-col p-0">
                {slowest.map((item, position) => (
                  <li key={item.id}>
                    <button
                      type="button"
                      onClick={() => onOpenCase(item)}
                      className="run-slow-row"
                      title={item.id}
                    >
                      <span className="w-3 shrink-0 text-[11px] tabular-nums text-muted-foreground/40">
                        {position + 1}
                      </span>
                      <span className="min-w-0 flex-1 truncate text-[11px] text-foreground/80">
                        {item.name}
                      </span>
                      <span className="w-24 shrink-0 truncate text-right text-[11px] text-muted-foreground/55">
                        {item.suite}
                      </span>
                      <span className="w-12 shrink-0 text-right text-[11px] tabular-nums text-foreground/70">
                        {formatDuration(item.durationMs)}
                      </span>
                    </button>
                  </li>
                ))}
              </ol>
            )}
          </div>
        </section>

        <section className="run-panel">
          <PanelHead title="运行信息" />
          <div className="px-3 py-2">
            <Fact label="运行 ID" value={run.id} mono />
            <Fact label="开始" value={formatDateTime(run.startedAt)} />
            <Fact label="结束" value={formatDateTime(run.finishedAt)} />
            <Fact
              label="环境"
              value={
                run.env ?? (
                  <span className="font-normal text-muted-foreground/60">
                    未记录
                  </span>
                )
              }
              title="账本 env 字段；没有记录时不根据当前 .env 推断。"
            />
            <Fact
              label="命令"
              value={
                run.command ? (
                  <code className="run-mono break-all text-[11px]">{run.command}</code>
                ) : (
                  <span className="font-normal text-muted-foreground/60">
                    未记录
                  </span>
                )
              }
              title="引擎执行的真实 argv；导入或 Executor 模式的运行没有记录。"
            />
            <Fact
              label="Git"
              value={
                run.git ? (
                  `${run.git.commit ?? ""}${run.git.branch ? ` · ${run.git.branch}` : ""}`
                ) : (
                  <span className="font-normal text-muted-foreground/60">
                    未记录
                  </span>
                )
              }
              title="账本不保存提交；侧栏的 HEAD 是最近一次读取仓库时的状态。"
            />
            <Fact
              label="结果来源"
              value={
                run.source.kind === "ledger"
                  ? `运行账本 · ${run.source.resultFiles} 个产物`
                  : `Allure · ${run.source.resultFiles} 个 result.json`
              }
            />
            <Fact
              label="产物"
              value={`${run.artifacts.other + run.artifacts.text + run.artifacts.image} 个 · ${formatBytes(
                run.artifacts.bytes
              )}`}
            />
            <Fact
              label="读取时 HEAD"
              value={
                index.repo.commit
                  ? `${index.repo.commit}${index.repo.branch ? ` · ${index.repo.branch}` : ""}`
                  : "未记录（运行账本不保存仓库状态）"
              }
              mono
              title="只说明读取时的仓库状态，不代表运行时的提交。"
            />
          </div>
        </section>

        <section className="run-panel run-panel-wide">
          <PanelHead title="重跑这次运行" note="引擎实际执行的 argv" />
          <div className="px-3 py-2.5">
            <pre className="run-pre m-0">
              {command || "这次运行没有记录命令（导入或 Executor 模式）"}
            </pre>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <Button
                type="button"
                size="sm"
                className="h-[26px] gap-1 px-2 text-xs"
                onClick={() => onCopy(command, "已复制等价重跑命令")}
              >
                <CopyIcon className="size-3" aria-hidden="true" />
                复制命令
              </Button>
              <span className="inline-flex items-center gap-1 text-[11px] text-muted-foreground/60">
                <InfoIcon className="size-3" aria-hidden="true" />
                原始命令、环境与提交以账本记录为准；页面不猜测缺失项。
              </span>
            </div>
          </div>
        </section>
      </div>
    </div>
  )
}
