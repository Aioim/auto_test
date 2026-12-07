/**
 * 右侧常驻详情面板的三个页签：数据 / 执行 / Git。
 *
 * 每个页签只负责一类事实，且是该类事实在详情里的唯一入口：
 * - 数据：YAML 绑定与跳转；
 * - 执行：最近一次结果、依赖 fixture 与运行命令；
 * - Git：文件级状态与提交历史。
 *
 * 详情不再是弹窗，页签内容只负责「渲染」，不持有任何抽屉或关闭逻辑。
 */

import { DatabaseIcon } from "lucide-react"

import { Button } from "@/components/ui/button"

import { GitStateBadge } from "../../git/components/git-badge"
import { GitFileSection, GitHistoryList } from "../../git/components/git-panels"
import {
  gitStateOf,
  repoPathOfCase,
  repoPathOfDataFile,
} from "../../git/lib/git-assets"
import { nodeidCommand } from "../lib/case-command"
import { formatGeneratedAt } from "../lib/case-health"
import type { CaseItem } from "../types"
import { Chip, RunSummary, SectionHead } from "./case-detail-sections"

export function DataTab({
  item,
  onOpenData,
}: {
  item: CaseItem
  onOpenData: (file: string, group: string) => void
}) {
  const binding = item.data
  if (!binding) {
    return (
      <div className="rounded-md border border-dashed border-border px-3 py-6 text-center text-xs text-muted-foreground/70">
        <DatabaseIcon className="mx-auto mb-2 size-5 text-muted-foreground/40" aria-hidden="true" />
        该用例不读取 YAML 数据（没有 <code className="case-sheet-monospace">yaml_data</code> marker）。
      </div>
    )
  }

  const bindingGit = gitStateOf(repoPathOfDataFile(binding.file))

  return (
    <div className="space-y-3">
      <SectionHead title="YAML 数据绑定" />
      <div className="rounded-md border border-border bg-background p-2.5 shadow-xs">
        <div className="flex items-start gap-2">
          <span className="mt-0.5 grid size-6 shrink-0 place-items-center rounded bg-violet-soft text-violet">
            <DatabaseIcon className="size-3" aria-hidden="true" />
          </span>
          <div className="min-w-0">
            <button
              type="button"
              title="在测试数据中打开该数据组"
              onClick={() => onOpenData(binding.file, binding.group)}
              className="text-button block max-w-full cursor-pointer truncate text-left text-xs font-medium text-foreground hover:decoration-muted-foreground/50 focus-visible:underline focus-visible:outline-none"
            >
              <code className="case-sheet-monospace">
                {binding.file}#{binding.group}
              </code>
            </button>
            <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
              <GitStateBadge state={bindingGit} />
            </div>
          </div>
        </div>
        {binding.fields.length ? (
          <div className="mt-2 flex flex-wrap gap-1 border-t border-dashed border-border pt-2">
            {binding.fields.map((field) => (
              <Chip key={field}>{field}</Chip>
            ))}
          </div>
        ) : null}
      </div>

      <Button
        type="button"
        variant="outline"
        size="sm"
        className="h-[30px] w-full gap-1.5 text-xs"
        onClick={() => onOpenData(binding.file, binding.group)}
      >
        <DatabaseIcon className="size-3" aria-hidden="true" />
        在测试数据中查看
      </Button>

      <p className="m-0 text-[11px] leading-relaxed text-muted-foreground/60">
        字段名必须与测试函数参数名完全一致；缺字段会在收集期报错，多出的字段会被静默忽略。
      </p>
    </div>
  )
}

export function RunTab({ item, snapshotAt }: { item: CaseItem; snapshotAt: string }) {
  return (
    <div className="space-y-3">
      <SectionHead
        title="索引快照中的结果"
        note={
          <span className="text-[11px] font-normal text-muted-foreground/60">
            快照 {formatGeneratedAt(snapshotAt)}
          </span>
        }
      />
      <RunSummary item={item} />

      {item.fixtures.length ? (
        <div>
          <SectionHead title="依赖 fixture" />
          <div className="flex flex-wrap gap-1">
            {item.fixtures.map((fixture) => (
              <Chip key={fixture}>{fixture}</Chip>
            ))}
          </div>
        </div>
      ) : null}

      <div>
        <SectionHead title="运行命令" />
        <pre className="case-sheet-monospace m-0 rounded border border-border bg-muted/40 px-2 py-1.5 text-[11px] leading-relaxed break-all whitespace-pre-wrap text-foreground/80">
          {nodeidCommand(item)}
        </pre>
      </div>

      <p className="m-0 text-[11px] leading-relaxed text-muted-foreground/60">
        页面不执行用例。结果来自生成索引时执行的一次 pytest；e2e 默认不纳入执行范围。
      </p>
    </div>
  )
}

export function HistoryView({
  item,
  onCopy,
}: {
  item: CaseItem
  onCopy: (text: string, message: string) => void
}) {
  return (
    <div className="space-y-4">
      <div>
        <SectionHead title="Git 状态" />
        <GitFileSection
          path={repoPathOfCase(item.file)}
          state={item.git}
          onCopy={onCopy}
          showHeadline={false}
        />
      </div>

      <div>
        <SectionHead
          title="提交历史"
          note={
            <span className="text-[11px] font-normal text-muted-foreground/60">
              按文件 · 最多 10 条
            </span>
          }
        />
        <GitHistoryList
          state={item.git}
          onCopy={onCopy}
          showLogCommand={false}
        />
      </div>
    </div>
  )
}
