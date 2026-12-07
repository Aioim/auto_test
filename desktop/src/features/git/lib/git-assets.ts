/**
 * Git 快照的派生层。
 *
 * 生成文件只存事实；标签、颜色、筛选归类、路径映射都在这里，
 * 保证用例页与测试数据页用的是同一套判定。
 */

import { GIT_INDEX } from "../data/git-index"
import type {
  GitFileState,
  GitFilter,
  GitFilterCounts,
  GitIndex,
  GitLifecycle,
} from "../types"

export const GIT_REPO = GIT_INDEX.repo
export const GIT_FILES = GIT_INDEX.files
export const GIT_REGEN_COMMAND =
  "cd engine && .venv\\Scripts\\python scripts/export_git_status.py"

/** 编译期快照的浅拷贝：`resetActiveGitIndex()` 靠它回滚就地覆盖。 */
const BUNDLED_REPO = { ...GIT_REPO }
const BUNDLED_FILES = { ...GIT_FILES }

/**
 * 用运行时快照替换 Git 数据（`reload_snapshot` 成功后由快照 store 调用）。
 *
 * 就地覆盖 `GIT_REPO` / `GIT_FILES` 而不是重新导出一对新常量：这两个对象被导航
 * 徽标、仓库 chip、Git 详情面板等十余处直接引用，逐处改成函数调用只会增加噪声。
 * 快照是全局单例，页面重渲染由快照版本驱动，因此就地更新是安全的。
 */
export function setActiveGitIndex(index: GitIndex): void {
  for (const path of Object.keys(GIT_FILES)) delete GIT_FILES[path]
  Object.assign(GIT_FILES, index.files)
  Object.assign(GIT_REPO, index.repo)
}

/** 丢弃运行时 Git 快照，回到打包进 bundle 的那份。 */
export function resetActiveGitIndex(): void {
  for (const path of Object.keys(GIT_FILES)) delete GIT_FILES[path]
  Object.assign(GIT_FILES, BUNDLED_FILES)
  Object.assign(GIT_REPO, BUNDLED_REPO)
}

/** 超过这个时长就提示快照可能过期；只影响提示，不篡改状态。 */
export const GIT_SNAPSHOT_MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000

