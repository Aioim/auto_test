/**
 * Scope-local run controls for V5.
 *
 * Starting a run is always an explicit user action. The panel reads the
 * canonical Run record, so it does not maintain a second result ledger.
 */

import * as React from "react"
import {
  ClockIcon,
  LoaderCircleIcon,
  PlayIcon,
  SquareIcon,
  TriangleAlertIcon,
} from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { cn } from "cn"

import {
  cancelRun,
  getRun,
  listRuns,
  startRun,
  type RunCounts,
  type RunRecord,
  type RunSummary,
  type TestScope,
} from "../client"
import {
  CASE_STATE_LABELS,
  RUN_STATE_TONES,
  formatDuration,
  formatScannedAt,
  resultSourceLabel,
  runnerStateLabel,
} from "../lib/view"

export type RunPanelProps = {
  workspaceId: string
  scope: TestScope
}

function failureMessage(reason: unknown): string {
  if (reason instanceof Error) return reason.message
  if (typeof reason === "string") return reason
  return "运行操作失败"
}

function StateBadge({ state }: { state: RunRecord["state"] }) {
  return (
    <Badge
      variant="outline"
      className={cn("h-[22px] border px-2 text-[11px]", RUN_STATE_TONES[state])}
    >
      {runnerStateLabel(state)}
    </Badge>
  )
}

function CountPills({ counts }: { counts: RunCounts }) {
  const items: Array<[string, number, string]> = [
    ["总数", counts.total, "text-foreground"],
    ["通过", counts.passed, "text-emerald-600 dark:text-emerald-300"],
    ["失败", counts.failed, "text-red-600 dark:text-red-300"],
    ["跳过", counts.skipped, "text-muted-foreground"],
    ["错误", counts.errors, "text-red-600 dark:text-red-300"],
    ["xfail", counts.xfailed, "text-amber-600 dark:text-amber-300"],
    ["xpass", counts.xpassed, "text-amber-600 dark:text-amber-300"],
  ]
  return (
    <div className="flex flex-wrap gap-1.5">
      {items
        .filter(([, value]) => value > 0)
        .map(([label, value, className]) => (
          <span
            key={label}
            className={cn(
              "inline-flex items-center gap-1 rounded-md bg-muted px-2 py-0.5 text-[10.5px]",
              className
            )}
          >
            <span className="text-muted-foreground">{label}</span>
            <b className="tabular-nums">{value}</b>
          </span>
        ))}
    </div>
  )
}

