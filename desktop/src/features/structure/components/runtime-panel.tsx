/**
 * Component runtime resolution for V5.
 *
 * Runtime selection is machine-local and lives in the workspace runtime.json;
 * it never changes framework configuration or project files.
 */

import * as React from "react"
import { toast } from "sonner"
import {
  CheckCircle2Icon,
  CpuIcon,
  FolderOpenIcon,
  LoaderCircleIcon,
  RotateCcwIcon,
  TriangleAlertIcon,
  WrenchIcon,
} from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { cn } from "cn"

import { pickFile } from "@/lib/pick-directory"

import {
  cancelRuntimeBootstrap,
  detectRuntime,
  getRuntimeBootstrapJob,
  onRuntimeBootstrapEvent,
  selectRuntime,
  startRuntimeBootstrap,
  type Component,
  type RuntimeBootstrapJob,
  type RuntimeReport,
  type RuntimeState,
} from "../client"

export type RuntimePanelProps = {
  workspaceId: string
  component: Component
}

function failureMessage(reason: unknown): string {
  if (reason instanceof Error) return reason.message
  if (typeof reason === "string") return reason
  return "运行时操作失败"
}

function stateLabel(state: RuntimeState): string {
  switch (state) {
    case "ready":
      return "可用"
    case "missing":
      return "缺少运行时"
    case "explicit-invalid":
      return "显式运行时无效"
    case "project-incompatible":
      return "项目运行时不可用"
  }
}

function stateTone(state: RuntimeState): string {
  switch (state) {
    case "ready":
      return "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
    case "explicit-invalid":
    case "project-incompatible":
      return "border-red-500/30 bg-red-500/10 text-red-700 dark:text-red-300"
    default:
      return "border-zinc-500/30 bg-zinc-500/10 text-zinc-600 dark:text-zinc-300"
  }
}

