import * as React from "react"
import {
  ActivityIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  CircleAlertIcon,
  CircleXIcon,
  CopyIcon,
  EyeIcon,
  EyeOffIcon,
  FileCodeIcon,
  FileTextIcon,
  GitBranchIcon,
  LinkIcon,
  MoreHorizontalIcon,
  TriangleAlertIcon,
  XIcon,
} from "lucide-react"

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetTitle,
} from "@/components/ui/sheet"

import { GitStateBadge } from "../../git/components/git-badge"
import { GitFileSection, GitHistoryList } from "../../git/components/git-panels"
import {
  formatGitDate,
  gitStateOf,
  repoPathOfTestFile,
} from "../../git/lib/git-assets"
import { ISSUE_LABEL } from "../data/data-meta"
import { SOURCE_NAME, sourceOf } from "../data/data-sources"
import { checkLabel } from "../lib/data-filters"
import { displayValue, fieldKind, secretFields } from "../lib/data-issues"
import { buildBindingSnippet, buildGroupYaml, tokenizeYamlLine } from "../lib/yaml-source"
import type {
  DataGroup,
  DataSourceFilter,
  DetailTab,
  TestBinding,
} from "../types"
import { CheckChip, FormTag, OrphanTag, SecretTag, SourceChips } from "./data-badges"

const DETAIL_TABS: { key: DetailTab; label: string }[] = [
  { key: "overview", label: "概览" },
  { key: "rows", label: "参数行" },
  { key: "source", label: "源文件" },
  { key: "bindings", label: "引用测试" },
  { key: "history", label: "历史" },
]

const DETAIL_PANEL_ID = "data-detail-panel"
const detailTabId = (key: DetailTab) => `data-detail-tab-${key}`

function SectionHead({
  title,
  note,
  action,
}: {
  title: string
  note?: React.ReactNode
  action?: React.ReactNode
}) {
  return (
    <div className="cat-section-head">
      <span>{title}</span>
      {note}
      {action}
    </div>
  )
}

function LinkButton({
  children,
  onClick,
}: {
  children: React.ReactNode
  onClick: () => void
}) {
  return (
    <button type="button" className="cat-link-btn" onClick={onClick}>
      {children}
    </button>
  )
}

