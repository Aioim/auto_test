/**
 * Git 只读快照的类型。
 *
 * 数据由 sidecar 的 `workspace.git`（宿主 `git status` 事实）读取，页面只消费，
 * 不写回。粒度是
 * **文件**：同一文件里的多条
 * 用例、多个 YAML group 共享同一状态。
 */

export type GitLifecycle =
  | "merged"
  | "committed"
  | "staged"
  | "modified"
  | "untracked"
  | "deleted"
  | "ignored"
  | "conflict"
  | "missing"
  | "unavailable"

/** 筛选维度：已合入 / 待合并 / 未提交 / 已忽略。 */
export type GitFilter = "merged" | "committed" | "unsubmitted" | "ignored"

export interface GitCommit {
  sha: string
  short: string
  author: string
  at: string
  subject: string
}

export interface GitFileState {
  /** 项目相对路径（`tests/api/test_x.py`）。 */
  path: string
  lifecycle: GitLifecycle
  tracked: boolean
  /** HEAD 内容与远端默认分支一致；独立于 lifecycle，可同时为 true 且有本地改动。 */
  merged: boolean
  dirty: boolean
  staged: boolean
  /** `git status --porcelain=v2` 的 XY，或 `??` / `!!`。 */
  status: string
  /** 当前分支最后一次改该文件。 */
  head: GitCommit | null
  /** 远端默认分支最后一次改该文件。 */
  remote: GitCommit | null
  /** 当前分支的文件历史，最多 10 条。 */
  history: GitCommit[]
}

export interface GitRepoMeta {
  available: boolean
  error: string | null
  name: string
  url: string | null
  branch: string
  detached: boolean
  head: GitCommit | null
  upstream: string | null
  ahead: number
  behind: number
  /** 例如 `refs/remotes/origin/main`；没有远端时为 null。 */
  remoteRef: string | null
  remoteBranch: string | null
  /** 当前 HEAD 是否已经全部合入远端默认分支。 */
  headMerged: boolean
  /** 工作区是否有任何未提交改动（含未跟踪目录）。 */
  dirty: boolean
  /** 变更文件超过宿主上限被截断；页面必须明示。 */
  truncated?: boolean
  generatedAt: string
  gitVersion: string | null
}

export interface GitIndex {
  repo: GitRepoMeta
  files: Record<string, GitFileState>
}

export interface GitFilterCounts {
  total: number
  merged: number
  committed: number
  unsubmitted: number
  ignored: number
  /** 快照里没有该文件（索引过期 / Git 不可用 / 文件缺失）。 */
  unindexed: number
}
