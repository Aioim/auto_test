import {
  PlusIcon,
  ShieldCheckIcon,
} from "lucide-react"

import { GitRepoChip } from "../../git/components/git-repo-chip"
import type { GitFilter, GitFilterCounts } from "../../git/types"
import { SOURCE_LABEL, sourceOf } from "../data/data-sources"
import type { DataSourceFilter } from "../types"

export type DataPageHeadProps = {
  env: DataSourceFilter
  checkingAll: boolean
  gitCounts: GitFilterCounts
  activeGit: GitFilter[]
  onToggleGit: (filter: GitFilter) => void
  onClearGit: () => void
  onShowUnsubmitted: () => void
  onEnvChange: (env: DataSourceFilter) => void
  onCheckAll: () => void
  onNew: () => void
  onCopy: (text: string, message: string) => void
}

const ENV_FILTERS: DataSourceFilter[] = ["all", "beta", "alpha", "prod"]

export function DataPageHead({
  env,
  checkingAll,
  gitCounts,
  activeGit,
  onToggleGit,
  onClearGit,
  onShowUnsubmitted,
  onEnvChange,
  onCheckAll,
  onNew,
  onCopy,
}: DataPageHeadProps) {
  return (
    <div className="cat-page-head">
      <h1 className="cat-page-title">测试数据</h1>
      <div className="cat-page-actions">
        <GitRepoChip
          scopeLabel="个数据组"
          counts={gitCounts}
          activeGit={activeGit}
          onToggleGit={onToggleGit}
          onClearGit={onClearGit}
          onShowUnsubmitted={onShowUnsubmitted}
          onCopy={onCopy}
        />

        <span className="cat-env-label">环境</span>
        <div className="cat-env-switch" role="group" aria-label="数据来源环境">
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
                className={env === name ? "active" : undefined}
                title={title}
                onClick={() => onEnvChange(name)}
              >
                {SOURCE_LABEL[name]}
              </button>
            )
          })}
        </div>

        <button
          type="button"
          className="cat-btn cat-btn-outline"
          disabled={checkingAll}
          title="按 YAML 规则重新校验全部数据组"
          onClick={onCheckAll}
        >
          <ShieldCheckIcon
            className={checkingAll ? "cat-spinning" : undefined}
            aria-hidden="true"
          />
          校验
        </button>

        <button
          type="button"
          className="cat-btn cat-btn-primary"
          onClick={onNew}
        >
          <PlusIcon aria-hidden="true" />
          新增数据组
        </button>
      </div>
    </div>
  )
}
