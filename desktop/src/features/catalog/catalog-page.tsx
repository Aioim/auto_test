import * as React from "react"
import { toast as sonnerToast } from "sonner"

import { DataAiPanel } from "./components/data-ai-panel"
import { DataDetailSheet } from "./components/data-detail-sheet"
import { DataFileTree } from "./components/data-file-tree"
import { DataFooter } from "./components/data-footer"
import { DataPageHead } from "./components/data-page-head"
import { DataTable, type DataRowAction } from "./components/data-table"
import { DataToolbar } from "./components/data-toolbar"
import { NewGroupDialog } from "./components/new-group-dialog"
import { SOURCE_LABEL } from "./data/data-sources"
import { createTestDataIndex } from "./data/test-data-index"
import type { DataAiSummary } from "./data/test-data-ai"
import {
  GIT_REPO,
  countGitFilters,
  formatGitClock,
  formatGitDate,
} from "../git/lib/git-assets"
import type { GitFilter } from "../git/types"
import { copyText } from "../cases/lib/clipboard"
import {
  countsOf,
  fileNodes,
  inSource,
  isBound,
  isFiltered,
  issueTotals,
  rowsOf,
  treeEntries,
  visibleGroups,
} from "./lib/data-filters"
import { analyzeGroup, withIssues } from "./lib/data-issues"
import { buildIndexExport } from "./lib/data-export"
import { buildGroupYaml } from "./lib/yaml-source"
import type {
  DataFilters,
  DataGroup,
  DataSourceFilter,
  DataSourceKey,
  DetailTab,
  DraftGroupInput,
} from "./types"
import "./catalog-page.css"

const INITIAL_FILTERS: DataFilters = {
  tab: "all",
  q: "",
  file: null,
  group: null,
  fields: [],
  secretsOnly: false,
  git: [],
  sort: "file",
}

const INITIAL_TREE_KEYS = [
  "dir:login",
  "file:api_user_cases.yaml",
  "file:login/login_cases.yaml",
  "file:login/login_page.yaml",
  "file:test_cases.yaml",
]

export type DataCatalogPageProps = {
  /** 页面常驻挂载，只有可见页响应全局快捷键与 body class。 */
  active: boolean
  aiOpen: boolean
  onAiOpenChange: (open: boolean) => void
  settingsOpen: boolean
  onOpenSettings: () => void
  env: DataSourceFilter
  onEnvChange: (env: DataSourceFilter) => void
  /** 回填侧栏计数，保证导航数字与列表同源。 */
  onCountChange: (count: number) => void
  /** 从用例页跳转过来的定位目标（文件 + group）。 */
  focus?: { file: string; group: string } | null
}