function RunDetail({ run }: { run: RunRecord }) {
  const cases = run.cases.slice(0, 80)
  return (
    <div className="mt-2 rounded-lg border border-border/70 bg-muted/20 p-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <StateBadge state={run.state} />
        <span className="font-mono text-[10.5px] text-muted-foreground">
          {run.id}
        </span>
        {run.profile ? (
          <Badge
            variant="outline"
            className="h-[20px] px-1.5 text-[10px]"
          >
            配置 {run.profile}
          </Badge>
        ) : null}
        <span className="text-[10.5px] text-muted-foreground">
          {formatScannedAt(run.startedAt)}
          {run.finishedAt
            ? ` → ${formatScannedAt(run.finishedAt)}`
            : ""}
        </span>
        <span className="inline-flex items-center gap-1 text-[10.5px] text-muted-foreground">
          <ClockIcon className="size-3" />
          {formatDuration(run.durationMs)}
        </span>
        <span className="text-[10.5px] text-muted-foreground">
          {resultSourceLabel(run.resultSource)}
        </span>
        {run.exitCode !== undefined && run.exitCode !== null ? (
          <span className="text-[10.5px] text-muted-foreground">
            exit {run.exitCode}
          </span>
        ) : null}
      </div>
      {run.reason ? (
        <p className="m-0 mt-1.5 text-[11px] leading-relaxed text-muted-foreground">
          {run.reason}
        </p>
      ) : null}
      <div className="mt-2">
        <CountPills counts={run.counts} />
      </div>
      {run.detailUnavailable.length > 0 ? (
        <div className="mt-2 rounded-md border border-amber-500/30 bg-amber-500/5 px-2.5 py-2">
          <div className="flex items-center gap-1.5 text-[11px] font-medium text-amber-800 dark:text-amber-200">
            <TriangleAlertIcon className="size-3.5" />
            结果详情不完整
          </div>
          <ul className="m-0 mt-1 flex list-disc flex-col gap-0.5 p-0 pl-4 text-[10.5px] leading-relaxed text-amber-800/80 dark:text-amber-200/80">
            {run.detailUnavailable.map((item, index) => (
              <li key={`${item}:${index}`}>{item}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {cases.length > 0 ? (
        <div className="mt-2">
          <div className="mb-1 text-[10.5px] font-medium text-muted-foreground">
            用例结果（{run.cases.length}）
          </div>
          <div className="max-h-64 overflow-y-auto rounded-md border border-border/60 bg-background">
            {cases.map((caseResult) => (
              <div
                key={caseResult.nodeid}
                className="border-b border-border/50 px-2 py-1.5 last:border-b-0"
              >
                <div className="flex items-start gap-2">
                  <Badge
                    variant="outline"
                    className={cn(
                      "h-[20px] shrink-0 px-1.5 text-[10px]",
                      caseResult.state === "passed"
                        ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                        : caseResult.state === "failed" ||
                            caseResult.state === "error"
                          ? "border-red-500/30 bg-red-500/10 text-red-700 dark:text-red-300"
                          : "border-border text-muted-foreground"
                    )}
                  >
                    {CASE_STATE_LABELS[caseResult.state]}
                  </Badge>
                  <span className="min-w-0 flex-1 break-all font-mono text-[10.5px] leading-relaxed text-foreground">
                    {caseResult.nodeid}
                  </span>
                  <span className="shrink-0 text-[10px] tabular-nums text-muted-foreground">
                    {formatDuration(caseResult.durationMs)}
                  </span>
                </div>
                {caseResult.message ? (
                  <pre className="m-0 mt-1 max-h-24 overflow-auto whitespace-pre-wrap break-words rounded bg-muted/50 px-2 py-1.5 font-mono text-[10px] leading-relaxed text-muted-foreground">
                    {caseResult.message}
                  </pre>
                ) : null}
              </div>
            ))}
            {run.cases.length > cases.length ? (
              <div className="px-2 py-1.5 text-[10.5px] text-muted-foreground">
                省略其余 {run.cases.length - cases.length} 个用例
              </div>
            ) : null}
          </div>
        </div>
      ) : run.state === "running" ? (
        <div className="mt-2 flex items-center gap-1.5 text-[11px] text-muted-foreground">
          <LoaderCircleIcon className="size-3.5 animate-spin" />
          等待 pytest 报告用例结果…
        </div>
      ) : (
        <div className="mt-2 text-[11px] text-muted-foreground">
          没有可展示的逐用例结果。
        </div>
      )}
      <details className="mt-2">
        <summary className="cursor-pointer text-[10.5px] text-muted-foreground">
          命令、运行时与路径
        </summary>
        <div className="mt-1.5 flex flex-col gap-1 text-[10.5px] leading-relaxed">
          <div className="break-all font-mono text-muted-foreground">
            {run.command.join(" ")}
          </div>
          <div className="break-all text-muted-foreground">
            cwd：{run.cwd}
          </div>
          {run.runtime ? (
            <div className="break-all text-muted-foreground">
              运行时：{run.runtime.source} · {run.runtime.path} · Python{" "}
              {run.runtime.pythonVersion ?? "?"} · pytest{" "}
              {run.runtime.pytestVersion ?? "?"}
            </div>
          ) : null}
          <div className="break-all text-muted-foreground">
            日志：{run.logPath}
          </div>
        </div>
      </details>
    </div>
  )
}

function HistoryRow({
  run,
  active,
  onOpen,
}: {
  run: RunSummary
  active: boolean
  onOpen: (runId: string) => void
}) {
  return (
    <button
      type="button"
      onClick={() => onOpen(run.id)}
      className={cn(
        "flex w-full items-start gap-2 rounded-lg border px-2.5 py-2 text-left transition-colors",
        active
          ? "border-border bg-background shadow-sm"
          : "border-transparent hover:border-border/70 hover:bg-background/70"
      )}
    >
      <StateBadge state={run.state} />
      <span className="min-w-0 flex-1">
        <span className="block truncate font-mono text-[10.5px] text-muted-foreground">
          {run.id}
        </span>
        <span className="mt-0.5 block text-[10.5px] text-muted-foreground">
          {formatScannedAt(run.startedAt)} · {formatDuration(run.durationMs)} ·{" "}
          {run.counts.total} 用例
        </span>
      </span>
      {run.detailUnavailable.length > 0 ? (
        <TriangleAlertIcon className="mt-1 size-3.5 shrink-0 text-amber-600" />
      ) : null}
    </button>
  )
}

export function RunPanel({ workspaceId, scope }: RunPanelProps) {
  const [runs, setRuns] = React.useState<RunSummary[]>([])
  const [current, setCurrent] = React.useState<RunRecord | null>(null)
  const [markers, setMarkers] = React.useState("")
  const [keyword, setKeyword] = React.useState("")
  const [profile, setProfile] = React.useState("")
  const [loading, setLoading] = React.useState(true)
  const [starting, setStarting] = React.useState(false)
  const [cancelling, setCancelling] = React.useState(false)
  const [error, setError] = React.useState<string | null>(null)

  const loadHistory = React.useCallback(async () => {
    const next = await listRuns(workspaceId, scope.id, 8)
    setRuns(next)
    return next
  }, [scope.id, workspaceId])

  React.useEffect(() => {
    let alive = true
    setLoading(true)
    void loadHistory()
      .catch((reason: unknown) => {
        if (alive) setError(failureMessage(reason))
      })
      .finally(() => {
        if (alive) setLoading(false)
      })
    return () => {
      alive = false
    }
  }, [loadHistory])

  const running = current?.state === "running"
  const anyRunning = running || runs.some((run) => run.state === "running")

  React.useEffect(() => {
    if (!current || current.state !== "running") return
    let cancelled = false
    const timer = window.setTimeout(() => {
      void getRun(workspaceId, scope.id, current.id)
        .then((next) => {
          if (cancelled || !next) return
          setCurrent(next)
          if (next.state !== "running") {
            setCancelling(false)
            void loadHistory().catch((reason: unknown) => {
              if (!cancelled) setError(failureMessage(reason))
            })
          }
        })
        .catch((reason: unknown) => {
          if (!cancelled) {
            setError(failureMessage(reason))
            setCancelling(false)
          }
        })
    }, 700)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [current, loadHistory, scope.id, workspaceId])

  const start = React.useCallback(async () => {
    if (starting || anyRunning) return
    setStarting(true)
    setError(null)
    try {
      const record = await startRun(workspaceId, scope.id, {
        markers: markers.trim() || null,
        keyword: keyword.trim() || null,
        profile: profile.trim() || null,
      })
      setCurrent(record)
      void loadHistory().catch(() => {})
    } catch (reason) {
      setError(failureMessage(reason))
    } finally {
      setStarting(false)
    }
  }, [
    anyRunning,
    keyword,
    loadHistory,
    markers,
    profile,
    scope.id,
    starting,
    workspaceId,
  ])

  const stop = React.useCallback(async () => {
    if (!current || current.state !== "running" || cancelling) return
    setCancelling(true)
    setError(null)
    try {
      const accepted = await cancelRun(workspaceId, scope.id, current.id)
      if (!accepted) {
        setCancelling(false)
        setError("已无法取消：运行已结束、不存在，或运行进程已失效。")
      }
    } catch (reason) {
      setCancelling(false)
      setError(failureMessage(reason))
    }
  }, [cancelling, current, scope.id, workspaceId])

  const openRun = React.useCallback(
    async (runId: string) => {
      setError(null)
      try {
        const record = await getRun(workspaceId, scope.id, runId)
        if (record) {
          setCurrent(record)
          setProfile(record.profile ?? "")
        }
      } catch (reason) {
        setError(failureMessage(reason))
      }
    },
    [scope.id, workspaceId]
  )

  return (
    <section className="rounded-2xl border border-border/80 bg-background p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="m-0 text-[13px] font-semibold">运行</h3>
        {anyRunning ? (
          <Badge
            variant="outline"
            className="h-[20px] border-blue-500/30 bg-blue-500/10 px-1.5 text-[10px] text-blue-700 dark:text-blue-300"
          >
            活跃运行
          </Badge>
        ) : null}
      </div>
      <p className="m-0 mt-1 text-[11px] leading-relaxed text-muted-foreground">
        运行只会在你点击后启动，执行项目测试代码。宿主让 pytest 读取自己的配置，
        只追加宿主事件插件、缓存重定向、本次 marker/keyword 与目标；默认不传
        testpaths，尊重项目配置。同一作用域同一时间只允许一个运行。
      </p>

      <div className="mt-3 flex flex-wrap items-end gap-2">
        {scope.variants.length > 0 ? (
          <label className="flex min-w-[140px] flex-1 flex-col gap-1 text-[10.5px] text-muted-foreground">
            执行配置
            <select
              value={profile}
              onChange={(event) => setProfile(event.target.value)}
              disabled={anyRunning || starting}
              className="h-8 rounded-md border border-border bg-background px-2 text-xs text-foreground outline-none disabled:opacity-60"
              title="使用 autotest.toml 声明的执行配置变体"
            >
              <option value="">默认</option>
              {scope.variants.map((variant) => (
                <option key={variant.id} value={variant.id}>
                  {variant.id}
                </option>
              ))}
            </select>
          </label>
        ) : null}
        <label className="flex min-w-[150px] flex-1 flex-col gap-1 text-[10.5px] text-muted-foreground">
          marker（-m）
          <Input
            value={markers}
            onChange={(event) => setMarkers(event.target.value)}
            placeholder="例如 smoke and not slow"
            disabled={anyRunning || starting}
            className="h-8 text-xs"
          />
        </label>
        <label className="flex min-w-[150px] flex-1 flex-col gap-1 text-[10.5px] text-muted-foreground">
          keyword（-k）
          <Input
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
            placeholder="例如 login"
            disabled={anyRunning || starting}
            className="h-8 text-xs"
          />
        </label>
        <Button
          size="sm"
          onClick={() => void start()}
          disabled={starting || anyRunning}
          title="开始运行整个作用域；会执行项目测试代码"
        >
          {starting ? (
            <LoaderCircleIcon className="animate-spin" />
          ) : (
            <PlayIcon />
          )}
          {starting ? "启动中…" : "运行作用域"}
        </Button>
        {running ? (
          <Button
            size="sm"
            variant="outline"
            onClick={() => void stop()}
            disabled={cancelling}
            title="终止该运行及其子进程"
          >
            {cancelling ? (
              <LoaderCircleIcon className="animate-spin" />
            ) : (
              <SquareIcon />
            )}
            {cancelling ? "停止中…" : "停止"}
          </Button>
        ) : null}
      </div>
      {error ? (
        <p className="m-0 mt-2 rounded-md border border-destructive/30 bg-destructive/10 px-2.5 py-2 text-[11px] text-destructive">
          {error}
        </p>
      ) : null}
      {current ? <RunDetail run={current} /> : null}

      <div className="mt-3 border-t border-border/60 pt-2.5">
        <div className="flex items-center justify-between">
          <span className="text-[10.5px] font-medium text-muted-foreground">
            最近运行
          </span>
          {loading ? (
            <LoaderCircleIcon className="size-3.5 animate-spin text-muted-foreground" />
          ) : null}
        </div>
        <div className="mt-1.5 flex flex-col gap-1">
          {runs.length === 0 && !loading ? (
            <div className="text-[10.5px] text-muted-foreground">
              还没有运行记录。
            </div>
          ) : (
            runs.map((run) => (
              <HistoryRow
                key={run.id}
                run={run}
                active={run.id === current?.id}
                onOpen={(runId) => void openRun(runId)}
              />
            ))
          )}
        </div>
      </div>
    </section>
  )
}
