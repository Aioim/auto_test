/**
 * 数据通道未就绪时的整页状态。
 *
 * 三种情况分开说：没有项目（空状态，给「打开项目」）、没有通道（浏览器预览 /
 * sidecar 断开）、加载失败（保留原因与重试）。三类都用同一个错误码表示，
 * 曾是「数据通道不可用 + 尚未配置项目」同时出现的根源。
 */

import { useEffect, useState, type ReactNode } from "react"

import {
  AlertTriangleIcon,
  FolderOpenIcon,
  LoaderCircleIcon,
  RefreshCwIcon,
  Settings2Icon,
  WrenchIcon,
} from "lucide-react"

import { Button } from "@/components/ui/button"

import type { ToolchainRepair } from "../client"
import type { BuildInfo, WorkspaceState } from "../types"

export type WorkspaceStatusProps = {
  state: WorkspaceState
  onRetry: () => void
  /** 空状态的主入口：打开「添加项目」对话框。 */
  onOpenProject?: () => void
  /** 失败后跳到「项目配置」页（解释器与体检都在那里）。 */
  onOpenProjectConfig?: () => void
  /**
   * 「修复运行环境」：调用 `project.python.repair`。
   * `install=true` 才会把 pytest 装进选中的解释器。
   */
  onRepairToolchain?: (install: boolean) => Promise<ToolchainRepair | null>
}

const KIND_LABELS: Record<string, string> = {
  data: "测试数据基线",
  dataMeta: "测试数据基线",
  cases: "用例索引",
  junit: "运行结果",
  git: "Git 状态",
  runs: "运行记录",
}

function Skeleton() {
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3 p-6" aria-busy="true">
      <div className="h-7 w-40 animate-pulse rounded bg-muted" />
      <div className="grid min-h-0 flex-1 grid-cols-[240px_1fr_320px] gap-3">
        <div className="space-y-2 rounded-md border border-border bg-background p-3">
          {Array.from({ length: 8 }).map((_, index) => (
            <div
              key={index}
              className="h-4 animate-pulse rounded bg-muted"
              style={{ width: `${55 + (index % 4) * 10}%` }}
            />
          ))}
        </div>
        <div className="space-y-2 rounded-md border border-border bg-background p-3">
          {Array.from({ length: 10 }).map((_, index) => (
            <div key={index} className="h-5 animate-pulse rounded bg-muted" />
          ))}
        </div>
        <div className="space-y-2 rounded-md border border-border bg-background p-3">
          {Array.from({ length: 5 }).map((_, index) => (
            <div key={index} className="h-16 animate-pulse rounded bg-muted" />
          ))}
        </div>
      </div>
    </div>
  )
}

type StatusCardProps = {
  tone: "empty" | "alert"
  title: string
  message: string
  detail?: string | null
  meta?: string | null
  footnote?: string | null
  actions: ReactNode
}

function StatusCard({
  tone,
  title,
  message,
  detail,
  meta,
  footnote,
  actions,
}: StatusCardProps) {
  const Icon = tone === "empty" ? FolderOpenIcon : AlertTriangleIcon
  return (
    <div className="flex min-h-0 flex-1 items-center justify-center p-6">
      <div className="w-full max-w-[600px] rounded-lg border border-border bg-background p-5 shadow-sm">
        <div className="flex items-start gap-3">
          <Icon
            className={
              tone === "empty"
                ? "mt-0.5 size-5 shrink-0 text-muted-foreground"
                : "mt-0.5 size-5 shrink-0 text-destructive"
            }
            aria-hidden="true"
          />
          <div className="min-w-0 flex-1">
            <h2 className="m-0 text-base font-semibold">{title}</h2>
            <p className="mt-1 mb-0 text-sm text-muted-foreground">{message}</p>
            {detail ? (
              <p className="mt-1 mb-0 break-words whitespace-pre-wrap text-xs text-muted-foreground/70">
                {detail}
              </p>
            ) : null}
            {meta ? (
              <p className="mt-1 mb-0 font-mono text-[11px] text-muted-foreground/60">
                {meta}
              </p>
            ) : null}
          </div>
        </div>
        <div className="mt-4 flex items-end justify-between gap-3">
          <p className="m-0 min-w-0 flex-1 text-[11px] text-muted-foreground/60">
            {footnote ?? ""}
          </p>
          <div className="flex min-w-0 flex-wrap items-center justify-end gap-2">
            {actions}
          </div>
        </div>
      </div>
    </div>
  )
}

function elapsedSeconds(build: BuildInfo, now: number): number | null {
  if (build.state !== "running" || !build.startedAt) return null
  const started = Date.parse(build.startedAt)
  if (Number.isNaN(started)) return null
  return Math.max(0, Math.round((now - started) / 1000))
}

function activeBuild(builds: WorkspaceState["builds"]): BuildInfo | null {
  const list = Object.values(builds)
  return (
    list.find((build) => build.state === "running") ??
    list.find((build) => build.state === "queued") ??
    null
  )
}