/** `refs/remotes/origin/main` → `origin/main`；没有远端时返回空串。 */
export function gitRemoteLabel(): string {
  if (!GIT_REPO.remoteRef) return ""
  return GIT_REPO.remoteRef.replace(/^refs\/remotes\//, "")
}

export const GIT_FILTER_ORDER: GitFilter[] = [
  "merged",
  "committed",
  "unsubmitted",
  "ignored",
]

export const GIT_FILTER_LABEL: Record<GitFilter, string> = {
  merged: "已合入",
  committed: "待合并",
  unsubmitted: "未提交",
  ignored: "已忽略",
}

export const GIT_LIFECYCLE_LABEL: Record<GitLifecycle, string> = {
  merged: "已合入",
  committed: "待合并",
  staged: "已暂存",
  modified: "有改动",
  untracked: "未提交",
  deleted: "已删除",
  ignored: "已忽略",
  conflict: "有冲突",
  missing: "文件缺失",
  unavailable: "Git 不可用",
}

export type GitTone =
  | "success"
  | "info"
  | "violet"
  | "warning"
  | "critical"
  | "muted"

export const GIT_LIFECYCLE_TONE: Record<GitLifecycle, GitTone> = {
  merged: "success",
  committed: "info",
  staged: "violet",
  modified: "warning",
  untracked: "warning",
  deleted: "critical",
  ignored: "muted",
  conflict: "critical",
  missing: "muted",
  unavailable: "muted",
}

function normalize(path: string): string {
  return path.replace(/\\/g, "/").replace(/^\.?\//, "")
}

/** 用例文件（相对 engine/）→ 仓库相对路径。 */
export function repoPathOfCase(file: string): string {
  return repoPathOfTestFile(file)
}

/** 测试文件（相对 engine/）→ 仓库相对路径。 */
export function repoPathOfTestFile(file: string): string {
  const path = normalize(file)
  return path.startsWith("engine/") ? path : `engine/${path}`
}

/** yaml_data 的 file（相对 test_data/test_cases/）→ 仓库相对路径。 */
export function repoPathOfDataFile(file: string): string {
  const path = normalize(file)
  if (path.startsWith("engine/")) return path
  if (path.startsWith("test_data/")) return `engine/${path}`
  if (path.startsWith("test_cases/")) return `engine/test_data/${path}`
  return `engine/test_data/test_cases/${path}`
}

/** DataGroup.path 已经是仓库相对路径；这里兼容旧值。 */
export function repoPathOfDataGroup(path: string): string {
  return repoPathOfDataFile(path)
}

/** 按仓库路径查 Git 状态；兼容带/不带 engine 前缀的两种写法。 */
export function gitStateOf(
  path: string,
  files: Record<string, GitFileState> = GIT_FILES
): GitFileState | null {
  const normalized = normalize(path)
  const candidates = [normalized]
  if (normalized.startsWith("engine/")) {
    candidates.push(normalized.slice("engine/".length))
  } else {
    candidates.push(`engine/${normalized}`)
  }
  for (const candidate of candidates) {
    const found = files[candidate]
    if (found) return found
  }
  return null
}

export function isUnsubmitted(state: GitFileState | null): boolean {
  if (!state) return false
  return (
    state.lifecycle === "staged" ||
    state.lifecycle === "modified" ||
    state.lifecycle === "untracked" ||
    state.lifecycle === "deleted" ||
    state.lifecycle === "conflict"
  )
}

/** 独立维度匹配：已合入的文件也可以同时命中“未提交”。 */
export function matchesGitFilter(
  state: GitFileState | null,
  filter: GitFilter
): boolean {
  if (!state) return false
  switch (filter) {
    case "merged":
      return state.merged
    case "committed":
      return state.lifecycle === "committed"
    case "unsubmitted":
      return isUnsubmitted(state)
    case "ignored":
      return state.lifecycle === "ignored"
  }
}

export function countGitFilters(
  states: (GitFileState | null)[]
): GitFilterCounts {
  const counts: GitFilterCounts = {
    total: states.length,
    merged: 0,
    committed: 0,
    unsubmitted: 0,
    ignored: 0,
    unindexed: 0,
  }
  for (const state of states) {
    if (!state || state.lifecycle === "missing" || state.lifecycle === "unavailable") {
      counts.unindexed += 1
      continue
    }
    if (state.merged) counts.merged += 1
    if (state.lifecycle === "committed") counts.committed += 1
    if (isUnsubmitted(state)) counts.unsubmitted += 1
    if (state.lifecycle === "ignored") counts.ignored += 1
  }
  return counts
}

/** 页面上的主徽标文案；null 区分“未收录”和“Git 不可用”。 */
export function gitStateLabel(state: GitFileState | null): string {
  if (!GIT_REPO.available) return "Git 不可用"
  if (!state) return "未收录"
  return GIT_LIFECYCLE_LABEL[state.lifecycle]
}

export function gitStateTone(state: GitFileState | null): GitTone {
  if (!GIT_REPO.available || !state) return "muted"
  return GIT_LIFECYCLE_TONE[state.lifecycle]
}

/** `2026-12-04T18:20:00+08:00` → `12-04 18:20`。 */
export function formatGitDate(iso: string | null | undefined): string {
  if (!iso) return "—"
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(iso)
  if (!match) return iso
  return `${match[2]}-${match[3]} ${match[4]}:${match[5]}`
}

/** 快照时间的相对表达：`刚刚` / `12 分钟前` / `3 天前`。 */
export function formatGitRelative(
  iso: string | null | undefined,
  now: number = Date.now()
): string {
  if (!iso) return "—"
  const at = new Date(iso).getTime()
  if (!Number.isFinite(at)) return formatGitDate(iso)
  const diff = Math.max(0, now - at)
  const minute = 60_000
  const hour = 60 * minute
  const day = 24 * hour
  if (diff < minute) return "刚刚"
  if (diff < hour) return `${Math.floor(diff / minute)} 分钟前`
  if (diff < day) return `${Math.floor(diff / hour)} 小时前`
  if (diff < 7 * day) return `${Math.floor(diff / day)} 天前`
  return formatGitDate(iso)
}

/** 按浏览器本地时区格式化时间戳；用于 `toISOString()` 产生的 UTC 串。 */
export function formatGitClock(iso: string | null | undefined): string {
  if (!iso) return "—"
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return formatGitDate(iso)
  const pad = (value: number) => String(value).padStart(2, "0")
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(
    date.getHours()
  )}:${pad(date.getMinutes())}`
}

export function isGitSnapshotStale(
  iso: string | null | undefined,
  now: number = Date.now()
): boolean {
  if (!iso) return true
  const at = new Date(iso).getTime()
  if (!Number.isFinite(at)) return true
  return now - at > GIT_SNAPSHOT_MAX_AGE_MS
}

/** 列表里更紧凑的日期：`12-04`。 */
export function formatGitDay(iso: string | null | undefined): string {
  if (!iso) return "—"
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso)
  if (!match) return iso
  return `${match[2]}-${match[3]}`
}

export function gitStateTooltip(state: GitFileState | null): string {
  if (!GIT_REPO.available) {
    return GIT_REPO.error ?? "Git 不可用；请重新生成 Git 快照"
  }
  if (!state) {
    return "Git 快照未收录该文件；请重新生成 Git 快照后再看"
  }

  const lines: string[] = [GIT_LIFECYCLE_LABEL[state.lifecycle]]
  if (state.merged && state.lifecycle !== "merged") {
    lines.push(`已合入 ${gitRemoteLabel() || "远端默认分支"}，但还有本地改动`)
  } else if (state.merged) {
    lines.push(`已合入 ${gitRemoteLabel() || "远端默认分支"}`)
  } else if (state.lifecycle === "committed") {
    lines.push("已提交到当前分支，尚未合入远端默认分支")
  }
  if (state.head) {
    lines.push(`${state.head.short} · ${state.head.subject}`)
    lines.push(`${state.head.author} · ${formatGitDate(state.head.at)}`)
  } else {
    lines.push("该文件还没有 Git 提交历史")
  }
  if (state.status && state.status !== "..") {
    lines.push(`status: ${state.status}`)
  }
  lines.push("Git 状态按文件计算")
  return lines.join("\n")
}
