/**
 * 项目身份卡：当前项目名、根路径、项目文件状态与打开时的提示。
 *
 * 只读展示，唯一的动作是「复制根路径」——重新读取在页头，改配置在「项目配置」卡，
 * 页面不提供第二套写入路径。
 */

import { CopyIcon } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"

import type { ProjectSummary } from "@/features/workspace/client"

import { Callout } from "./callout"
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
  const hasFile = Boolean(project.projectFileV2)
  return (
    <SectionCard
      title="项目"
      description="当前项目根与项目文件状态。用例、测试数据与运行记录都从这个目录读取。"
    >
      <div className="space-y-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="min-w-0 truncate text-sm font-semibold text-foreground">
            {project.name}
          </span>
          <Badge variant="outline" className="font-normal">
            schemaVersion {project.projectFileV2?.schemaVersion ?? 2}
          </Badge>
          {project.healthy ? (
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
          {hasFile ? (
            <Badge
              variant="outline"
              className="font-normal"
              title=".autotest/autotest.project.yaml（由项目配置生成）"
            >
              项目文件已生成
            </Badge>
          ) : (
            <Badge
              variant="outline"
              className="border-warning-border bg-warning-soft font-normal text-warning"
              title=".autotest/autotest.project.yaml 尚未生成"
            >
              未生成项目文件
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
            {project.roots.length} 条 · 可写 {project.writableRoots.length} 条
          </FactRow>
          <FactRow label="引擎根">
            <span className="font-mono text-[11px]" title={project.engineRoot ?? ""}>
              {project.engineRoot ?? "—"}
            </span>
          </FactRow>
        </div>

        {project.warnings.length > 0 ? (
          <Callout tone="warn" title={`打开时的提示（${project.warnings.length}）`}>
            <ul className="m-0 list-disc space-y-0.5 pl-4">
              {project.warnings.map((warning) => (
                <li key={warning} className="break-words">
                  {warning}
                </li>
              ))}
            </ul>
          </Callout>
        ) : null}
      </div>
    </SectionCard>
  )
}
