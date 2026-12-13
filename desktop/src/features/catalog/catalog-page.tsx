import * as React from "react"
import { InfoIcon, PlusIcon } from "lucide-react"
import { toast as sonnerToast } from "sonner"

import { PaneResizer } from "@/components/pane-resizer"
import { useDebouncedValue } from "@/lib/use-debounced-value"
import { DataAiPanel } from "./components/data-ai-panel"
import { DataDetailPanel } from "./components/data-detail-panel"
import { DataFileTree } from "./components/data-file-tree"
import { DataFooter } from "./components/data-footer"
import { DataPageHead, DataSnapshotChip } from "./components/data-page-head"
import { DataTable } from "./components/data-table"
import { DataToolbar, DataFacetBar } from "./components/data-toolbar"
import { DataYamlPanel } from "./components/data-yaml-panel"
import { NewGroupDialog } from "./components/new-group-dialog"
import { resolveActiveGroup } from "./lib/active-group"
import { createTestDataIndex } from "./lib/data-index"
import type { DataAiSummary } from "./data/test-data-ai"
import { countGitFilters, matchesGitFilter } from "../git/lib/git-assets"
import {
  getWorkspaceState,
  refreshWorkspace,
  useWorkspaceState,
} from "../workspace/store"
import { selectDataGroups } from "../workspace/store-core"
import { GitRepoChip } from "../git/components/git-repo-chip"
import type { GitFilter } from "../git/types"
import { copyText } from "../cases/lib/clipboard"
import {
  countsOf,
  fileNodes,
  inSource,
  isBound,
  isFiltered,
  rowsOf,
  treeEntries,
  visibleGroups,
} from "./lib/data-filters"
import { withIssues } from "./lib/data-issues"
import { buildIndexExport } from "./lib/data-export"
import { ensureGroupRows } from "./lib/rows-cache"
import { buildGroupYaml } from "./lib/yaml-source"
import type {
  DataFilters,
  DataGroup,
  DataSourceFilter,
  DataSourceKey,
  DataTreeEntry,
  DetailTab,
  DraftGroupInput,
} from "./types"
import "./catalog-page.css"

const MODULE_WIDTH_KEY = "catalog-module-width"
const MODULE_COLLAPSED_KEY = "catalog-module-collapsed-v1"
const MODULE_WIDTH_MIN = 160
const MODULE_WIDTH_MAX = 320

const CODE_SHARE_KEY = "catalog-code-share"
const NAV_SHARE_KEY = "catalog-nav-share"
const CODE_SHARE_MIN = 0.2
const CODE_SHARE_MAX = 0.55
const NAV_SHARE_MIN = 0.2
const NAV_SHARE_MAX = 0.78
const CODE_WIDTH_MIN = 240
const NAV_AREA_WIDTH_MIN = 340
const NAV_WIDTH_MIN = 240
const DETAIL_WIDTH_MIN = 240

const INITIAL_FILTERS: DataFilters = {
  tab: "all",
  q: "",
  file: null,
  fields: [],
  secretsOnly: false,
  git: [],
  sort: "file",
}

function readNumber(key: string, min: number, max: number): number | null {
  if (typeof window === "undefined") return null
  try {
    const raw = window.localStorage.getItem(key)
    if (!raw) return null
    const value = Number(raw)
    if (!Number.isFinite(value)) return null
    return Math.max(min, Math.min(max, value))
  } catch {
    return null
  }
}

function readBool(key: string, fallback: boolean): boolean {
  if (typeof window === "undefined") return fallback
  try {
    const raw = window.localStorage.getItem(key)
    if (raw !== null) return raw === "1"
    return fallback
  } catch {
    return fallback
  }
}

/** 首次进入时按窗口宽度决定是否收起文件树；窄窗口下先给列表留宽度。 */
function readModuleCollapsed(): boolean {
  if (typeof window === "undefined") return false
  return readBool(MODULE_COLLAPSED_KEY, window.innerWidth < 1100)
}

function allDirKeys(entries: DataTreeEntry[]): string[] {
  const keys: string[] = []
  const walk = (list: DataTreeEntry[]) => {
    list.forEach((entry) => {
      if (entry.kind !== "dir") return
      keys.push(entry.key)
      walk(entry.children)
    })
  }
  walk(entries)
  return keys
}

