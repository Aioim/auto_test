/**
 * 测试数据详情页签的正文。
 *
 * 源码与参数值都在左侧常驻的 YAML 面板里，这里只保留「引用测试 / Git」两页：
 * 引用测试给出 pytest 引用片段与未消费字段告警，Git 页给文件状态与提交历史。
 */

import * as React from "react"
import {
  ArrowUpRightIcon,
  CopyIcon,
  LinkIcon,
  TriangleAlertIcon,
} from "lucide-react"

import { GitFileSection, GitHistoryList } from "../../git/components/git-panels"
import { GitStateBadge } from "../../git/components/git-badge"
import { gitStateOf, repoPathOfTestFile } from "../../git/lib/git-assets"
import { caseIdOfTest } from "../../cases/lib/case-lookup"
import { buildBindingSnippet } from "../lib/yaml-source"
import type { DataGroup, TestBinding } from "../types"

export function SectionHead({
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

function BindingCard({
  group,
  binding,
  onCopy,
  onOpenCase,
}: {
  group: DataGroup
  binding: TestBinding
  onCopy: (text: string, message: string) => void
  onOpenCase?: (caseId: string) => void
}) {
  const snippet = React.useMemo(
    () => buildBindingSnippet(group, binding),
    [group, binding]
  )
  const testGit = gitStateOf(repoPathOfTestFile(binding.testFile))
  // 引用卡片是「数据 → 用例」的唯一入口：能定位到用例就做成链接，
  // 定位不到（函数已删除 / 收集期没跑到）就保持纯文本，不假装可点。
  const caseId = caseIdOfTest(
    binding.testFile,
    binding.className,
    binding.testName
  )
  const openCase = caseId && onOpenCase ? () => onOpenCase(caseId) : null
  return (
    <div className="cat-binding-card">
      <div className="cat-binding-head">
        <LinkIcon aria-hidden="true" />
        {openCase ? (
          <button
            type="button"
            className="cat-binding-name"
            title="在用例管理中打开该用例"
            onClick={openCase}
          >
            <span className="cat-binding-name-text">{binding.className}</span>
            <ArrowUpRightIcon aria-hidden="true" />
          </button>
        ) : (
          <b>{binding.className}</b>
        )}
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
        <GitStateBadge state={testGit} />
        <span className="cat-binding-line">第 {binding.markerLine} 行</span>
      </div>
      {onOpenCase && !caseId ? (
        <div className="cat-binding-miss">
          用例索引里没有这个函数 · 刷新后会出现跳转入口
        </div>
      ) : null}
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

export function BindingsView({
  group,
  onCopy,
  onOpenCase,
}: {
  group: DataGroup
  onCopy: (text: string, message: string) => void
  onOpenCase?: (caseId: string) => void
}) {
  if (!group.bindingsKnown) {
    return (
      <div className="cat-empty-block">
        当前引擎的 v2 分析结果不提供「用例 → 数据」引用关系，因此这里无法判断
        这组数据是否被测试引用。需要该信息时，在引擎侧把绑定关系加入分析结果。
      </div>
    )
  }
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
          onOpenCase={onOpenCase}
        />
      ))}
    </div>
  )
}

export function GitView({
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
    <div className="cat-detail-stack">
      <section className="cat-detail-section">
        <SectionHead title="Git 状态" />
        <GitFileSection
          path={group.path}
          state={group.git}
          draft={group.draft}
          onCopy={onCopy}
          showHeadline={false}
        />
      </section>
      <section className="cat-detail-section">
        <SectionHead
          title="提交历史"
          note={
            <span className="cat-section-note">按文件 · 最多 10 条</span>
          }
        />
        <GitHistoryList state={group.git} onCopy={onCopy} showLogCommand={false} />
      </section>
    </div>
  )
}