export function RuntimePanel({ workspaceId, component }: RuntimePanelProps) {
  const applicable =
    component.languages.includes("Python") ||
    component.testScopes.some((scope) => scope.runner === "pytest")
  const configRoot =
    component.testScopes.find((scope) => scope.runner === "pytest")?.root ??
    component.path

  const [report, setReport] = React.useState<RuntimeReport | null>(null)
  const [loading, setLoading] = React.useState(applicable)
  const [busy, setBusy] = React.useState(false)
  const [error, setError] = React.useState<string | null>(null)
  const [job, setJob] = React.useState<RuntimeBootstrapJob | null>(null)

  const bootstrapping =
    job !== null && (job.state === "queued" || job.state === "running")
  const jobId = job?.id ?? null

  const load = React.useCallback(async () => {
    if (!applicable) return
    setLoading(true)
    setError(null)
    try {
      const next = await detectRuntime(workspaceId, component.id, configRoot)
      setReport(next)
    } catch (reason) {
      setError(failureMessage(reason))
    } finally {
      setLoading(false)
    }
  }, [applicable, component.id, configRoot, workspaceId])

  React.useEffect(() => {
    if (!applicable) {
      setLoading(false)
      return
    }
    let alive = true
    void detectRuntime(workspaceId, component.id, configRoot)
      .then((next) => {
        if (alive) setReport(next)
      })
      .catch((reason: unknown) => {
        if (alive) setError(failureMessage(reason))
      })
      .finally(() => {
        if (alive) setLoading(false)
      })
    return () => {
      alive = false
    }
  }, [applicable, component.id, configRoot, workspaceId])

  const choose = React.useCallback(async () => {
    if (busy) return
    const selected = await pickFile({
      title: "选择 Python 解释器",
      defaultPath: report?.selected?.path ?? undefined,
    })
    if (!selected) return
    setBusy(true)
    setError(null)
    try {
      const next = await selectRuntime(
        workspaceId,
        component.id,
        "python",
        selected,
        configRoot
      )
      setReport(next)
    } catch (reason) {
      setError(failureMessage(reason))
    } finally {
      setBusy(false)
    }
  }, [busy, component.id, configRoot, report?.selected?.path, workspaceId])

  const clear = React.useCallback(async () => {
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      const next = await selectRuntime(
        workspaceId,
        component.id,
        "python",
        null,
        configRoot
      )
      setReport(next)
    } catch (reason) {
      setError(failureMessage(reason))
    } finally {
      setBusy(false)
    }
  }, [busy, component.id, configRoot, workspaceId])

  const handleJobUpdate = React.useCallback(
    (next: RuntimeBootstrapJob) => {
      setJob(next)
      if (next.state === "queued" || next.state === "running") return
      if (next.state === "done") {
        if (next.report) setReport(next.report)
        toast.success(next.message || "运行环境已就绪")
        void load()
      } else if (next.state === "failed" || next.state === "timed-out") {
        const message =
          next.error?.message ?? next.message ?? "环境初始化失败"
        setError(message)
        toast.error(message)
      } else if (next.state === "canceled") {
        toast.info("环境初始化已取消")
      }
    },
    [load]
  )

  const bootstrap = React.useCallback(async () => {
    if (busy || loading || bootstrapping) return
    setError(null)
    try {
      const next = await startRuntimeBootstrap(
        workspaceId,
        component.id,
        {},
        configRoot
      )
      setJob(next)
      toast.info("已开始初始化 Python 运行环境")
    } catch (reason) {
      setError(failureMessage(reason))
    }
  }, [bootstrapping, busy, component.id, configRoot, loading, workspaceId])

  const cancelBootstrap = React.useCallback(async () => {
    if (!job || !bootstrapping) return
    try {
      const accepted = await cancelRuntimeBootstrap(job.id)
      if (!accepted) {
        setError("环境初始化已结束或无法取消。")
      }
    } catch (reason) {
      setError(failureMessage(reason))
    }
  }, [bootstrapping, job])

  React.useEffect(() => {
    if (!jobId || !bootstrapping) return
    const id = jobId
    let disposed = false
    const unlisteners: Array<() => void> = []
    const handle = (next: RuntimeBootstrapJob) => {
      if (disposed || next.id !== id) return
      handleJobUpdate(next)
    }
    void onRuntimeBootstrapEvent("runtime.bootstrap.progress", handle).then(
      (unlisten) => {
        if (disposed) unlisten()
        else unlisteners.push(unlisten)
      }
    )
    void onRuntimeBootstrapEvent("runtime.bootstrap.done", handle).then(
      (unlisten) => {
        if (disposed) unlisten()
        else unlisteners.push(unlisten)
      }
    )
    const timer = window.setInterval(() => {
      void getRuntimeBootstrapJob(id)
        .then((next) => {
          if (!disposed && next) handleJobUpdate(next)
        })
        .catch(() => {})
    }, 600)
    return () => {
      disposed = true
      window.clearInterval(timer)
      for (const unlisten of unlisteners) unlisten()
    }
  }, [bootstrapping, handleJobUpdate, jobId])

  if (!applicable) return null

  const explicit =
    report?.state === "explicit-invalid" ||
    report?.selected?.kind === "explicit" ||
    report?.candidates.some((candidate) => candidate.kind === "explicit")

  return (
    <section className="rounded-2xl border border-border/80 bg-background p-4">
      <div className="flex flex-wrap items-center gap-2">
        <CpuIcon className="size-4 text-muted-foreground" />
        <h3 className="m-0 text-[13px] font-semibold">Python 运行时</h3>
        {report ? (
          <Badge
            variant="outline"
            className={cn(
              "h-[20px] border px-1.5 text-[10px]",
              stateTone(report.state)
            )}
          >
            {stateLabel(report.state)}
          </Badge>
        ) : null}
        {loading ? (
          <LoaderCircleIcon className="size-3.5 animate-spin text-muted-foreground" />
        ) : null}
        <div className="ml-auto flex flex-wrap items-center gap-1.5">
          <Button
            size="xs"
            variant={
              report && report.state !== "ready" ? "default" : "outline"
            }
            onClick={() => void bootstrap()}
            disabled={busy || loading || bootstrapping}
            title="在 envRoot/.venv 创建或修复虚拟环境，并安装 pytest 与 requirements.txt 依赖"
          >
            {bootstrapping ? (
              <LoaderCircleIcon className="animate-spin" />
            ) : (
              <WrenchIcon />
            )}
            {bootstrapping ? "初始化中…" : "初始化/修复环境"}
          </Button>
          <Button
            size="xs"
            variant="outline"
            onClick={() => void choose()}
            disabled={busy || loading || bootstrapping}
            title="显式选择一个 Python 解释器；读取/写入机器本地运行时选择，不改项目配置"
          >
            <FolderOpenIcon />
            选择解释器
          </Button>
          {explicit ? (
            <Button
              size="xs"
              variant="ghost"
              onClick={() => void clear()}
              disabled={busy || loading || bootstrapping}
              title="清除显式选择，重新按项目 venv / 全局运行时解析"
            >
              <RotateCcwIcon />
              恢复项目发现
            </Button>
          ) : null}
          <Button
            size="xs"
            variant="ghost"
            onClick={() => void load()}
            disabled={busy || loading || bootstrapping}
            title="重新探测运行时（不会自动安装依赖）"
          >
            <RotateCcwIcon />
            重新探测
          </Button>
        </div>
      </div>
      <p className="m-0 mt-1 text-[11px] leading-relaxed text-muted-foreground">
        解析顺序：显式选择 → 从测试作用域配置根向上到 envRoot 的项目 venv →
        全局运行时。项目 venv 存在但缺依赖时失败关闭，不静默改用全局解释器；
        需要 {report?.requirement ?? "Python >= 3.11, pytest >= 7.0"}。
      </p>
      <div className="mt-1 text-[10.5px] text-muted-foreground">
        配置根：{configRoot === "." ? "工作区根" : configRoot} · envRoot：
        {report?.envRoot ?? "—"}
      </div>
      {error ? (
        <p className="m-0 mt-2 rounded-md border border-destructive/30 bg-destructive/10 px-2.5 py-2 text-[11px] text-destructive">
          {error}
        </p>
      ) : null}
      {report?.message ? (
        <p className="m-0 mt-2 rounded-md border border-amber-500/30 bg-amber-500/10 px-2.5 py-2 text-[11px] leading-relaxed text-amber-800 dark:text-amber-200">
          {report.message}
        </p>
      ) : null}
      {report && report.state !== "ready" && !bootstrapping ? (
        <div className="mt-2 flex flex-wrap items-center gap-2 rounded-md border border-border/80 bg-muted/40 px-2.5 py-2 text-[11px] leading-relaxed">
          <span className="min-w-0 flex-1 text-muted-foreground">
            运行时未就绪：可在 {report.envRoot}/.venv 创建虚拟环境，并安装
            pytest 与 requirements.txt 依赖。
          </span>
          <Button
            size="xs"
            variant="outline"
            onClick={() => void bootstrap()}
            disabled={busy || loading || bootstrapping}
          >
            <WrenchIcon />
            初始化/修复环境
          </Button>
        </div>
      ) : null}
      {job ? (
        <div className="mt-2 rounded-lg border border-border/80 bg-muted/30 px-2.5 py-2 text-[11px]">
          <div className="flex flex-wrap items-center gap-2">
            {bootstrapping ? (
              <LoaderCircleIcon className="size-3.5 shrink-0 animate-spin text-muted-foreground" />
            ) : job.state === "done" ? (
              <CheckCircle2Icon className="size-3.5 shrink-0 text-emerald-600" />
            ) : (
              <TriangleAlertIcon className="size-3.5 shrink-0 text-amber-600" />
            )}
            <span className="font-medium text-foreground">{job.message}</span>
            <span className="text-[10.5px] text-muted-foreground">
              {job.phase}
              {job.percent !== undefined && job.percent !== null
                ? ` · ${job.percent}%`
                : ""}
            </span>
            {bootstrapping ? (
              <Button
                size="xs"
                variant="ghost"
                className="ml-auto"
                onClick={() => void cancelBootstrap()}
              >
                取消初始化
              </Button>
            ) : null}
          </div>
          {bootstrapping ? (
            <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-border">
              <div
                className="h-full rounded-full bg-foreground transition-all"
                style={{ width: `${job.percent ?? 8}%` }}
              />
            </div>
          ) : null}
          {job.logs.length > 0 ? (
            <details className="mt-1.5" open={bootstrapping}>
              <summary className="cursor-pointer text-[10.5px] text-muted-foreground">
                日志（{job.logs.length}）
              </summary>
              <pre className="m-0 mt-1 max-h-40 overflow-auto whitespace-pre-wrap break-all rounded bg-background/70 p-2 font-mono text-[10px] text-muted-foreground">
                {job.logs.join("\n")}
              </pre>
            </details>
          ) : null}
        </div>
      ) : null}
      {report?.selected ? (
        <div className="mt-2 rounded-lg bg-muted/40 px-2.5 py-2 text-[11px] leading-relaxed">
          <div className="flex items-center gap-1.5">
            <CheckCircle2Icon className="size-3.5 text-emerald-600" />
            <span className="font-medium text-foreground">
              {report.selected.source}
            </span>
            <span className="text-muted-foreground">
              Python {report.selected.pythonVersion ?? "?"} · pytest{" "}
              {report.selected.pytestVersion ?? "?"}
            </span>
          </div>
          <div className="mt-1 break-all font-mono text-[10.5px] text-muted-foreground">
            {report.selected.path}
          </div>
        </div>
      ) : null}
      {report && report.candidates.length > 0 ? (
        <details className="mt-2">
          <summary className="cursor-pointer text-[10.5px] text-muted-foreground">
            候选（{report.candidates.length}）
          </summary>
          <div className="mt-1.5 flex flex-col gap-1">
            {report.candidates.map((candidate) => (
              <div
                key={`${candidate.kind}:${candidate.path}`}
                className="rounded-md bg-muted/30 px-2 py-1.5 text-[10.5px] leading-relaxed"
              >
                <div className="flex items-start gap-1.5">
                  {candidate.usable ? (
                    <CheckCircle2Icon className="mt-0.5 size-3 shrink-0 text-emerald-600" />
                  ) : (
                    <TriangleAlertIcon className="mt-0.5 size-3 shrink-0 text-amber-600" />
                  )}
                  <div className="min-w-0 flex-1">
                    <div className="break-all font-mono text-muted-foreground">
                      {candidate.path}
                    </div>
                    <div className="text-muted-foreground">
                      {candidate.source} · Python{" "}
                      {candidate.pythonVersion ?? "?"} · pytest{" "}
                      {candidate.pytestVersion ?? "?"}
                      {candidate.reason ? ` · ${candidate.reason}` : ""}
                    </div>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </details>
      ) : null}
    </section>
  )
}
