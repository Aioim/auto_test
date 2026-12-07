/**
 * 测试数据页头：标题 + 工具栏（搜索 / 环境 / 筛选 / 排序）+ 新增。
 *
 * Git 分支 / 未提交计数与“索引快照”已经搬到左侧导航底部（`AppSidebar` 的
 * “仓库”分组）：它们描述仓库与索引现状，不是本页操作。
 * 环境（全部 / beta / alpha / prod）是数据页特有的范围控制，作为 `DataEnvSwitch`
 * 紧跟在工具栏搜索框右侧，与搜索同排；不混进结果集筛选（`筛选` 弹层）。
 */

import type { ReactNode } from "react"
import { ChevronDownIcon, GitCommitIcon } from "lucide-react"

import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { cn } from "cn"
import { GIT_REPO, formatGitDate } from "../../git/lib/git-assets"
import { SOURCE_LABEL, sourceOf } from "../data/data-sources"
import type { DataSourceFilter } from "../types"

const ENV_FILTERS: DataSourceFilter[] = ["all", "beta", "alpha", "prod"]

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
  return (
    <div className="flex min-h-[46px] flex-none flex-wrap items-center gap-x-3 gap-y-1 border-b border-border bg-background px-3.5 py-2">
      <h1 className="m-0 shrink-0 text-[18px] leading-tight font-semibold tracking-tight">
        测试数据
      </h1>

      {children}
    </div>
  )
}

export type DataEnvSwitchProps = {
  env: DataSourceFilter
  onEnvChange: (env: DataSourceFilter) => void
}

/** 数据来源环境切换：工具栏里紧跟在搜索框右侧，属于范围控制而非结果集筛选。 */
export function DataEnvSwitch({ env, onEnvChange }: DataEnvSwitchProps) {
  return (
    <div
      role="group"
      aria-label="数据来源环境"
      className="inline-flex h-[30px] shrink-0 items-center gap-0.5 rounded-md border border-border bg-muted/40 p-0.5"
    >
      {ENV_FILTERS.map((name) => {
        const title =
          name === "all"
            ? "全部来源 · 按每个数据组自己的来源展示"
            : `${SOURCE_LABEL[name]} · ${sourceOf(name).name} · ${
                sourceOf(name).host
              }`
        return (
          <button
            key={name}
            type="button"
            data-env={name}
            aria-pressed={env === name}
            title={title}
            onClick={() => onEnvChange(name)}
            className={
              env === name
                ? "h-[24px] rounded-[5px] bg-background px-2 text-xs font-semibold text-foreground shadow-xs"
                : "h-[24px] rounded-[5px] px-2 text-xs text-muted-foreground transition-colors hover:text-foreground"
            }
          >
            {SOURCE_LABEL[name]}
          </button>
        )
      })}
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
          <Fact label="索引来源" value="内置只读 YAML 快照" />
        </div>
        <div className="border-t border-border px-3 py-2">
          <p className="m-0 text-[11px] leading-relaxed text-muted-foreground/60">
            索引与{" "}
            <code className="cat-mono text-[10px] text-foreground/70">
              engine/test_data/test_cases
            </code>{" "}
            下的 YAML 同步维护；接入 sidecar 后改为自动生成，页面不写文件、不提交
            Git。
          </p>
        </div>
      </PopoverContent>
    </Popover>
  )
}