export type DataCatalogPageProps = {
  /** 页面常驻挂载，只有可见页响应全局快捷键与 body class。 */
  active: boolean
  aiOpen: boolean
  onAiOpenChange: (open: boolean) => void
  settingsOpen: boolean
  onOpenSettings: () => void
  /** 回填侧栏计数，保证导航数字与列表同源。 */
  onCountChange: (count: number) => void
  /** 回填侧栏“仓库”分组：Git 快照 + 索引来源。 */
  onNavStatusChange: (node: React.ReactNode) => void
  /** 从用例页跳转过来的定位目标（文件 + group）。 */
  focus?: { file: string; group: string } | null
  /** 跳到用例管理页并选中该条用例（「引用测试」卡片用）。 */
  onOpenCase?: (caseId: string) => void
}

export default function DataCatalogPage({
  active,
  aiOpen,
  onAiOpenChange,
  settingsOpen,
  onOpenSettings,
  onCountChange,
  onNavStatusChange,
  focus,
  onOpenCase,
}: DataCatalogPageProps) {
  const workspaceState = useWorkspaceState()
  // 来源环境（全部 / beta / alpha / prod）的切换入口已从页头去掉，本页固定按
  // 全部来源聚合；不再有能把它切到 beta/prod 的状态，避免列表被隐藏筛选掏空。
  const env: DataSourceFilter = "all"
  // 草稿是本地状态（未落盘），workspace 投影是磁盘事实；分开存，推送不会吞掉草稿。
  const [drafts, setDrafts] = React.useState<DataGroup[]>([])
  const dataProjection = workspaceState.data
  const gitFiles = workspaceState.git?.files
  const dataRoot = dataProjection?.meta.dataRoot ?? ""
  const baseGroups = React.useMemo(
    () =>
      createTestDataIndex({
        groups: dataProjection?.groups ?? [],
        gitFiles: gitFiles ?? {},
        dataRoot,
      }),
    [dataProjection, gitFiles, dataRoot]
  )
  const [activeId, setActiveId] = React.useState<string | null>(null)
  // Persisted groups carry server-computed issues and no rows; drafts keep
  // their local rows and are validated here. No idle pass over every group.
  const groups = React.useMemo(
    () => [...drafts, ...baseGroups],
    [drafts, baseGroups]
  )
  const [filters, setFilters] = React.useState<DataFilters>(INITIAL_FILTERS)
  // 筛选的最新值：同一批次内连续改两次时，闭包里的 filters 是旧值，会互相覆盖。
  // 所有写入都先更新 ref 再 setState，这里再用 effect 兜住外部直接 setFilters
  // 的路径（不在渲染期写 ref）。
  const filtersRef = React.useRef(filters)
  React.useEffect(() => {
    filtersRef.current = filters
  }, [filters])
  const [expanded, setExpanded] = React.useState<Set<string>>(
    () => new Set(allDirKeys(treeEntries(baseGroups, dataRoot)))
  )
  // 上一批目录：区分「新出现的目录」（默认展开）与「用户折叠过的目录」（保持折叠）。
  const knownDirs = React.useRef<Set<string> | null>(null)

  const [detailTab, setDetailTab] = React.useState<DetailTab>("bindings")
  const [revealedId, setRevealedId] = React.useState<string | null>(null)
  const [locateSignal, setLocateSignal] = React.useState(0)

  const [newOpen, setNewOpen] = React.useState(false)

  const [moduleWidth, setModuleWidth] = React.useState<number | null>(() =>
    readNumber(MODULE_WIDTH_KEY, MODULE_WIDTH_MIN, MODULE_WIDTH_MAX)
  )
  const [moduleCollapsed, setModuleCollapsed] = React.useState<boolean>(
    readModuleCollapsed
  )
  const [codeShare, setCodeShare] = React.useState<number | null>(() =>
    readNumber(CODE_SHARE_KEY, CODE_SHARE_MIN, CODE_SHARE_MAX)
  )
  const [navShare, setNavShare] = React.useState<number | null>(() =>
    readNumber(NAV_SHARE_KEY, NAV_SHARE_MIN, NAV_SHARE_MAX)
  )

  const searchRef = React.useRef<HTMLInputElement>(null)
  const codeRef = React.useRef<HTMLDivElement>(null)
  const navAreaRef = React.useRef<HTMLDivElement>(null)
  const navRef = React.useRef<HTMLDivElement>(null)
  const handledFocus = React.useRef<DataCatalogPageProps["focus"]>(null)

  const notify = React.useCallback(
    (message: string, kind?: "warn") => {
      if (kind === "warn") sonnerToast.warning(message)
      else sonnerToast.success(message)
    },
    []
  )

  const copy = React.useCallback(
    (text: string, message: string) => {
      void copyText(text).then((ok) => {
        if (ok) notify(message)
        else notify("复制失败，请手动选择文本", "warn")
      })
    },
    [notify]
  )

  // 刷新回调要保持稳定，否则每次换选中项都会让快捷键监听重绑。
  // 用 effect 同步选中值到 ref，而不是在渲染期写 ref。
  const activeIdRef = React.useRef(activeId)
  React.useEffect(() => {
    activeIdRef.current = activeId
  }, [activeId])

  // 重新扫描是全局操作：cases/data/git 一起重建，页面只负责给反馈。
  const refreshAll = React.useCallback(async () => {
    const beforeVersion = getWorkspaceState().versions.data
    const result = await refreshWorkspace(["cases", "data", "git"])
    if (!result.ok) return
    const nextState = getWorkspaceState()
    const scanned = selectDataGroups(nextState)
    const files = nextState.data?.files ?? {}
    // 刷新后对账：选中的数据组若已从磁盘消失，退回当前列表首条并说明原因。
    // 放在事件里而不是 effect 里：只有刷新会改变 id 集合。
    const known = new Set(scanned.map((group) => `${group.file}#${group.group}`))
    const currentActive = activeIdRef.current
    if (currentActive && !known.has(currentActive)) {
      setActiveId(null)
      setRevealedId(null)
      notify("原选中数据组已不存在，已回到当前列表首条", "warn")
    }
    if (beforeVersion && beforeVersion === nextState.versions.data) {
      notify("已是最新 · 无变更")
      return
    }
    const rows = scanned.reduce((sum, group) => sum + group.rowCount, 0)
    notify(
      `已刷新 · ${Object.keys(files).length} 文件 / ${scanned.length} 组 / ${rows} 参数`
    )
  }, [notify])

  const scoped = React.useMemo(
    () => groups.filter((group) => inSource(group, env)),
    [groups, env]
  )

  const counts = React.useMemo(() => countsOf(groups, env), [groups, env])
  const searchQuery = useDebouncedValue(filters.q, 150)
  const visibleFilters = React.useMemo(
    () => (filters.q === searchQuery ? filters : { ...filters, q: searchQuery }),
    [filters, searchQuery]
  )
  // Compute the non-git view once: the git facet filters this list instead of
  // running the full filter+sort pipeline a second time.
  const baseVisible = React.useMemo(
    () => visibleGroups(groups, { ...visibleFilters, git: [] }, env),
    [groups, visibleFilters, env]
  )
  const visible = React.useMemo(() => {
    if (!visibleFilters.git.length) return baseVisible
    return baseVisible.filter((group) =>
      visibleFilters.git.some((filter) => matchesGitFilter(group.git, filter))
    )
  }, [baseVisible, visibleFilters.git])
  const files = React.useMemo(() => fileNodes(scoped), [scoped])
  const tree = React.useMemo(() => treeEntries(scoped, dataRoot), [scoped, dataRoot])

  // 重新扫描 / 切换来源后目录集合会变：新目录并入展开集合，已消失的 key 清掉，
  // 否则 Set 只增不减，用户折叠过的目录也会在下次刷新时被误展开。
  React.useEffect(() => {
    const paths = new Set(allDirKeys(tree))
    const before = knownDirs.current
    knownDirs.current = paths
    setExpanded((prev) => {
      const next = new Set<string>()
      for (const path of paths) {
        if (prev.has(path) || !before?.has(path)) next.add(path)
      }
      if (next.size === prev.size && [...next].every((path) => prev.has(path))) {
        return prev
      }
      return next
    })
  }, [tree])

  // 改名 / 文件暂时解析失败时不要退回「列表首条」：那会把正在编辑的 YAML 面板
  // 换到另一个文件（编辑器被卸载）。跟随规则见 lib/active-group.ts。
  const lastActiveGroup = React.useRef<{
    id: string
    group: DataGroup
  } | null>(null)
  const activeGroup = React.useMemo(
    () => resolveActiveGroup(groups, activeId, lastActiveGroup.current, visible[0] ?? null),
    [activeId, groups, visible]
  )
  React.useEffect(() => {
    if (activeGroup && activeId) {
      // 记住「这个 activeId 解析成了哪个对象」：连续改名时 activeId 不变，
      // 但对象已经换成新名字，下一次还能接着跟。
      lastActiveGroup.current = { id: activeId, group: activeGroup }
    }
  }, [activeGroup, activeId])
  const activeInVisible = activeGroup
    ? visible.some((group) => group.id === activeGroup.id)
    : false
  const navigationGroups = activeInVisible
    ? visible
    : visibleGroups(groups, { ...INITIAL_FILTERS, sort: filters.sort }, env)
  const activeGroupId = activeGroup?.id ?? null
  // Keep row callbacks stable: the table memoizes rows, so a new callback on
  // every selection would rerender every row just to move one highlight.
  const activeGroupIdRef = React.useRef<string | null>(activeGroupId)
  React.useEffect(() => {
    activeGroupIdRef.current = activeGroupId
  }, [activeGroupId])
  const activeIndex = activeGroup
    ? navigationGroups.findIndex((group) => group.id === activeGroup.id)
    : -1
  const reveal = activeGroupId ? revealedId === activeGroupId : false

  // 与用例页一致：Git 计数跟随“除 Git 外的当前筛选”，勾选 Git 时数字不跳。
  const gitScope = React.useMemo(
    () => baseVisible.filter((group) => !group.draft),
    [baseVisible]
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

  const expandDirsForFile = React.useCallback((file: string) => {
    setExpanded((prev) => {
      const next = new Set(prev)
      const dirs = file.split("/").slice(0, -1)
      let prefix = ""
      dirs.forEach((part) => {
        prefix = prefix ? `${prefix}/${part}` : part
        next.add(`dir:${prefix}`)
      })
      return next
    })
  }, [])

  // 切换 group 时同时收起「显示原文」，避免旧 group 的凭据状态带到新选择上。
  const activateGroup = React.useCallback((id: string | null) => {
    setActiveId(id)
    setRevealedId(null)
  }, [])

  // 用例页点「在测试数据中查看」时定位到具体 group：同步文件范围、展开树、选中。
  // focus 是父级每次跳转新建的对象，只能通过 effect 把外部导航意图落到页面状态；
  // 放到 rAF 里执行，避免在 effect 同步阶段触发级联渲染。
  React.useEffect(() => {
    if (!focus || handledFocus.current === focus) return
    handledFocus.current = focus
    const { file, group } = focus
    const frame = window.requestAnimationFrame(() => {
      const next: DataFilters = {
        ...filtersRef.current,
        tab: "all",
        q: "",
        file,
        fields: [],
        secretsOnly: false,
        git: [],
      }
      filtersRef.current = next
      setFilters(next)
      setRevealedId(null)
      expandDirsForFile(file)
      activateGroup(`${file}#${group}`)
      setDetailTab("bindings")
    })
    return () => window.cancelAnimationFrame(frame)
  }, [activateGroup, expandDirsForFile, focus])

  const syncActive = React.useCallback(
    (rows: DataGroup[]) => {
      if (activeId && rows.some((group) => group.id === activeId)) return
      if (!rows.length) {
        activateGroup(null)
        return
      }
      activateGroup(rows[0].id)
    },
    [activateGroup, activeId]
  )

  const commitFilters = React.useCallback(
    (next: DataFilters) => {
      filtersRef.current = next
      setFilters(next)
      setRevealedId(null)
      syncActive(visibleGroups(groups, next, env))
    },
    [env, groups, syncActive]
  )

  const applyFilters = React.useCallback(
    (patch: Partial<DataFilters>) => {
      commitFilters({ ...filtersRef.current, ...patch })
    },
    [commitFilters]
  )

  const clearAll = React.useCallback(() => {
    commitFilters({ ...INITIAL_FILTERS, sort: filtersRef.current.sort })
  }, [commitFilters])

  const clearFacets = React.useCallback(() => {
    // 状态已并入筛选层，清空时一起回到「全部」，否则弹层里看着干净、列表仍是子集。
    applyFilters({ tab: "all", fields: [], secretsOnly: false, git: [] })
  }, [applyFilters])

  const toggleField = (field: string) => {
    const current = filtersRef.current.fields
    applyFilters({
      fields: current.includes(field)
        ? current.filter((item) => item !== field)
        : [...current, field],
    })
  }

  const toggleGit = React.useCallback(
    (filter: GitFilter) => {
      const current = filtersRef.current.git
      applyFilters({
        git: current.includes(filter)
          ? current.filter((item) => item !== filter)
          : [...current, filter],
      })
    },
    [applyFilters]
  )

  const showUnsubmitted = React.useCallback(() => {
    // 保留环境 / tab / 搜索 / 文件范围，只切换 Git 维度。
    applyFilters({ git: ["unsubmitted"] })
  }, [applyFilters])

  const clearGit = React.useCallback(() => {
    applyFilters({ git: [] })
  }, [applyFilters])

  const emptyState = (() => {
    if (filters.git.length !== 1) return undefined
    const filter = filters.git[0]
    if (filter === "merged") {
      return {
        title: "没有已合入的数据组",
        hint: "当前筛选范围内还没有内容进入远端默认分支；test_data/ 可能尚未提交。",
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

  const selectFile = (file: string) => {
    applyFilters({ file: file || null })
    if (file) expandDirsForFile(file)
  }

  const toggleTreeKey = (key: string) => {
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  const selectRow = React.useCallback(
    (id: string) => {
      if (activeGroupIdRef.current === id) {
        setLocateSignal((value) => value + 1)
        return
      }
      activateGroup(id)
    },
    [activateGroup]
  )

  const openBindings = () => {
    onAiOpenChange(false)
    const bound = scoped.find((group) => group.bindings.length > 0)
    if (!bound) {
      notify("当前来源下没有已绑定的数据组", "warn")
      return
    }
    commitFilters({ ...INITIAL_FILTERS, sort: filtersRef.current.sort })
    activateGroup(bound.id)
    setDetailTab("bindings")
  }

  const stepGroup = (delta: number) => {
    if (activeIndex < 0) return
    const target = navigationGroups[activeIndex + delta]
    if (!target) return
    activateGroup(target.id)
  }

  const toggleReveal = () => {
    if (!activeGroup) return
    setRevealedId(reveal ? null : activeGroup.id)
  }

  const copyGroupYaml = React.useCallback(
    async (group: DataGroup, revealCredentials = false) => {
      // Rows are lazy; fetch them only when the snippet is actually copied.
      let rows = group.rows
      try {
        rows = await ensureGroupRows(group)
      } catch {
        notify("参数行加载失败，未复制 YAML", "warn")
        return
      }
      copy(
        buildGroupYaml({ ...group, rows }, { reveal: revealCredentials }),
        revealCredentials
          ? "已复制 YAML（含凭据原文）"
          : "已复制 YAML（凭据已遮罩）"
      )
    },
    [copy, notify]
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

  const createGroup = (input: DraftGroupInput) => {
    const position =
      Math.max(
        0,
        ...groups.filter((group) => group.file === input.file).map((g) => g.position)
      ) + 1
    // 来源固定为全部来源：新建草稿不再把当前环境并进 sources。
    const sources: DataSourceKey[] = input.sources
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
      path: dataRoot ? `${dataRoot}/${input.file}` : input.file,
      group: input.group,
      position,
      form: "list",
      desc: input.desc,
      rows,
      rowCount: rows.length,
      labels: rows.map((row) => row.label),
      secretPaths: [],
      fields: input.fields,
      bindings: [],
      bindingsKnown: false,
      issues: [],
      issuesReady: true,
      sources,
      git: null,
      draft: true,
    }
    const next = withIssues(draft)
    setDrafts((prev) => [next, ...prev])
    expandDirsForFile(input.file)
    commitFilters({ ...INITIAL_FILTERS, sort: filtersRef.current.sort })
    activateGroup(next.id)
    setDetailTab("bindings")
    setNewOpen(false)
    notify(`已创建 YAML 草稿 ${next.id} · 尚未提交到 Git`)
  }

  const resizeCode = React.useCallback((nextWidth: number) => {
    const total =
      (codeRef.current?.getBoundingClientRect().width ?? 0) +
      (navAreaRef.current?.getBoundingClientRect().width ?? 0)
    if (total <= 0) return
    setCodeShare(
      Math.max(CODE_SHARE_MIN, Math.min(CODE_SHARE_MAX, nextWidth / total))
    )
  }, [])

  const resizeNav = React.useCallback((nextWidth: number) => {
    const total = navAreaRef.current?.clientWidth ?? 0
    if (total <= 0) return
    setNavShare(
      Math.max(NAV_SHARE_MIN, Math.min(NAV_SHARE_MAX, nextWidth / total))
    )
  }, [])

  React.useEffect(() => {
    if (!active) return
    document.body.classList.toggle("catalog-ai-open", aiOpen)
    return () => document.body.classList.remove("catalog-ai-open")
  }, [active, aiOpen])

  // 模块宽度 / 收起 / 两处分隔条比例跨刷新保留。
  React.useEffect(() => {
    try {
      if (moduleWidth === null) {
        window.localStorage.removeItem(MODULE_WIDTH_KEY)
      } else {
        window.localStorage.setItem(MODULE_WIDTH_KEY, String(moduleWidth))
      }
    } catch {
      // 存储被禁用时只影响持久化，不影响当前布局。
    }
  }, [moduleWidth])

  React.useEffect(() => {
    try {
      window.localStorage.setItem(
        MODULE_COLLAPSED_KEY,
        moduleCollapsed ? "1" : "0"
      )
    } catch {
      // 同上。
    }
  }, [moduleCollapsed])

  React.useEffect(() => {
    try {
      if (codeShare === null) {
        window.localStorage.removeItem(CODE_SHARE_KEY)
      } else {
        window.localStorage.setItem(CODE_SHARE_KEY, String(codeShare))
      }
    } catch {
      // 同上。
    }
  }, [codeShare])

  React.useEffect(() => {
    try {
      if (navShare === null) {
        window.localStorage.removeItem(NAV_SHARE_KEY)
      } else {
        window.localStorage.setItem(NAV_SHARE_KEY, String(navShare))
      }
    } catch {
      // 同上。
    }
  }, [navShare])

  // 外壳的侧栏计数只消费页面数据，避免导航里再写死一份。
  React.useEffect(() => {
    onCountChange(groups.length)
  }, [groups.length, onCountChange])

  // 仓库状态（分支 / 未提交计数 / 索引来源）渲染到侧栏底部：它描述的是仓库与
  // 索引的现状，不属于本页操作，页头因此只剩标题、环境与工具栏。
  const navStatus = React.useMemo(
    () => (
      <>
        <GitRepoChip
          scopeLabel="个数据组"
          counts={gitCounts}
          fileCount={files.length}
          activeGit={filters.git}
          onToggleGit={toggleGit}
          onClearGit={clearGit}
          onShowUnsubmitted={showUnsubmitted}
          onCopy={copy}
          compact
        />
        <DataSnapshotChip
          env={env}
          fileCount={files.length}
          groupCount={counts.all}
          rowCount={rowsOf(scoped)}
          compact
          refreshing={workspaceState.refreshing}
          stale={Boolean(workspaceState.error)}
        />
      </>
    ),
    [
      clearGit,
      copy,
      counts.all,
      env,
      files.length,
      filters.git,
      gitCounts,
      scoped,
      showUnsubmitted,
      workspaceState.error,
      workspaceState.refreshing,
      toggleGit,
    ]
  )

  React.useEffect(() => {
    onNavStatusChange(navStatus)
  }, [navStatus, onNavStatusChange])

  // 选中行滚入视野由 DataTable 自己处理：虚拟滚动下目标行可能还没渲染，
  // 不能再靠 querySelector 找 DOM 行。

  // 切回本页时把焦点移入搜索框：旧页的触发按钮已 display:none，焦点会落到 body。
  const hasBeenInactive = React.useRef(false)
  React.useEffect(() => {
    if (!active) {
      hasBeenInactive.current = true
      return
    }
    if (hasBeenInactive.current) focusSearch()
  }, [active, focusSearch])

  React.useEffect(() => {
    // 页面常驻后台，只有可见时才响应全局快捷键，避免和用例页抢键。
    if (!active) return

    const onKeyDown = (event: KeyboardEvent) => {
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
        if (settingsOpen || newOpen) return
        if (aiOpen) {
          const panel = document.getElementById("catalog-ai-panel")
          if (panel?.contains(document.activeElement)) {
            onAiOpenChange(false)
          }
        }
        return
      }

      if (
        !ctrlOrMeta &&
        event.key === "/" &&
        !editable &&
        !newOpen &&
        !settingsOpen
      ) {
        event.preventDefault()
        focusSearch()
        return
      }

      if (!ctrlOrMeta || event.altKey) return

      // Ctrl+Shift+R 重新扫描全部数据；不用 Ctrl+R，避免与窗口/页面刷新混淆。
      if (event.shiftKey && event.key.toLowerCase() === "r") {
        event.preventDefault()
        if (!newOpen && !settingsOpen) void refreshAll()
        return
      }

      if (event.key === ",") {
        event.preventDefault()
        if (!newOpen && !settingsOpen) onOpenSettings()
        return
      }

      if (event.key.toLowerCase() === "k") {
        event.preventDefault()
        if (!newOpen && !settingsOpen) focusSearch()
        return
      }

      if (event.key.toLowerCase() === "j") {
        event.preventDefault()
        if (!newOpen && !settingsOpen) {
          onAiOpenChange(!aiOpen)
        }
      }
    }

    window.addEventListener("keydown", onKeyDown)
    return () => window.removeEventListener("keydown", onKeyDown)
  }, [
    active,
    aiOpen,
    focusSearch,
    newOpen,
    onAiOpenChange,
    onOpenSettings,
    refreshAll,
    settingsOpen,
  ])

  return (
    <>
      <div
        className="flex min-h-0 min-w-0 flex-1 gap-[3px] pr-1"
        data-ai-open={active && aiOpen}
      >
        {/* 壳层间距：块与块之间 3px，与窗口左（侧栏容器）/右（本行 pr-1）/下边 4px，顶部贴标题栏。 */}
        <div className="flex min-w-0 flex-1 flex-col pt-0 pb-1 pl-[3px]">
          {/* 页面标题与按钮和工具栏一起放进同一张卡片：之前标题行浮在卡片外，
           * 红框里的工具栏看着像「半截」，现在整块是一个面板。 */}
          <section
            aria-label="测试数据"
            className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-[6px] border border-border bg-background shadow-xs"
          >
            <DataPageHead>
              <DataToolbar
                groups={scoped}
                filters={filters}
                counts={counts}
                validationPending={0}
                gitCounts={gitCounts}
                searchRef={searchRef}
                onTabChange={(tab) => applyFilters({ tab })}
                onSearchChange={(q) => applyFilters({ q })}
                onToggleField={toggleField}
                onToggleSecrets={() =>
                  applyFilters({ secretsOnly: !filters.secretsOnly })
                }
                onToggleGit={toggleGit}
                onClearFacets={clearFacets}
                trailing={
                  <button
                    type="button"
                    className="inline-flex h-[30px] shrink-0 items-center gap-1.5 rounded-md bg-primary px-2.5 text-xs font-medium whitespace-nowrap text-primary-foreground shadow-xs transition-colors hover:bg-primary/90"
                    onClick={() => setNewOpen(true)}
                  >
                    <PlusIcon className="size-3.5" aria-hidden="true" />
                    新增数据组
                  </button>
                }
              />
            </DataPageHead>

            <DataFacetBar
              filters={filters}
              onTabChange={(tab) => applyFilters({ tab })}
              onToggleField={toggleField}
              onToggleSecrets={() =>
                applyFilters({ secretsOnly: !filters.secretsOnly })
              }
              onToggleGit={toggleGit}
              onClearAll={clearAll}
            />

            {workspaceState.available?.data === false ? (
              <div className="flex items-start gap-2 border-b border-border bg-muted/40 px-3 py-2 text-[11px] leading-relaxed text-muted-foreground">
                <InfoIcon className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
                <span>
                  当前引擎不提供测试数据（清单没有声明
                  <code className="mx-1">analysis.provides: data</code>
                  ）；这一页为空是预期行为。
                </span>
              </div>
            ) : null}

            <div className="flex min-h-0 flex-1">
              <DataFileTree
                entries={tree}
                file={filters.file}
                expanded={expanded}
                onToggle={toggleTreeKey}
                onSelectFile={selectFile}
                total={counts.all}
                width={moduleWidth}
                collapsed={moduleCollapsed}
                onWidthChange={setModuleWidth}
                onToggleCollapsed={() => setModuleCollapsed((value) => !value)}
              />

              <div className="flex min-h-0 min-w-0 flex-1">
                <div
                  ref={codeRef}
                  className="cat-yaml-column relative flex min-h-0 min-w-0 flex-1 flex-col"
                  style={
                    codeShare !== null ? { flex: `${codeShare} 1 0` } : undefined
                  }
                >
                  <DataYamlPanel
                    group={activeGroup}
                    reveal={reveal}
                    onToggleReveal={toggleReveal}
                    onCopy={copy}
                    onNotify={notify}
                    locateSignal={locateSignal}
                  />
                  <PaneResizer
                    label="调整 YAML 源宽度"
                    targetRef={codeRef}
                    min={CODE_WIDTH_MIN}
                    minNext={NAV_AREA_WIDTH_MIN}
                    onResize={resizeCode}
                    onReset={() => setCodeShare(null)}
                  />
                </div>

                <div
                  ref={navAreaRef}
                  className={`cat-nav-area flex min-h-0 flex-none border-l border-border${
                    navShare !== null ? " cat-nav-area--split" : ""
                  }`}
                  style={
                    codeShare !== null || navShare !== null
                      ? ({
                          ...(codeShare !== null
                            ? { flex: `${1 - codeShare} 1 0` }
                            : {}),
                          ...(navShare !== null
                            ? {
                                "--cat-nav-weight": navShare,
                                "--cat-detail-weight": 1 - navShare,
                              }
                            : {}),
                        } as React.CSSProperties)
                      : undefined
                  }
                >
                  <div
                    ref={navRef}
                    className="cat-nav-column relative flex min-h-0 flex-1 flex-col bg-background"
                  >
                    <DataTable
                      groups={visible}
                      activeId={activeGroup?.id ?? null}
                      onRowClick={selectRow}
                      onCopyYaml={copyGroupYaml}
                      onClearFilters={clearAll}
                      emptyState={emptyState}
                    />
                    <DataFooter
                      total={counts.all}
                      rows={rowsOf(scoped)}
                      visibleCount={visible.length}
                      visibleRows={rowsOf(visible)}
                      filtered={isFiltered(filters)}
                      validationPending={0}
                      onExport={exportIndex}
                    />
                    <PaneResizer
                      label="调整数据列表与详情宽度"
                      targetRef={navRef}
                      min={NAV_WIDTH_MIN}
                      minNext={DETAIL_WIDTH_MIN}
                      onResize={resizeNav}
                      onReset={() => setNavShare(null)}
                      className="cat-nav-resizer"
                    />
                  </div>

                  <div className="cat-detail-column flex min-h-0 flex-1 flex-col border-l border-border bg-background">
                    <DataDetailPanel
                      group={activeGroup}
                      env={env}
                      tab={detailTab}
                      onTabChange={setDetailTab}
                      index={activeIndex}
                      total={navigationGroups.length}
                      canPrev={activeIndex > 0}
                      canNext={
                        activeIndex >= 0 &&
                        activeIndex < navigationGroups.length - 1
                      }
                      onPrev={() => stepGroup(-1)}
                      onNext={() => stepGroup(1)}
                      reveal={reveal}
                      onCopy={copy}
                      onCopyYaml={copyGroupYaml}
                      onOpenCase={onOpenCase}
                    />
                  </div>
                </div>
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
    </>
  )
}
