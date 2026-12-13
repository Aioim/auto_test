/**
 * 根的读写边界：按用途分组展示项目文件声明的每个根。
 *
 * 每个根有两层事实：项目文件里写的那行（项目相对路径），以及解析后的绝对路径。
 * 目录是否存在只有体检（`project.validate` → `root:<id>` 检查）才知道，所以
 * 没体检过就写「未检查」，不用猜测代替结果。
 */

import { CircleCheckIcon, CircleMinusIcon, CircleXIcon, CopyIcon } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"

import type { ProjectRootSummary } from "@/features/workspace/client"

import {
  groupRoots,
  rootRelativeLabel,
  rootTone,
  type ProjectCheck,
} from "../lib/project-view"
import { Callout } from "./callout"
import { SectionCard } from "./section-card"

export type RootListCardProps = {
  roots: ProjectRootSummary[]
  checks: ProjectCheck[]
  /** 是否已经体检过；没体检时状态列写「未检查」。 */
  checked: boolean
  onCopy: (text: string, note: string) => void
}

function RootStatus({
  tone,
  message,
}: {
  tone: "ok" | "warn" | "error" | null
  message: string | null
}) {
  if (tone === null) {
    return (
      <span className="inline-flex w-[68px] shrink-0 items-center gap-1 text-[11px] text-muted-foreground/60">
        <CircleMinusIcon className="size-3" aria-hidden="true" />
        未检查
      </span>
    )
  }
  if (tone === "ok") {
    return (
      <span className="inline-flex w-[68px] shrink-0 items-center gap-1 text-[11px] text-success">
        <CircleCheckIcon className="size-3" aria-hidden="true" />
        存在
      </span>
    )
  }
  return (
    <span
      className="inline-flex w-[68px] shrink-0 items-center gap-1 text-[11px] text-destructive"
      title={message ?? undefined}
    >
      <CircleXIcon className="size-3" aria-hidden="true" />
      缺失
    </span>
  )
}

export function RootListCard({ roots, checks, checked, onCopy }: RootListCardProps) {
  const groups = groupRoots(roots)
  return (
    <SectionCard
      title="根（读写边界）"
      description="项目配置里声明的目录：用例页、数据页与编辑只在这些根里工作，越界一律拒绝。"
      actions={
        <Badge variant="outline" className="font-normal tabular-nums">
          {roots.length} 条
        </Badge>
      }
    >
      {roots.length === 0 ? (
        <Callout tone="warn" title="项目没有声明任何根">
          没有根时用例页、数据页都会是空的。在最右侧「项目配置」里添加根并保存，
          保存后会重新生成{" "}
          <code className="font-mono text-[11px]">.autotest/autotest.project.yaml</code>。
        </Callout>
      ) : (
        <div className="space-y-3">
          {groups.map((group) => (
            <div key={group.kind}>
              <div className="mb-1 flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                <span className="text-[11px] font-medium text-foreground/80">
                  {group.label}
                </span>
                <span className="text-[10px] text-muted-foreground/60 tabular-nums">
                  {group.roots.length}
                </span>
                <span className="min-w-0 truncate text-[10px] text-muted-foreground/60">
                  {group.hint}
                </span>
              </div>
              <ul className="m-0 divide-y divide-border/60 border-t border-border/60 p-0">
                {group.roots.map((root) => {
                  const check = checks.find(
                    (item) => item.kind === "root" && item.rootId === root.id
                  )
                  return (
                    <li key={root.id} className="flex items-start gap-2 py-1.5">
                      <RootStatus
                        tone={rootTone(checks, root.id)}
                        message={check?.message ?? null}
                      />
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <code className="font-mono text-[11px] font-medium text-foreground/90">
                            {root.id}
                          </code>
                          <span className="font-mono text-[11px] text-foreground/80">
                            {rootRelativeLabel(root.relative)}
                          </span>
                          {root.writable ? (
                            <Badge
                              variant="outline"
                              className="h-[17px] border-success-border bg-success-soft px-1 text-[10px] font-normal text-success"
                            >
                              可写
                            </Badge>
                          ) : (
                            <Badge
                              variant="outline"
                              className="h-[17px] px-1 text-[10px] font-normal text-muted-foreground"
                              title="引擎清单没有把这类根声明为 authoring 根"
                            >
                              只读
                            </Badge>
                          )}
                          {root.origin !== "project" ? (
                            <Badge
                              variant="outline"
                              className="h-[17px] px-1 text-[10px] font-normal"
                            >
                              {root.origin}
                            </Badge>
                          ) : null}
                        </div>
                        <p
                          className="mt-0.5 mb-0 truncate font-mono text-[10.5px] text-muted-foreground/60"
                          title={root.path}
                        >
                          {root.path}
                        </p>
                      </div>
                      <Button
                        type="button"
                        size="icon-xs"
                        variant="ghost"
                        aria-label={`复制根 ${root.id} 的绝对路径`}
                        title="复制绝对路径"
                        onClick={() =>
                          onCopy(root.path, `已复制根 ${root.id} 的绝对路径`)
                        }
                      >
                        <CopyIcon className="size-3" aria-hidden="true" />
                      </Button>
                    </li>
                  )
                })}
              </ul>
            </div>
          ))}
          {!checked ? (
            <p className="m-0 text-[10.5px] text-muted-foreground/60">
              目录是否存在由「体检」确认：它会逐个检查这些路径，但不会打开或修改文件。
            </p>
          ) : null}
        </div>
      )}
    </SectionCard>
  )
}
