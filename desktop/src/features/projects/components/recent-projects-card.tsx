/**
 * 最近项目：直接切换，不需要回到侧栏顶部项目切换。
 *
 * 列表来自 sidecar 状态文件（`project.recent`），和侧栏顶部项目切换同源；
 * 这里多显示一条根路径，方便同名项目区分。
 */

import { FolderOpenIcon, LoaderCircleIcon } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"

import type { RecentProject } from "@/features/workspace/client"

import { formatOpenedAt } from "../lib/project-view"
import { Callout } from "./callout"
import { SectionCard } from "./section-card"

export type RecentProjectsCardProps = {
  recent: RecentProject[]
  current: string | null
  loading: boolean
  error: string | null
  /** 正在切换的项目根；该行显示转圈，防止重复点击。 */
  switching: string | null
  onSelect: (path: string, name: string) => void
  onOpenOther?: () => void
}

export function RecentProjectsCard({
  recent,
  current,
  loading,
  error,
  switching,
  onSelect,
  onOpenOther,
}: RecentProjectsCardProps) {
  return (
    <SectionCard
      title="最近项目"
      description="来自 sidecar 状态文件，与侧栏顶部项目切换同源。"
      actions={
        onOpenOther ? (
          <Button type="button" size="xs" variant="ghost" onClick={onOpenOther}>
            <FolderOpenIcon className="size-3" aria-hidden="true" />
            添加其他项目…
          </Button>
        ) : null
      }
      bodyClassName="px-2 py-2"
    >
      {error ? (
        <div className="px-2">
          <Callout tone="error" title="读不到最近项目">
            {error}
          </Callout>
        </div>
      ) : loading ? (
        <p className="m-0 flex items-center gap-1.5 px-2 py-1 text-[11px] text-muted-foreground">
          <LoaderCircleIcon className="size-3 animate-spin" aria-hidden="true" />
          读取中…
        </p>
      ) : recent.length === 0 ? (
        <p className="m-0 px-2 py-1 text-[11px] text-muted-foreground">
          还没有打开过项目。
        </p>
      ) : (
        <ul className="m-0 space-y-0.5 p-0">
          {recent.map((item) => {
            const isCurrent = item.path === current
            const busy = switching === item.path
            return (
              <li key={item.path}>
                <button
                  type="button"
                  aria-current={isCurrent ? "true" : undefined}
                  disabled={busy}
                  onClick={() => onSelect(item.path, item.name)}
                  title={isCurrent ? "当前项目：重新读取" : `切换到 ${item.path}`}
                  className={
                    isCurrent
                      ? "flex w-full min-w-0 items-center gap-2 rounded-md bg-muted/60 px-2 py-1.5 text-left"
                      : "flex w-full min-w-0 items-center gap-2 rounded-md px-2 py-1.5 text-left transition-colors hover:bg-muted"
                  }
                >
                  {busy ? (
                    <LoaderCircleIcon
                      className="size-3 shrink-0 animate-spin text-muted-foreground"
                      aria-hidden="true"
                    />
                  ) : (
                    <FolderOpenIcon
                      className="size-3 shrink-0 text-muted-foreground"
                      aria-hidden="true"
                    />
                  )}
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[12px] text-foreground/90">
                      {item.name}
                    </span>
                    <span
                      className="block truncate font-mono text-[10px] text-muted-foreground/70"
                      title={item.path}
                    >
                      {item.path}
                    </span>
                  </span>
                  {isCurrent ? (
                    <Badge variant="outline" className="h-[17px] px-1 text-[10px] font-normal">
                      当前
                    </Badge>
                  ) : (
                    <span className="shrink-0 text-[10px] text-muted-foreground/60">
                      {formatOpenedAt(item.openedAt)}
                    </span>
                  )}
                </button>
              </li>
            )
          })}
        </ul>
      )}
    </SectionCard>
  )
}
