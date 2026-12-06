import { useState } from "react"
import type { KeyboardEvent } from "react"
import {
  ActivityIcon,
  CopyIcon,
  FileCode2Icon,
  FileTextIcon,
  GitBranchIcon,
  LinkIcon,
  MoreHorizontalIcon,
  Rows3Icon,
} from "lucide-react"

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"

import { GitStateCell } from "../../git/components/git-badge"
import { secretFields } from "../lib/data-issues"
import type { DataGroup, DataSourceFilter } from "../types"
import { CheckChip, FormTag, OrphanTag, SecretMark, SourceChips } from "./data-badges"

export type DataRowAction =
  | "rows"
  | "bindings"
  | "copy"
  | "yaml"
  | "check"
  | "copy-path"
  | "log"

export type DataTableProps = {
  groups: DataGroup[]
  env: DataSourceFilter
  activeId: string | null
  onRowClick: (id: string) => void
  onRowAction: (id: string, action: DataRowAction) => void
  onClearFilters: () => void
  emptyState?: {
    title: string
    hint: string
    actionLabel?: string
    onAction?: () => void
  }
}

export function DataTable({
  groups,
  env,
  activeId,
  onRowClick,
  onRowAction,
  onClearFilters,
  emptyState,
}: DataTableProps) {
  // 整张表只保留一个 Tab 停靠点：键盘停留的行 → 打开详情的行 → 首行。
  const [focusedId, setFocusedId] = useState<string | null>(null)
  const tabStopId =
    focusedId && groups.some((group) => group.id === focusedId)
      ? focusedId
      : groups.some((group) => group.id === activeId)
        ? activeId
        : (groups[0]?.id ?? null)

  const onRowKeyDown = (
    event: KeyboardEvent<HTMLTableRowElement>,
    id: string
  ) => {
    const target = event.target as HTMLElement
    if (target.closest("button")) return

    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault()
      const row = event.currentTarget
      const rows = Array.from(
        row.parentElement?.querySelectorAll<HTMLTableRowElement>(
          "tr[data-group-id]"
        ) ?? []
      )
      const index = rows.indexOf(row)
      rows[index + (event.key === "ArrowDown" ? 1 : -1)]?.focus()
      return
    }

    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault()
      onRowClick(id)
    }
  }

  return (
    <div className="cat-table-scroll">
      <table className="cat-table">
        <colgroup>
          <col />
          <col className="cat-col-file" />
          <col className="cat-col-form" />
          <col className="cat-col-binding" />
          <col className="cat-col-check" />
          <col className="cat-col-source" />
          <col className="cat-col-updated" />
          <col className="cat-col-actions" />
        </colgroup>
        <thead>
          <tr>
            <th>数据组</th>
            <th className="cat-col-file">文件</th>
            <th className="cat-col-form">形态 / 条数</th>
            <th className="cat-col-binding">绑定测试</th>
            <th className="cat-col-check">校验</th>
            <th className="cat-col-source">来源</th>
            <th className="cat-col-updated">Git</th>
            <th>
              <span className="cat-sr-only">操作</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {groups.length === 0 ? (
            <tr className="cat-empty-row">
              <td colSpan={8}>
                <div className="cat-empty">
                  <span className="cat-empty-icon">
                    <FileTextIcon aria-hidden="true" />
                  </span>
                  <strong>{emptyState?.title ?? "没有匹配的数据组"}</strong>
                  <span>{emptyState?.hint ?? "试试调整搜索、状态或数据来源"}</span>
                  <button
                    type="button"
                    className="cat-btn cat-btn-outline cat-btn-sm"
                    onClick={emptyState?.onAction ?? onClearFilters}
                  >
                    {emptyState?.actionLabel ?? "清除筛选"}
                  </button>
                </div>
              </td>
            </tr>
          ) : (
            groups.map((group) => {
              const binding = group.bindings[0]
              const secrets = secretFields(group)
              return (
                <tr
                  key={group.id}
                  data-group-id={group.id}
                  tabIndex={group.id === tabStopId ? 0 : -1}
                  aria-current={activeId === group.id ? "true" : undefined}
                  onFocus={() => setFocusedId(group.id)}
                  className={activeId === group.id ? "selected" : undefined}
                  onClick={() => onRowClick(group.id)}
                  onKeyDown={(event) => onRowKeyDown(event, group.id)}
                >
                  <td>
                    <div className="cat-group-name">
                      <span
                        className="cat-name-text"
                        title={`${group.id} · ${group.fields.length} 个字段 · ${
                          group.desc || "未填写说明"
                        }`}
                      >
                        {group.group}
                      </span>
                      {group.draft ? (
                        <span className="cat-tag-draft">草稿</span>
                      ) : null}
                      {secrets.length ? <SecretMark /> : null}
                    </div>
                  </td>

                  <td className="cat-col-file">
                    <span className="cat-cell-file" title={group.path}>
                      <code>{group.file}</code>
                    </span>
                  </td>

                  <td className="cat-col-form">
                    <span className="cat-form-cell">
                      <FormTag form={group.form} />
                      <span className="cat-cell-note">{group.rows.length} 条</span>
                    </span>
                  </td>

                  <td className="cat-col-binding">
                    {binding ? (
                      <span
                        className="cat-bind-cell"
                        title={`${binding.testFile}::${binding.className}::${binding.testName}（第 ${binding.markerLine} 行）`}
                      >
                        <LinkIcon aria-hidden="true" />
                        <span className="cat-bind-name">{binding.className}</span>
                      </span>
                    ) : (
                      <OrphanTag />
                    )}
                  </td>

                  <td className="cat-col-check">
                    <CheckChip group={group} />
                  </td>

                  <td className="cat-col-source">
                    <SourceChips sources={group.sources} active={env} />
                  </td>

                  <td className="cat-col-updated">
                    <GitStateCell state={group.git} draft={group.draft} />
                  </td>

                  <td>
                    <DropdownMenu>
                      <DropdownMenuTrigger asChild>
                        <button
                          type="button"
                          className="cat-row-more"
                          aria-label={`更多操作：${group.group}`}
                          title="更多操作"
                          onClick={(event) => event.stopPropagation()}
                        >
                          <MoreHorizontalIcon aria-hidden="true" />
                        </button>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent
                        align="end"
                        sideOffset={4}
                        className="cat-menu cat-row-menu"
                      >
                        <DropdownMenuItem
                          className="cat-menu-item"
                          onSelect={() => onRowAction(group.id, "rows")}
                        >
                          <Rows3Icon aria-hidden="true" />
                          查看参数行
                        </DropdownMenuItem>
                        <DropdownMenuItem
                          className="cat-menu-item"
                          onSelect={() => onRowAction(group.id, "bindings")}
                        >
                          <LinkIcon aria-hidden="true" />
                          查看引用测试
                        </DropdownMenuItem>
                        <DropdownMenuItem
                          className="cat-menu-item"
                          onSelect={() => onRowAction(group.id, "check")}
                        >
                          <ActivityIcon aria-hidden="true" />
                          校验这个组
                        </DropdownMenuItem>
                        <DropdownMenuSeparator className="cat-menu-sep" />
                        <DropdownMenuItem
                          className="cat-menu-item"
                          onSelect={() => onRowAction(group.id, "copy")}
                        >
                          <CopyIcon aria-hidden="true" />
                          复制 file#group
                        </DropdownMenuItem>
                        <DropdownMenuItem
                          className="cat-menu-item"
                          onSelect={() => onRowAction(group.id, "yaml")}
                        >
                          <FileCode2Icon aria-hidden="true" />
                          复制 YAML 片段
                        </DropdownMenuItem>
                        <DropdownMenuItem
                          className="cat-menu-item"
                          onSelect={() => onRowAction(group.id, "copy-path")}
                        >
                          <FileCode2Icon aria-hidden="true" />
                          复制文件路径
                        </DropdownMenuItem>
                        <DropdownMenuItem
                          className="cat-menu-item"
                          onSelect={() => onRowAction(group.id, "log")}
                        >
                          <GitBranchIcon aria-hidden="true" />
                          复制 git log 命令
                        </DropdownMenuItem>
                      </DropdownMenuContent>
                    </DropdownMenu>
                  </td>
                </tr>
              )
            })
          )}
        </tbody>
      </table>
    </div>
  )
}