export default function DataCatalogPage({
  active,
  aiOpen,
  onAiOpenChange,
  settingsOpen,
  onOpenSettings,
  env,
  onEnvChange,
  onCountChange,
  focus,
}: DataCatalogPageProps) {
  const [groups, setGroups] = React.useState<DataGroup[]>(() =>
    createTestDataIndex()
  )
  const [filters, setFilters] = React.useState<DataFilters>(INITIAL_FILTERS)
  const [expanded, setExpanded] = React.useState<Set<string>>(
    () => new Set(INITIAL_TREE_KEYS)
  )

  const [activeId, setActiveId] = React.useState<string | null>(null)
  const [detailOpen, setDetailOpen] = React.useState(false)
  const [detailTab, setDetailTab] = React.useState<DetailTab>("overview")

  const [newOpen, setNewOpen] = React.useState(false)
  const [checkingAll, setCheckingAll] = React.useState(false)
  const [checkedAt, setCheckedAt] = React.useState<string | null>(null)

  const searchRef = React.useRef<HTMLInputElement>(null)
  const timers = React.useRef<number[]>([])

  const notify = React.useCallback(
    (message: string, kind?: "warn") => {
      if (kind === "warn") sonnerToast.warning(message)
      else sonnerToast.success(message)
    },
    []
  )

  const schedule = React.useCallback((fn: () => void, ms: number) => {
    const id = window.setTimeout(fn, ms)
    timers.current.push(id)
    return id
  }, [])

  React.useEffect(
    () => () => {
      timers.current.forEach((id) => window.clearTimeout(id))
      timers.current = []
    },
    []
  )

  const scoped = React.useMemo(
    () => groups.filter((group) => inSource(group, env)),
    [groups, env]
  )

  // 用例页点「在测试数据中查看」时定位到具体 group：同步筛选、展开树、打开详情。
  // focus 是父级每次跳转新建的对象，identity 变化即表示"又跳了一次"。
  React.useEffect(() => {
    if (!focus) return
    const { file, group } = focus
    const dirNode = file.includes("/") ? `dir:${file.split("/")[0]}` : null
    setFilters((prev) => ({
      ...prev,
      tab: "all",
      q: "",
      file,
      // filters.group 用的是 group id（file#group），不是裸 group 名。
      group: `${file}#${group}`,
      fields: [],
      secretsOnly: false,
      git: [],
    }))
    setExpanded((prev) => {
      const next = new Set(prev)
      next.add(`file:${file}`)
      if (dirNode) next.add(dirNode)
      return next
    })
    setActiveId(`${file}#${group}`)
    setDetailTab("overview")
    setDetailOpen(true)
  }, [focus])

  const counts = React.useMemo(() => countsOf(groups, env), [groups, env])
  const visible = React.useMemo(
    () => visibleGroups(groups, filters, env),
    [groups, filters, env]
  )
  const files = React.useMemo(() => fileNodes(scoped), [scoped])
  const tree = React.useMemo(() => treeEntries(scoped), [scoped])

  const activeGroup =
    groups.find((group) => group.id === activeId) ?? null
  // 从 AI 面板打开的详情可能被当前筛选排除：回退到全量做翻页上下文，
  // 避免详情显示 "0 / N"、上一条/下一条全禁用；表格筛选保持不变。
  const activeInVisible = activeGroup
    ? visible.some((group) => group.id === activeGroup.id)
    : false
  const navigationGroups = activeInVisible
    ? visible
    : visibleGroups(groups, { ...INITIAL_FILTERS, sort: filters.sort }, env)
  const activeIndex = activeGroup
    ? navigationGroups.findIndex((group) => group.id === activeGroup.id)
    : -1

  const checkedLabel = checkedAt
    ? `校验 ${formatGitClock(checkedAt)} · ${
        GIT_REPO.available
          ? `Git 快照 · ${formatGitDate(GIT_REPO.generatedAt)}`
          : "Git 不可用"
      }`
    : GIT_REPO.available
      ? `Git 快照 · ${formatGitDate(GIT_REPO.generatedAt)}`
      : "Git 不可用"
  // 与用例页一致：Git 计数跟随“除 Git 外的当前筛选”，勾选 Git 时数字不跳。
  const gitScope = React.useMemo(
    () =>
      visibleGroups(groups, { ...filters, git: [] }, env).filter(
        (group) => !group.draft
      ),
    [env, filters, groups]
  )
  const gitCounts = React.useMemo(
    () => countGitFilters(gitScope.map((group) => group.git)),
    [gitScope]
  )
  const contextLabel = activeGroup
    ? activeGroup.id
    : filters.file
      ? filters.file
      : "全部数据组"

  const aiSummary = React.useMemo<DataAiSummary>(() => {
    return {
      groups: counts.all,
      rows: rowsOf(scoped),
      bound: counts.bound,
      orphan: counts.orphan,
      issueGroups: counts.issue,
      prodGroups: groups.filter((group) => group.sources.includes("prod")).length,
      orphanIds: scoped.filter((group) => !isBound(group)).map((group) => group.id),
      prodIds: groups
        .filter((group) => group.sources.includes("prod"))
        .map((group) => group.id),
    }
  }, [counts, groups, scoped])

  const focusSearch = React.useCallback(() => {
    const input = searchRef.current
    if (!input) return
    input.focus()
    input.select()
  }, [])

  // 切回本页时把焦点移入搜索框：旧页的触发按钮已 display:none，焦点会落到 body。
  const hasBeenInactive = React.useRef(false)
  React.useEffect(() => {
    if (!active) {
      hasBeenInactive.current = true
      return
    }
    if (hasBeenInactive.current) focusSearch()
  }, [active, focusSearch])

  const focusRow = React.useCallback((id: string | null) => {
    if (!id) {
      searchRef.current?.focus()
      return
    }
    const row = document.querySelector<HTMLElement>(
      `tr[data-group-id="${CSS.escape(id)}"]`
    )
    // 目标行不在当前筛选结果里时退回搜索框，避免焦点落到 body。
    ;(row ?? searchRef.current)?.focus()
  }, [])

  const syncActive = React.useCallback(
    (rows: DataGroup[]) => {
      if (!activeId) return
      if (rows.some((group) => group.id === activeId)) return
      if (!rows.length) {
        setDetailOpen(false)
        setActiveId(null)
        return
      }
      setActiveId(rows[0].id)
      setDetailTab("overview")
    },
    [activeId]
  )

  const applyFilters = React.useCallback(
    (patch: Partial<DataFilters>) => {
      const next = { ...filters, ...patch }
      setFilters(next)
      syncActive(visibleGroups(groups, next, env))
    },
    [env, filters, groups, syncActive]
  )

  const clearAll = () => {
    const next: DataFilters = { ...INITIAL_FILTERS, sort: filters.sort }
    setFilters(next)
    syncActive(visibleGroups(groups, next, env))
  }

  const toggleField = (field: string) => {
    applyFilters({
      fields: filters.fields.includes(field)
        ? filters.fields.filter((item) => item !== field)
        : [...filters.fields, field],
    })
  }

  const toggleGit = (filter: GitFilter) => {
    applyFilters({
      git: filters.git.includes(filter)
        ? filters.git.filter((item) => item !== filter)
        : [...filters.git, filter],
    })
  }

  const showUnsubmitted = () => {
    // 保留环境 / tab / 搜索 / 文件范围，只切换 Git 维度。
    applyFilters({ git: ["unsubmitted"] })
  }

  const clearGit = () => {
    applyFilters({ git: [] })
  }

  const emptyState = (() => {
    if (filters.git.length !== 1) return undefined
    const filter = filters.git[0]
    if (filter === "merged") {
      return {
        title: "没有已合入的数据组",
        hint: "当前筛选范围内还没有内容进入远端默认分支；engine/test_data 可能尚未提交。",
        actionLabel: "查看未提交",
        onAction: showUnsubmitted,
      }
    }
    if (filter === "committed") {
      return {
        title: "没有待合并的数据组",
        hint: "当前筛选范围内没有“已提交但未合入”的 YAML 文件。",
        actionLabel: "查看未提交",
        onAction: showUnsubmitted,
      }
    }
    if (filter === "ignored") {
      return {
        title: "没有已忽略的数据组",
        hint: "当前筛选范围内没有被 .gitignore 排除的 YAML 文件。",
        actionLabel: "清除 Git 筛选",
        onAction: clearGit,
      }
    }
    return {
      title: "没有未提交的数据组",
      hint: "当前筛选范围内的 YAML 文件都已提交；可以清除 Git 筛选查看全部。",
      actionLabel: "清除 Git 筛选",
      onAction: clearGit,
    }
  })()

  const changeEnv = (nextEnv: DataSourceFilter) => {
    if (env === nextEnv) return
    onEnvChange(nextEnv)
    setCheckedAt(null)
    syncActive(visibleGroups(groups, filters, nextEnv))
    if (nextEnv === "prod") {
      notify("已切换到 prod · 只读，禁止 UI 自动化", "warn")
    } else if (nextEnv === "all") {
      notify("已切换到全部来源")
    } else {
      notify(`已切换到 ${SOURCE_LABEL[nextEnv]}`)
    }
  }

  const expandForFile = React.useCallback((file: string) => {
    setExpanded((prev) => {
      const next = new Set(prev)
      next.add(`file:${file}`)
      const dirs = file.split("/").slice(0, -1)
      let prefix = ""
      dirs.forEach((part) => {
        prefix = prefix ? `${prefix}/${part}` : part
        next.add(`dir:${prefix}`)
      })
      return next
    })
  }, [])

  const selectFile = (file: string) => {
    applyFilters({ file: file || null, group: null })
    if (file) expandForFile(file)
  }

  const selectGroup = (group: DataGroup) => {
    applyFilters({ file: group.file, group: group.id })
    expandForFile(group.file)
  }

  const toggleTreeKey = (key: string) => {
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  const openGroup = (id: string) => {
    setActiveId(id)
    setDetailTab("overview")
    setDetailOpen(true)
  }

  const closeDetail = () => setDetailOpen(false)

  const stepGroup = (delta: number) => {
    if (activeIndex < 0) return
    const target = navigationGroups[activeIndex + delta]
    if (!target) return
    setActiveId(target.id)
    setDetailOpen(true)
    schedule(() => {
      const selector =
        delta > 0
          ? '[aria-label="下一个数据组"]:not([disabled])'
          : '[aria-label="上一个数据组"]:not([disabled])'
      const next =
        document.querySelector<HTMLButtonElement>(selector) ??
        document.querySelector<HTMLButtonElement>('[aria-label="关闭详情"]')
      next?.focus()
    }, 30)
  }

  const openBindings = () => {
    onAiOpenChange(false)
    const bound = scoped.find((group) => group.bindings.length > 0)
    if (!bound) {
      notify("当前来源下没有已绑定的数据组", "warn")
      return
    }
    setFilters({ ...INITIAL_FILTERS, sort: filters.sort })
    setActiveId(bound.id)
    setDetailTab("bindings")
    setDetailOpen(true)
  }

  const copy = React.useCallback(
    (text: string, message: string) => {
      void copyText(text).then((ok) => {
        if (ok) notify(message)
        else notify("复制失败，请手动选择文本", "warn")
      })
    },
    [notify]
  )

  const exportIndex = () => {
    if (!visible.length) {
      notify("当前筛选下没有可导出的数据组", "warn")
      return
    }
    copy(
      JSON.stringify(buildIndexExport(visible), null, 2),
      `已复制 ${visible.length} 个数据组的索引 JSON（不含参数值）`
    )
  }

  const runCheck = (id: string) => {
    if (checkingAll) {
      notify("校验正在进行中", "warn")
      return
    }
    const target = groups.find((group) => group.id === id)
    if (!target) return
    schedule(() => {
      const next = withIssues(target)
      const errors = next.issues.filter(
        (issue) => issue.level === "error"
      ).length
      setGroups((prev) =>
        prev.map((group) => (group.id === id ? next : group))
      )
      notify(
        next.issues.length
          ? `校验完成 · ${next.group} · ${
              errors
                ? `${errors} 个错误`
                : `${next.issues.length} 个告警`
            }`
          : `校验完成 · ${next.group} · 通过`,
        errors ? "warn" : undefined
      )
    }, 600)
  }

  const checkAll = () => {
    if (checkingAll) {
      notify("校验正在进行中", "warn")
      return
    }
    const totals = issueTotals(groups, env)
    setCheckingAll(true)
    schedule(() => {
      setGroups((prev) => prev.map((group) => withIssues(group)))
      setCheckingAll(false)
      setCheckedAt(new Date().toISOString())
      notify(
        `校验完成 · ${counts.all} 组 · ${totals.errors} 错误 / ${totals.warns} 告警`,
        totals.errors ? "warn" : undefined
      )
    }, 900)
  }

  const runRowAction = (id: string, action: DataRowAction) => {
    const group = groups.find((item) => item.id === id)
    if (!group) return
    if (action === "copy") {
      copy(group.id, "已复制 file#group")
      return
    }
    if (action === "yaml") {
      copy(buildGroupYaml(group), "已复制 YAML（凭据已遮罩）")
      return
    }
    if (action === "check") {
      runCheck(id)
      return
    }
    if (action === "copy-path") {
      copy(group.path, "已复制文件路径")
      return
    }
    if (action === "log") {
      copy(
        `git log --follow -n 20 -- "${group.path}"`,
        "已复制 git log 命令（在仓库根执行）"
      )
      return
    }
    setActiveId(id)
    setDetailTab(action === "rows" ? "rows" : "bindings")
    setDetailOpen(true)
  }

  const createGroup = (input: DraftGroupInput) => {
    const position =
      Math.max(
        0,
        ...groups.filter((group) => group.file === input.file).map((g) => g.position)
      ) + 1
    const sources: DataSourceKey[] =
      env === "beta" || env === "alpha"
        ? [...new Set([...input.sources, env])]
        : input.sources
    const rows = Array.from({ length: input.rows }, (_, index) => ({
      id: `${input.group}#${index}`,
      index,
      label: `${input.group}_${index}`,
      values: Object.fromEntries(
        input.fields.map((field) => [field, field === "desc" ? "" : null])
      ) as Record<string, unknown>,
    }))
    const draft: DataGroup = {
      id: `${input.file}#${input.group}`,
      file: input.file,
      path: `engine/test_data/test_cases/${input.file}`,
      group: input.group,
      position,
      form: "list",
      desc: input.desc,
      rows,
      fields: input.fields,
      bindings: [],
      issues: [],
      sources,
      git: null,
      draft: true,
    }
    const next = { ...draft, issues: analyzeGroup(draft) }
    setGroups((prev) => [next, ...prev])
    expandForFile(input.file)
    setFilters({ ...INITIAL_FILTERS, sort: filters.sort })
    setActiveId(next.id)
    setDetailTab("overview")
    setDetailOpen(true)
    setNewOpen(false)
    // prod 只读：草稿不写生产，切到 beta 查看更符合预期。
    if (env === "prod") onEnvChange("beta")
    notify(
      env === "prod"
        ? `已创建 YAML 草稿 ${next.id} · 已切到 beta（prod 只读）`
        : `已创建 YAML 草稿 ${next.id} · 尚未提交到 Git`
    )
  }

  React.useEffect(() => {
    if (!active) return
    document.body.classList.toggle("catalog-sheet-open", detailOpen)
    document.body.classList.toggle("catalog-ai-open", aiOpen)
    return () => {
      document.body.classList.remove("catalog-sheet-open")
      document.body.classList.remove("catalog-ai-open")
    }
  }, [active, aiOpen, detailOpen])

  // 外壳的侧栏计数只消费页面数据，避免导航里再写死一份。
  React.useEffect(() => {
    onCountChange(groups.length)
  }, [groups.length, onCountChange])

  React.useEffect(() => {
    // 页面常驻后台，只有可见时才响应全局快捷键，避免和用例页抢键。
    if (!active) return

    const onKeyDown = (event: KeyboardEvent) => {
      // 组合输入 / 已被弹层处理过的按键不再参与全局快捷键。
      if (event.isComposing || event.keyCode === 229) return
      if (event.defaultPrevented) return

      const target = event.target as HTMLElement | null
      const editable =
        target?.tagName === "INPUT" ||
        target?.tagName === "TEXTAREA" ||
        target?.tagName === "SELECT" ||
        target?.isContentEditable
      const ctrlOrMeta = event.ctrlKey || event.metaKey

      if (event.key === "Escape") {
        if (settingsOpen) return
        if (newOpen) {
          setNewOpen(false)
          return
        }
        if (detailOpen) {
          setDetailOpen(false)
          return
        }
        if (aiOpen) {
          const panel = document.getElementById("catalog-ai-panel")
          if (panel?.contains(document.activeElement)) {
            onAiOpenChange(false)
            return
          }
        }
        return
      }

      if (
        !ctrlOrMeta &&
        event.key === "/" &&
        !editable &&
        !detailOpen &&
        !newOpen &&
        !settingsOpen
      ) {
        event.preventDefault()
        focusSearch()
        return
      }

      if (!ctrlOrMeta || event.altKey) return

      if (event.key === ",") {
        event.preventDefault()
        if (!detailOpen && !newOpen && !settingsOpen) onOpenSettings()
        return
      }

      if (event.key.toLowerCase() === "k") {
        event.preventDefault()
        if (!detailOpen && !newOpen && !settingsOpen) focusSearch()
        return
      }

      if (event.key.toLowerCase() === "j") {
        event.preventDefault()
        if (!detailOpen && !newOpen && !settingsOpen) {
          onAiOpenChange(!aiOpen)
        }
      }
    }

    window.addEventListener("keydown", onKeyDown)
    return () => window.removeEventListener("keydown", onKeyDown)
  }, [
    active,
    aiOpen,
    detailOpen,
    focusSearch,
    newOpen,
    onAiOpenChange,
    onOpenSettings,
    settingsOpen,
  ])

  return (
    <>
      <div
        className="cat-page cat-page-embedded"
        data-ai-open={active && aiOpen}
        data-sheet-open={active && detailOpen}
      >
        <div className="cat-shell">
          <main className="cat-main">
            <div className="cat-content">
              <DataPageHead
                env={env}
                checkingAll={checkingAll}
                gitCounts={gitCounts}
                activeGit={filters.git}
                onToggleGit={toggleGit}
                onClearGit={clearGit}
                onShowUnsubmitted={showUnsubmitted}
                onEnvChange={changeEnv}
                onCheckAll={checkAll}
                onNew={() => setNewOpen(true)}
                onCopy={copy}
              />

              <section className="cat-panel" aria-label="测试数据">
                <DataToolbar
                  groups={scoped}
                  filters={filters}
                  counts={counts}
                  gitCounts={gitCounts}
                  searchRef={searchRef}
                  onTabChange={(tab) => applyFilters({ tab })}
                  onSearchChange={(q) => applyFilters({ q })}
                  onToggleField={toggleField}
                  onToggleSecrets={() =>
                    applyFilters({ secretsOnly: !filters.secretsOnly })
                  }
                  onToggleGit={toggleGit}
                  onSortChange={(sort) => applyFilters({ sort })}
                  onClearAll={clearAll}
                />

                <div className="cat-panel-body">
                  <DataFileTree
                    entries={tree}
                    file={filters.file}
                    groupId={filters.group}
                    expanded={expanded}
                    onToggle={toggleTreeKey}
                    onSelectFile={selectFile}
                    onSelectGroup={selectGroup}
                  />

                  <div className="cat-table-col">
                    <DataTable
                      groups={visible}
                      env={env}
                      activeId={activeId}
                      onRowClick={openGroup}
                      onRowAction={runRowAction}
                      onClearFilters={clearAll}
                      emptyState={emptyState}
                    />
                    <DataFooter
                      env={env}
                      checkedLabel={checkedLabel}
                      total={counts.all}
                      rows={rowsOf(scoped)}
                      visibleCount={visible.length}
                      visibleRows={rowsOf(visible)}
                      orphanCount={counts.orphan}
                      filtered={isFiltered(filters)}
                      onReport={() => {
                        applyFilters({ tab: "issue" })
                        notify(
                          `已筛出 ${counts.issue} 个有校验问题的数据组`
                        )
                      }}
                      onExport={exportIndex}
                    />
                  </div>
                </div>
              </section>
            </div>

            <DataAiPanel
              open={active && aiOpen}
              env={env}
              contextLabel={contextLabel}
              summary={aiSummary}
              onClose={() => onAiOpenChange(false)}
              onOpenBindings={openBindings}
              onToast={notify}
              onCopy={copy}
            />
          </main>
        </div>
      </div>

      {active && newOpen ? (
        <NewGroupDialog
          open
          onOpenChange={setNewOpen}
          files={files.map((node) => ({ file: node.file, path: node.path }))}
          onCreate={createGroup}
          onToast={notify}
        />
      ) : null}

      <DataDetailSheet
        open={active && detailOpen && Boolean(activeGroup)}
        onOpenChange={(open) => {
          if (!open) closeDetail()
        }}
        group={activeGroup}
        env={env}
        tab={detailTab}
        onTabChange={setDetailTab}
        index={activeIndex}
        total={navigationGroups.length}
        canPrev={activeIndex > 0}
        canNext={
          activeIndex >= 0 && activeIndex < navigationGroups.length - 1
        }
        onPrev={() => stepGroup(-1)}
        onNext={() => stepGroup(1)}
        onRestoreFocus={() => focusRow(activeId)}
        onCopy={copy}
        onRunCheck={() => {
          if (activeGroup) runCheck(activeGroup.id)
        }}
      />
    </>
  )
}
