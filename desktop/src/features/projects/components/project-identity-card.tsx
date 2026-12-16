/**
 * 项目身份卡：当前项目名、根路径与运行状态。
 *
 * 只读展示，唯一的动作是「复制根路径」——重新读取在页头，改配置在「项目配置」卡，
 * 页面不提供第二套写入路径。
 */

import { CopyIcon } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"

import type { ProjectSummary } from "@/features/workspace/client"

import { FactRow, SectionCard } from "./section-card"

export type ProjectIdentityCardProps = {
  project: ProjectSummary
  /** 已格式化好的打开时间；空串表示不显示。 */
  openedAt: string
  onCopy: (text: string, note: string) => void
}

export function ProjectIdentityCard({
  project,
  openedAt,
  onCopy,
}: ProjectIdentityCardProps) {
  return (
    <SectionCard
      title="项目"
      description="当前项目根与运行状态。用例、测试数据与运行记录都从这个目录读取。"
    >
      <div className="space-y-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="min-w-0 truncate text-sm font-semibold text-foreground">
            {project.name}
          </span>
          {project.engine ? (
            <Badge variant="secondary" className="font-normal">
              引擎就绪
            </Badge>
          ) : (
            <Badge
              variant="outline"
              className="border-warning-border bg-warning-soft font-normal text-warning"
            >
              只读打开
            </Badge>
          )}
        </div>

        <div className="flex items-start gap-1.5">
          <code className="min-w-0 flex-1 rounded-md bg-muted/50 px-2 py-1 font-mono text-[11px] leading-relaxed break-all text-foreground/80">
            {project.root}
          </code>
          <Button
            type="button"
            size="icon-xs"
            variant="ghost"
            aria-label="复制项目根路径"
            title="复制项目根路径"
            onClick={() => onCopy(project.root, "已复制项目根路径")}
          >
            <CopyIcon className="size-3" aria-hidden="true" />
          </Button>
        </div>

        <div className="grid gap-x-6 gap-y-1 sm:grid-cols-2">
          <FactRow label="项目 id">
            <code className="font-mono text-[11px]">{project.id}</code>
          </FactRow>
          <FactRow label="打开时间">{openedAt || "—"}</FactRow>
          <FactRow label="根">
            {project.roots.length} 条 · 可写{" "}
            {project.roots.filter((root) => root.writable).length} 条
          </FactRow>
          <FactRow label="引擎根">
            <span className="font-mono text-[11px]" title={project.engine?.root ?? ""}>
              {project.engine?.root ?? "—"}
            </span>
          </FactRow>
        </div>

      </div>
    </SectionCard>
  )
}