export function WorkspaceStatus({
  state,
  onRetry,
  onOpenProject,
  onOpenProjectConfig,
  onRepairToolchain,
}: WorkspaceStatusProps) {
  const building =
    state.phase === "idle" ||
    state.phase === "connecting" ||
    state.phase === "building"
  const [now, setNow] = useState(() => Date.now())
  const [repair, setRepair] = useState<{
    busy: boolean
    canInstall: boolean
    message: string | null
  }>({ busy: false, canInstall: false, message: null })

  useEffect(() => {
    if (!building) return
    const timer = window.setInterval(() => setNow(Date.now()), 1_000)
    return () => window.clearInterval(timer)
  }, [building])

  if (state.phase === "idle" || state.phase === "connecting") {
    return <Skeleton />
  }

  if (state.phase === "building") {
    const build = activeBuild(state.builds)
    const label = build ? (KIND_LABELS[build.kinds[0]] ?? build.domain) : "数据基线"
    const elapsed = build ? elapsedSeconds(build, now) : null
    const attempt = build && build.attempt > 1 ? `第 ${build.attempt} 次尝试` : null
    const detail = [
      build?.state === "queued" ? "排队中" : null,
      elapsed !== null ? `已 ${elapsed}s` : null,
      attempt,
    ]
      .filter(Boolean)
      .join(" · ")
    return (
      <div className="flex min-h-0 flex-1 items-center justify-center">
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <LoaderCircleIcon className="size-4 animate-spin" aria-hidden="true" />
          正在建立{label}…
          {detail ? <span className="font-mono text-xs opacity-70">{detail}</span> : null}
        </div>
      </div>
    )
  }

  // 没有项目不是错误：通道正常，只是还没选目录。给「打开项目」而不是「重试」。
  if (state.phase === "unconfigured") {
    // 上次的项目目录可能已经不在：那是真实失败（stage 不是 resolve），
    // 不能假装用户从没选过项目。
    const stale = state.error && state.error.stage !== "resolve" ? state.error : null
    return (
      <StatusCard
        tone="empty"
        title="还没有打开项目"
        message={
          stale
            ? `上次打开的项目不可用：${stale.message}`
            : "选一个目录作为项目根，并在同一张表单里声明用例、测试数据与代码仓库在哪里。"
        }
        detail={
          stale
            ? (stale.detail ?? null)
            : "引擎与根也可以稍后在「项目配置」页修改；保存后会生成 .autotest/autotest.project.yaml。"
        }
        actions={
          <>
            {onOpenProject ? (
              <Button type="button" size="sm" onClick={onOpenProject}>
                <FolderOpenIcon className="size-3.5" aria-hidden="true" />
                添加项目
              </Button>
            ) : null}
            <Button type="button" size="sm" variant="outline" onClick={onRetry}>
              <RefreshCwIcon className="size-3.5" aria-hidden="true" />
              重试
            </Button>
          </>
        }
      />
    )
  }

  const failure = state.error
  const unavailable = state.phase === "unavailable"
  const toolchain = failure?.code === "E_TOOLCHAIN"
  const title = unavailable
    ? "数据通道不可用"
    : toolchain
      ? "运行环境不完整"
      : "数据加载失败"
  const message = failure?.message ?? (unavailable ? "没有可用的数据提供者" : "未知错误")
  const meta = failure
    ? `${failure.code} · stage=${failure.stage}${failure.kind ? ` · ${failure.kind}` : ""}`
    : null
  const detail = toolchain
    ? [
        failure?.python ? `解释器：${failure.python}` : null,
        failure?.hint,
        repair.message,
      ]
        .filter(Boolean)
        .join("\n")
    : failure?.detail ?? null

  const runRepair = async (install: boolean) => {
    if (!onRepairToolchain || repair.busy) return
    setRepair({ busy: true, canInstall: false, message: null })
    try {
      const result = await onRepairToolchain(install)
      if (!result) {
        setRepair({ busy: false, canInstall: false, message: null })
        return
      }
      setRepair({
        busy: false,
        canInstall: !result.ok && result.canInstall,
        message: result.hint ? `${result.message} · ${result.hint}` : result.message,
      })
    } catch (reason) {
      setRepair({
        busy: false,
        canInstall: false,
        message: reason instanceof Error ? reason.message : "修复失败",
      })
    }
  }

  return (
    <StatusCard
      tone="alert"
      title={title}
      message={message}
      detail={detail || null}
      meta={meta}
      footnote={
        state.phase === "error"
          ? toolchain
            ? "修复只改项目配置里的解释器选择；「安装 pytest」才会联网安装依赖。"
            : "分析在读取时由引擎完成；失败会保留上次成功的数据。"
          : null
      }
      actions={
        <>
          {toolchain && onRepairToolchain ? (
            <Button
              type="button"
              size="sm"
              onClick={() => void runRepair(false)}
              disabled={repair.busy}
            >
              {repair.busy ? (
                <LoaderCircleIcon className="size-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <WrenchIcon className="size-3.5" aria-hidden="true" />
              )}
              {repair.busy ? "修复中…" : "修复运行环境"}
            </Button>
          ) : null}
          {toolchain && repair.canInstall ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => void runRepair(true)}
              disabled={repair.busy}
            >
              安装/升级 pytest
            </Button>
          ) : null}
          {toolchain && onOpenProjectConfig ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={onOpenProjectConfig}
            >
              <Settings2Icon className="size-3.5" aria-hidden="true" />
              去项目配置
            </Button>
          ) : null}
          <Button type="button" size="sm" variant="outline" onClick={onRetry}>
            <RefreshCwIcon className="size-3.5" aria-hidden="true" />
            重试
          </Button>
        </>
      }
    />
  )
}