function Overview({
  group,
  env,
  onOpenTab,
  onCopy,
}: {
  group: DataGroup
  env: DataSourceFilter
  onOpenTab: (tab: DetailTab) => void
  onCopy: (text: string, message: string) => void
}) {
  const secrets = secretFields(group)
  return (
    <div className="cat-detail-stack">
      <section className="cat-detail-section">
        <SectionHead title="说明" />
        <p className="cat-case-desc">
          {group.desc || "尚未填写说明；建议补一句这组数据覆盖什么场景。"}
        </p>
      </section>

      <div className="cat-meta-grid">
        <div className="cat-meta-item">
          <span className="cat-meta-label">文件</span>
          <span className="cat-meta-value mono" title={group.path}>
            {group.file}
          </span>
        </div>
        <div className="cat-meta-item">
          <span className="cat-meta-label">group</span>
          <span className="cat-meta-value mono">{group.group}</span>
        </div>
        <div className="cat-meta-item">
          <span className="cat-meta-label">形态 / 条数</span>
          <span className="cat-meta-value">
            {group.form} · {group.rows.length} 条
          </span>
        </div>
        <div className="cat-meta-item">
          <span className="cat-meta-label">最近提交</span>
          <span className="cat-meta-value">
            {group.git?.head ? (
              <>
                {formatGitDate(group.git.head.at)} ·{" "}
                <code>{group.git.head.short}</code>
              </>
            ) : group.git ? (
              "未提交"
            ) : (
              "未收录"
            )}
          </span>
        </div>
      </div>

      <section className="cat-detail-section">
        <SectionHead title="Git 状态" />
        <GitFileSection
          path={group.path}
          state={group.git}
          draft={group.draft}
          onCopy={onCopy}
        />
      </section>

      <section className="cat-detail-section">
        <SectionHead
          title="字段契约"
          note={
            <span className="cat-section-note">
              {group.fields.length} 个字段
            </span>
          }
        />
        <div className="cat-field-chips">
          {group.fields.map((field) => {
            const kind = fieldKind(field)
            return (
              <span
                key={field}
                className={`cat-field-chip${kind === "plain" ? "" : ` ${kind}`}`}
                title={
                  kind === "secret"
                    ? "明文凭据字段，展示时默认遮罩"
                    : kind === "pii"
                      ? "包含 PII，展示时默认脱敏"
                      : field
                }
              >
                {field}
                {kind === "secret" ? " · 凭据" : kind === "pii" ? " · PII" : ""}
              </span>
            )
          })}
        </div>
      </section>

      <section className="cat-detail-section">
        <SectionHead
          title="数据来源"
          note={
            <span className="cat-section-note">
              {group.sources.map((key) => SOURCE_NAME[key]).join(" / ")}
            </span>
          }
        />
        <div className="cat-source-cards">
          {group.sources.map((key) => {
            const meta = sourceOf(key)
            return (
              <div
                key={key}
                className={`cat-source-card${key === "prod" ? " prod" : ""}${
                  env === key ? " on" : ""
                }`}
              >
                <div className="cat-source-card-head">
                  <b>{meta.label}</b>
                  <span>{meta.name}</span>
                  <code>{meta.host}</code>
                </div>
                <div className="cat-source-card-note">
                  {meta.note} · {meta.config}
                </div>
              </div>
            )
          })}
        </div>
      </section>

      <section className="cat-detail-section">
        <SectionHead
          title="校验"
          note={
            <span className="cat-section-note">
              {checkLabel(group)}
            </span>
          }
        />
        {group.issues.length ? (
          <div className="cat-issue-list">
            {group.issues.map((issue, index) => (
              <div
                key={`${issue.code}-${index}`}
                className={`cat-issue-item ${issue.level}`}
              >
                {issue.level === "error" ? (
                  <CircleXIcon aria-hidden="true" />
                ) : (
                  <TriangleAlertIcon aria-hidden="true" />
                )}
                <div className="cat-issue-main">
                  <span className="cat-issue-code">
                    {ISSUE_LABEL[issue.code]}
                  </span>
                  <span className="cat-issue-msg">{issue.message}</span>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="cat-check-ok">
            <CircleAlertIcon aria-hidden="true" />
            字段一致、参数覆盖完整、无明文凭据
          </div>
        )}
        <div className="cat-section-foot">
          YAML 语法 / 重复键 / 空组 / 10MB 上限由加载器在读取时校验。
        </div>
      </section>

      <section className="cat-detail-section">
        <SectionHead
          title="引用测试"
          note={
            <span className="cat-section-note">
              {group.bindings.length ? `${group.bindings.length} 处` : "未引用"}
            </span>
          }
          action={
            group.bindings.length ? (
              <LinkButton onClick={() => onOpenTab("bindings")}>
                查看 <ChevronRightIcon aria-hidden="true" />
              </LinkButton>
            ) : undefined
          }
        />
        {group.bindings.length ? (
          <div className="cat-bind-list">
            {group.bindings.map((binding) => (
              <div key={binding.testName} className="cat-bind-item">
                <LinkIcon aria-hidden="true" />
                <div className="cat-bind-main">
                  <b>{binding.className}</b>
                  <code>
                    {binding.testFile}:{binding.markerLine}
                  </code>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="cat-empty-inline">
            没有测试引用这组数据；不会被执行，也不会被失败发现。
          </div>
        )}
      </section>

      {secrets.length ? (
        <section className="cat-detail-section">
          <SectionHead title="凭据 / 脱敏" />
          <div className="cat-field-chips">
            {secrets.map((field) => (
              <span className="cat-field-chip secret" key={field}>
                {field}
              </span>
            ))}
          </div>
          <div className="cat-section-foot">
            页面与复制内容默认遮罩；改为 secret 引用后才建议合并。
          </div>
        </section>
      ) : null}
    </div>
  )
}

function RowsView({
  group,
  reveal,
  onToggleReveal,
}: {
  group: DataGroup
  reveal: boolean
  onToggleReveal: () => void
}) {
  return (
    <section className="cat-detail-section cat-detail-section-flush">
      <div className="cat-rows-toolbar">
        <span>
          <b>{group.rows.length}</b> 条参数 · {group.fields.length} 个字段
        </span>
        <button
          type="button"
          className="cat-reveal-btn"
          aria-pressed={reveal}
          onClick={onToggleReveal}
        >
          {reveal ? (
            <EyeOffIcon aria-hidden="true" />
          ) : (
            <EyeIcon aria-hidden="true" />
          )}
          {reveal ? "遮罩凭据" : "显示原文"}
        </button>
      </div>
      <div className="cat-row-table-wrap">
        <table className="cat-row-table">
          <thead>
            <tr>
              <th className="cat-row-index">#</th>
              {group.fields.map((field) => (
                <th key={field}>
                  <span className={`cat-field-head ${fieldKind(field)}`}>
                    {field}
                  </span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {group.rows.map((row) => (
              <tr key={row.id}>
                <td className="cat-row-index" title={row.label}>
                  {row.index + 1}
                </td>
                {group.fields.map((field) => {
                  const text = displayValue(field, row.values[field], reveal)
                  const masked =
                    !reveal &&
                    (fieldKind(field) !== "plain" ||
                      text.includes("••••••"))
                  return (
                    <td key={field}>
                      <span
                        className={masked ? "cat-cell-masked" : undefined}
                        title={text}
                      >
                        {text}
                      </span>
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function SourceView({
  group,
  reveal,
  onToggleReveal,
  onCopy,
}: {
  group: DataGroup
  reveal: boolean
  onToggleReveal: () => void
  onCopy: (text: string, message: string) => void
}) {
  const source = React.useMemo(
    () => buildGroupYaml(group, { reveal }),
    [group, reveal]
  )
  const lines = React.useMemo(() => source.split("\n"), [source])
  const tokens = React.useMemo(
    () => lines.map((line) => tokenizeYamlLine(line)),
    [lines]
  )

  return (
    <div className="cat-source-panel">
      <div className="cat-source-toolbar">
        <span className="cat-source-badge">YAML</span>
        <span className="cat-source-file">
          {group.file}#{group.group}
        </span>
        <span className="cat-source-lines">{lines.length} 行</span>
        <button
          type="button"
          className="cat-icon-btn cat-icon-btn-tiny"
          title={reveal ? "遮罩凭据" : "显示凭据原文"}
          aria-label={reveal ? "遮罩凭据" : "显示凭据原文"}
          onClick={onToggleReveal}
        >
          {reveal ? (
            <EyeOffIcon aria-hidden="true" />
          ) : (
            <EyeIcon aria-hidden="true" />
          )}
        </button>
        <button
          type="button"
          className="cat-icon-btn cat-icon-btn-tiny"
          title="复制 YAML 片段"
          aria-label="复制 YAML 片段"
          onClick={() =>
            onCopy(
              source,
              reveal ? "已复制 YAML（含凭据原文）" : "已复制 YAML（凭据已遮罩）"
            )
          }
        >
          <CopyIcon aria-hidden="true" />
        </button>
      </div>

      <div className="cat-source-scroll">
        <div className="cat-source-inner">
          <div className="cat-source-gutter">
            {lines.map((_, index) => index + 1).join("\n")}
          </div>
          <div className="cat-source-code">
            {tokens.map((lineTokens, lineIndex) => (
              <div key={lineIndex}>
                {lineTokens.length === 0
                  ? " "
                  : lineTokens.map((token, tokenIndex) => (
                      <span key={tokenIndex} className={`cat-tok-${token.kind}`}>
                        {token.text}
                      </span>
                    ))}
              </div>
            ))}
          </div>
        </div>
      </div>

      <div className="cat-source-foot">
        <span>只读 · {group.path}</span>
        <span className="cat-source-encoding">UTF-8</span>
      </div>
    </div>
  )
}

function BindingCard({
  group,
  binding,
  onCopy,
}: {
  group: DataGroup
  binding: TestBinding
  onCopy: (text: string, message: string) => void
}) {
  const snippet = React.useMemo(
    () => buildBindingSnippet(group, binding),
    [group, binding]
  )
  const testGit = gitStateOf(repoPathOfTestFile(binding.testFile))
  return (
    <div className="cat-binding-card">
      <div className="cat-binding-head">
        <LinkIcon aria-hidden="true" />
        <b>{binding.className}</b>
        <GitStateBadge state={testGit} />
        <span className="cat-binding-line">第 {binding.markerLine} 行</span>
        <button
          type="button"
          className="cat-icon-btn cat-icon-btn-tiny"
          title="复制引用片段"
          aria-label="复制引用片段"
          onClick={() => onCopy(snippet, "已复制 pytest 引用片段")}
        >
          <CopyIcon aria-hidden="true" />
        </button>
      </div>
      <div className="cat-binding-file">
        <code>
          {binding.testFile}::{binding.testName}
        </code>
      </div>
      <div className="cat-binding-params">
        {[...binding.params, ...binding.fixtures].map((param) => (
          <span className="cat-param-chip" key={param}>
            {param}
            {binding.fixtures.includes(param) ? (
              <span className="cat-param-kind">fixture</span>
            ) : null}
          </span>
        ))}
      </div>
      {binding.unusedFields.length ? (
        <div className="cat-binding-warn">
          <TriangleAlertIcon aria-hidden="true" />
          YAML 字段 {binding.unusedFields.join("、")} 没有对应参数，会被静默忽略。
        </div>
      ) : null}
      <pre className="cat-binding-snippet">{snippet}</pre>
    </div>
  )
}

function BindingsView({
  group,
  onCopy,
}: {
  group: DataGroup
  onCopy: (text: string, message: string) => void
}) {
  if (!group.bindings.length) {
    return (
      <div className="cat-empty-block">
        没有测试引用这组数据 · 在测试函数上补
        <code>@pytest.mark.yaml_data(file="{group.file}", group="{group.group}")</code>
        后出现
      </div>
    )
  }
  return (
    <div className="cat-detail-stack">
      {group.bindings.map((binding) => (
        <BindingCard
          key={`${binding.testFile}-${binding.testName}`}
          group={group}
          binding={binding}
          onCopy={onCopy}
        />
      ))}
    </div>
  )
}

function HistoryView({
  group,
  onCopy,
}: {
  group: DataGroup
  onCopy: (text: string, message: string) => void
}) {
  if (group.draft) {
    return (
      <div className="cat-empty-block">
        本地草稿尚未提交 · 保存后会出现在 Git 历史里
      </div>
    )
  }
  return (
    <section className="cat-detail-section">
      <SectionHead
        title="Git 提交"
        note={<span className="cat-section-note">按文件 · 最多 10 条</span>}
      />
      <GitHistoryList state={group.git} onCopy={onCopy} />
    </section>
  )
}

export type DataDetailSheetProps = {
  open: boolean
  onOpenChange: (open: boolean) => void
  group: DataGroup | null
  env: DataSourceFilter
  tab: DetailTab
  onTabChange: (tab: DetailTab) => void
  index: number
  total: number
  canPrev: boolean
  canNext: boolean
  onPrev: () => void
  onNext: () => void
  onRestoreFocus: () => void
  onCopy: (text: string, message: string) => void
  onRunCheck: () => void
}

export function DataDetailSheet({
  open,
  onOpenChange,
  group,
  env,
  tab,
  onTabChange,
  index,
  total,
  canPrev,
  canNext,
  onPrev,
  onNext,
  onRestoreFocus,
  onCopy,
  onRunCheck,
}: DataDetailSheetProps) {
  const closeRef = React.useRef<HTMLButtonElement>(null)
  const [revealedFor, setRevealedFor] = React.useState<string | null>(null)

  if (!group) return null

  const reveal = revealedFor === group.id
  const toggleReveal = () =>
    setRevealedFor(reveal ? null : group.id)

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side="right"
        showCloseButton={false}
        overlayClassName="cat-detail-overlay"
        className="cat-detail-sheet gap-0 overflow-hidden p-0"
        aria-label="数据组详情"
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          closeRef.current?.focus()
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          onRestoreFocus()
        }}
      >
        <SheetTitle className="cat-sr-only">
          数据组详情：{group.group}
        </SheetTitle>
        <SheetDescription className="cat-sr-only">
          {group.id} · {group.path}
        </SheetDescription>

        <div className="cat-detail-head">
          <div className="cat-detail-eyebrow">
            <span className="cat-eyebrow">数据组详情</span>
            <CheckChip group={group} />
            <div className="cat-detail-nav">
              <span className="cat-case-position">
                {index < 0 ? "—" : index + 1} / {total}
              </span>
              <button
                type="button"
                className="cat-icon-btn cat-icon-btn-tiny"
                aria-label="上一个数据组"
                title="上一个"
                disabled={!canPrev}
                onClick={onPrev}
              >
                <ChevronLeftIcon aria-hidden="true" />
              </button>
              <button
                type="button"
                className="cat-icon-btn cat-icon-btn-tiny"
                aria-label="下一个数据组"
                title="下一个"
                disabled={!canNext}
                onClick={onNext}
              >
                <ChevronRightIcon aria-hidden="true" />
              </button>
              <button
                ref={closeRef}
                type="button"
                className="cat-icon-btn cat-icon-btn-tiny"
                aria-label="关闭详情"
                title="关闭"
                onClick={() => onOpenChange(false)}
              >
                <XIcon aria-hidden="true" />
              </button>
            </div>
          </div>

          <h2>{group.group}</h2>

          <div className="cat-detail-id-row">
            <code>{group.id}</code>
            <button
              type="button"
              className="cat-icon-btn cat-icon-btn-tiny"
              title="复制 file#group"
              aria-label="复制 file#group"
              onClick={() => onCopy(group.id, "已复制 file#group")}
            >
              <CopyIcon aria-hidden="true" />
            </button>
          </div>

          <div className="cat-detail-path">
            <FileCodeIcon aria-hidden="true" />
            <code>{group.path}</code>
            <button
              type="button"
              className="cat-icon-btn cat-icon-btn-tiny"
              title="复制文件路径"
              aria-label="复制文件路径"
              onClick={() => onCopy(group.path, "已复制文件路径")}
            >
              <CopyIcon aria-hidden="true" />
            </button>
          </div>

          <div className="cat-detail-tags">
            {group.draft ? (
              <span className="cat-tag-draft">草稿</span>
            ) : (
              <GitStateBadge state={group.git} />
            )}
            <FormTag form={group.form} />
            <SourceChips sources={group.sources} active={env} />
            {secretFields(group).length ? <SecretTag /> : null}
            {group.bindings.length ? null : <OrphanTag />}
          </div>
        </div>

        <div className="cat-detail-tabs" role="tablist" aria-label="数据组详情">
          {DETAIL_TABS.map((item, tabIndex) => {
            const active = tab === item.key
            const count =
              item.key === "rows"
                ? group.rows.length
                : item.key === "bindings"
                  ? group.bindings.length
                  : item.key === "history"
                    ? (group.git?.history.length ?? 0)
                    : null
            return (
              <button
                key={item.key}
                id={detailTabId(item.key)}
                type="button"
                role="tab"
                aria-selected={active}
                aria-controls={DETAIL_PANEL_ID}
                tabIndex={active ? 0 : -1}
                className={`cat-detail-tab${active ? " active" : ""}`}
                onClick={() => onTabChange(item.key)}
                onKeyDown={(event) => {
                  const delta =
                    event.key === "ArrowRight"
                      ? 1
                      : event.key === "ArrowLeft"
                        ? -1
                        : 0
                  if (!delta) {
                    if (event.key !== "Home" && event.key !== "End") return
                    event.preventDefault()
                    const target =
                      event.key === "Home"
                        ? DETAIL_TABS[0]
                        : DETAIL_TABS[DETAIL_TABS.length - 1]
                    onTabChange(target.key)
                    document.getElementById(detailTabId(target.key))?.focus()
                    return
                  }
                  event.preventDefault()
                  const next =
                    DETAIL_TABS[
                      (tabIndex + delta + DETAIL_TABS.length) %
                        DETAIL_TABS.length
                    ]
                  onTabChange(next.key)
                  document.getElementById(detailTabId(next.key))?.focus()
                }}
              >
                {item.label}
                {count !== null ? <span>{count}</span> : null}
              </button>
            )
          })}
        </div>

        <div
          role="tabpanel"
          id={DETAIL_PANEL_ID}
          aria-labelledby={detailTabId(tab)}
          tabIndex={-1}
          className={`cat-detail-body${
            tab === "source"
              ? " source-body"
              : tab === "rows"
                ? " rows-body"
                : ""
          }`}
        >
          {tab === "overview" ? (
            <Overview
              group={group}
              env={env}
              onOpenTab={onTabChange}
              onCopy={onCopy}
            />
          ) : tab === "rows" ? (
            <RowsView
              group={group}
              reveal={reveal}
              onToggleReveal={toggleReveal}
            />
          ) : tab === "source" ? (
            <SourceView
              group={group}
              reveal={reveal}
              onToggleReveal={toggleReveal}
              onCopy={onCopy}
            />
          ) : tab === "bindings" ? (
            <BindingsView group={group} onCopy={onCopy} />
          ) : (
            <HistoryView group={group} onCopy={onCopy} />
          )}
        </div>

        <div className="cat-detail-foot">
          <button
            type="button"
            className="cat-btn cat-btn-outline"
            onClick={onRunCheck}
          >
            <ActivityIcon aria-hidden="true" />
            校验这个组
          </button>
          <button
            type="button"
            className="cat-btn cat-btn-primary cat-btn-grow"
            onClick={() => {
              onCopy(
                buildGroupYaml(group, { reveal }),
                reveal ? "已复制 YAML（含凭据原文）" : "已复制 YAML（凭据已遮罩）"
              )
            }}
          >
            <FileTextIcon aria-hidden="true" />
            复制 YAML 片段
          </button>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                className="cat-icon-btn cat-icon-btn-bordered"
                aria-label="更多操作"
                title="更多操作"
              >
                <MoreHorizontalIcon aria-hidden="true" />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" sideOffset={6} className="w-52">
              <DropdownMenuItem
                className="text-xs"
                onSelect={() => onCopy(group.id, "已复制 file#group")}
              >
                <CopyIcon aria-hidden="true" />
                复制 file#group
              </DropdownMenuItem>
              <DropdownMenuItem
                className="text-xs"
                onSelect={() => onCopy(group.path, "已复制文件路径")}
              >
                <FileCodeIcon aria-hidden="true" />
                复制文件路径
              </DropdownMenuItem>
              <DropdownMenuItem
                className="text-xs"
                onSelect={() =>
                  onCopy(
                    `git log --follow -n 20 -- "${group.path}"`,
                    "已复制 git log 命令（在仓库根执行）"
                  )
                }
              >
                <GitBranchIcon aria-hidden="true" />
                复制 git log 命令
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem
                className="text-xs"
                onSelect={() => onOpenChange(false)}
              >
                <XIcon aria-hidden="true" />
                关闭详情
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </SheetContent>
    </Sheet>
  )
}
