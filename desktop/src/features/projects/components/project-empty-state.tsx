/**
 * 项目配置页的整页状态：加载中 / 没有项目 / 没有 sidecar 通道 / 读取失败。
 *
 * 这四种情况必须分开：把「浏览器预览没有通道」显示成「还没有打开项目」，
 * 会让用户以为配置丢了；把「读取失败」显示成空状态，会让用户去重新选目录。
 */

import {
  AlertTriangleIcon,
  FolderOpenIcon,
  LoaderCircleIcon,
  MonitorXIcon,
  RefreshCwIcon,
} from "lucide-react"

import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"

export type ProjectPageSkeletonProps = {
  label?: string
}

/** 首屏骨架：保持与真实卡片相同的宽度与节奏，避免加载完成时跳动。 */
export function ProjectPageSkeleton({ label = "正在读取项目配置…" }: ProjectPageSkeletonProps) {
  return (
    <div className="w-full min-w-0 space-y-3 px-3.5 py-4" aria-busy="true">
      <div className="flex items-center gap-2 text-xs text-muted-foreground">
        <LoaderCircleIcon className="size-3.5 animate-spin" aria-hidden="true" />
        {label}
      </div>
      <div className="space-y-2 rounded-xl border border-border bg-background p-4">
        <Skeleton className="h-4 w-40" />
        <Skeleton className="h-6 w-3/4" />
        <Skeleton className="h-3 w-1/2" />
      </div>
      <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_minmax(300px,360px)]">
        <div className="space-y-3">
          <div className="space-y-2 rounded-xl border border-border bg-background p-4">
            <Skeleton className="h-4 w-24" />
            <Skeleton className="h-3 w-full" />
            <Skeleton className="h-3 w-5/6" />
          </div>
          <div className="space-y-2 rounded-xl border border-border bg-background p-4">
            <Skeleton className="h-4 w-28" />
            <Skeleton className="h-3 w-full" />
            <Skeleton className="h-3 w-4/5" />
          </div>
        </div>
        <div className="space-y-2 rounded-xl border border-border bg-background p-4">
          <Skeleton className="h-4 w-20" />
          <Skeleton className="h-3 w-full" />
          <Skeleton className="h-8 w-full" />
        </div>
      </div>
    </div>
  )
}

export type ProjectEmptyTone = "empty" | "unsupported" | "failed"

export type ProjectEmptyStateProps = {
  tone: ProjectEmptyTone
  /** 失败原因（tone=failed 时使用）。 */
  message?: string | null
  detail?: string | null
  /** 空状态主入口。 */
  onOpenProject?: () => void
  /** 失败 / 无通道时的重试。 */
  onRetry?: () => void
}

const CONTENT: Record<ProjectEmptyTone, { title: string; message: string; detail: string }> = {
  empty: {
    title: "还没有打开项目",
    message:
      "项目配置（引擎 + 根）保存在应用数据目录，项目里的 .autotest/autotest.project.yaml 由它生成。",
    detail:
      "打开一个目录即可开始：还没配置过的项目会先以只读方式打开，在「项目配置」卡里填引擎与根后保存即可生成。",
  },
  unsupported: {
    title: "数据通道不可用",
    message: "当前是浏览器预览，没有 sidecar 进程，读不到项目配置与最近项目。",
    detail: "用 npm run tauri:dev 启动桌面端；浏览器里只用于调样式，不会伪造项目数据。",
  },
  failed: {
    title: "读取项目配置失败",
    message: "sidecar 没有返回当前项目。",
    detail: "",
  },
}

/**
 * 状态卡本体（不负责居中）。
 *
 * 拆出来是为了「没有项目」时能在同一列里再放一张最近项目卡：外层居中交给
 * 调用方，卡片本身不写 `min-h-full`，否则会被拉伸成整页高。
 */
export function ProjectEmptyPanel({
  tone,
  message,
  detail,
  onOpenProject,
  onRetry,
}: ProjectEmptyStateProps) {
  const content = CONTENT[tone]
  const Icon =
    tone === "empty" ? FolderOpenIcon : tone === "unsupported" ? MonitorXIcon : AlertTriangleIcon
  const iconClass =
    tone === "empty"
      ? "mt-0.5 size-5 shrink-0 text-muted-foreground"
      : tone === "unsupported"
        ? "mt-0.5 size-5 shrink-0 text-warning"
        : "mt-0.5 size-5 shrink-0 text-destructive"

  return (
    <div className="w-full rounded-xl border border-border bg-background p-5 shadow-xs">
      <div className="flex items-start gap-3">
        <Icon className={iconClass} aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <h2 className="m-0 text-[15px] leading-tight font-semibold text-foreground">
            {content.title}
          </h2>
          <p className="mt-1 mb-0 text-[12px] leading-relaxed text-muted-foreground">
            {tone === "failed" ? (message ?? content.message) : content.message}
          </p>
          {(tone === "failed" ? detail : content.detail) ? (
            <p className="mt-1 mb-0 text-[11px] leading-relaxed text-muted-foreground/70">
              {tone === "failed" ? detail : content.detail}
            </p>
          ) : null}
        </div>
      </div>
      <div className="mt-4 flex items-center justify-end gap-2">
        {tone === "empty" && onOpenProject ? (
          <Button type="button" size="sm" onClick={onOpenProject}>
            <FolderOpenIcon className="size-3.5" aria-hidden="true" />
            添加项目…
          </Button>
        ) : null}
        {/* 没有通道时重试必然再失败：`hasWorkspaceChannel` 是运行环境的静态事实，
            只有换成桌面端才可能变，所以那个状态不给重试按钮。 */}
        {tone === "failed" && onRetry ? (
          <Button type="button" size="sm" variant="outline" onClick={onRetry}>
            <RefreshCwIcon className="size-3.5" aria-hidden="true" />
            重试
          </Button>
        ) : null}
      </div>
    </div>
  )
}

/** 整页居中的状态（加载失败 / 无通道时使用）。 */
export function ProjectEmptyState(props: ProjectEmptyStateProps) {
  return (
    <div className="flex min-h-full w-full items-center justify-center p-4">
      <div className="w-full max-w-[520px]">
        <ProjectEmptyPanel {...props} />
      </div>
    </div>
  )
}
