/**
 * 测试数据页头：标题 + 工具栏（搜索 / 筛选）+ 新增。
 *
 * Git 分支 / 未提交计数与“索引快照”已经搬到左侧导航底部（`AppSidebar` 的
 * “仓库”分组）：它们描述仓库与索引现状，不是本页操作。
 * 来源环境（全部 / beta / alpha / prod）切换已从页头去掉：本页固定展示全部
 * 来源，环境不再作为页头上的范围控件。
 */

import type { ReactNode } from "react"
import { ChevronDownIcon, GitCommitIcon } from "lucide-react"

import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { cn } from "cn"
import { useProjectProfile } from "@/features/editing/use-project-profile"
import { readonlyReason } from "@/lib/engine-profile"
import { GIT_REPO, activeDataRootPath, formatGitDate } from "../../git/lib/git-assets"
import { SOURCE_LABEL, sourceOf } from "../data/data-sources"
import type { DataSourceFilter } from "../types"

function Fact({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-3 text-xs">
      <span className="shrink-0 text-muted-foreground/70">{label}</span>
      <span className="min-w-0 truncate text-right font-medium text-foreground/90">
        {value}
      </span>
    </div>
  )
}

export type DataPageHeadProps = {
  /** 工具栏：搜索、环境、筛选、排序，直接排在同一行的右侧。 */
  children?: ReactNode
}

export function DataPageHead({ children }: DataPageHeadProps) {
  const { profile } = useProjectProfile()
  const note = readonlyReason(profile)
  return (
    <div className="flex min-h-[46px] flex-none flex-wrap items-center gap-x-3 gap-y-1 border-b border-border bg-background px-3.5 py-2">
      <h1 className="m-0 shrink-0 text-base leading-tight font-semibold tracking-tight">
        测试数据
      </h1>

      {children}

      {note ? (
        <span
          className="ml-auto shrink-0 rounded border border-border/70 bg-muted/40 px-1.5 py-0.5 text-[10px] text-muted-foreground"
          title={note}
        >
          只读
        </span>
      ) : null}
    </div>
  )
}

export type DataSnapshotChipProps = {
  env: DataSourceFilter
  fileCount: number
  groupCount: number
  rowCount: number
  /** 左侧导航里撑满宽度、弹层向右展开。 */
  compact?: boolean
  /** 正在重新加载：chip 文案切成「更新中」。 */
  refreshing?: boolean
  /** 快照超过一小时未更新：只做提示，不阻塞。 */
  stale?: boolean
}

/** 索引快照 chip：范围与来源。侧栏“仓库”分组使用。 */
export function DataSnapshotChip({
  env,
  fileCount,
  groupCount,
  rowCount,
  compact = false,
  refreshing = false,
  stale = false,
}: DataSnapshotChipProps) {
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          className={cn(
            "inline-flex h-[30px] shrink-0 items-center gap-1.5 rounded-md border border-border bg-background px-2 font-mono text-xs whitespace-nowrap text-foreground/80 shadow-xs transition-colors hover:bg-muted",
            compact && "w-full min-w-0 gap-1 px-1.5"
          )}
          title="索引来源与范围"
        >
          <GitCommitIcon
            className="size-3.5 shrink-0 text-muted-foreground"
            aria-hidden="true"
          />
          <span className="min-w-0 truncate">
            {refreshing
              ? "更新中…"
              : `索引快照 · ${fileCount} 文件 / ${groupCount} 组`}
          </span>
          {!refreshing && stale ? (
            <span
              className="size-1.5 shrink-0 rounded-full bg-warning"
              aria-label="快照可能已过期"
            />
          ) : null}
          <ChevronDownIcon
            className="ml-auto size-3 shrink-0 text-muted-foreground/60"
            aria-hidden="true"
          />
        </button>
      </PopoverTrigger>
      <PopoverContent align={compact ? "start" : "end"} className="w-[340px] p-0">
        <div className="space-y-1.5 px-3 pt-3 pb-2">
          <Fact label="数据组 / 参数" value={`${groupCount} / ${rowCount}`} />
          <Fact label="文件" value={`${fileCount} 个 YAML`} />
          <Fact
            label="来源"
            value={
              env === "all"
                ? "全部来源（只读聚合）"
                : `${SOURCE_LABEL[env]} · ${sourceOf(env).name}`
            }
          />
          <Fact
            label="Git 快照"
            value={
              GIT_REPO.available
                ? formatGitDate(GIT_REPO.generatedAt)
                : "Git 不可用"
            }
          />
          <Fact label="索引来源" value="workspace.get(data) · v2 投影" />
        </div>
        <div className="border-t border-border px-3 py-2">
          <p className="m-0 text-[11px] leading-relaxed text-muted-foreground/60">
            索引与{" "}
            <code className="cat-mono text-[10px] text-foreground/70">
              {activeDataRootPath()}
            </code>{" "}
            下的 YAML 由 sidecar 实时对齐；编辑只写当前文件（停顿后自动保存），
            不提交 Git。
          </p>
        </div>
      </PopoverContent>
    </Popover>
  )
}
