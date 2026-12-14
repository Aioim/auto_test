/**
 * 用例管理页。
 *
 * 数据来自 host-core 的 `workspace.get(cases)` 投影（pytest 收集 + 最近一次运行结果）；
 * 页面负责过滤、选择、源码编辑、新建、单条/批量运行与复制命令。写文件走宿主
 * authoring 边界，运行结果由运行账本落库。
 */

import * as React from "react"
import { TriangleAlertIcon, FilePlus2Icon } from "lucide-react"
import { toast as sonnerToast } from "sonner"

import { CaseAiPanel } from "./components/case-ai-panel"
import { CaseCodePanel } from "./components/case-code-panel"
import { CreateCaseDialog } from "./components/create-case-dialog"
import { CasesGate } from "./components/cases-gate"
import { CaseModuleTree } from "./components/case-module-tree"
import { caseTemplates } from "../editing/client"
import type { CreateTemplate } from "../editing/client"
import { CaseDetailPanel } from "./components/case-navigation-panel"
import { CasePageHead, CaseSnapshotChip } from "./components/case-page-head"
import { CaseTable } from "./components/case-table"
import { CaseFacetBar, CaseToolbar } from "./components/case-toolbar"
import { PaneResizer } from "@/components/pane-resizer"
import { buildFacts } from "./data/case-ai"
import { countGitFilters } from "../git/lib/git-assets"
import { GitRepoChip } from "../git/components/git-repo-chip"
import type { GitFilter } from "../git/types"
import {
  ensureCases,
  getWorkspaceState,
  refreshWorkspace,
  useWorkspaceState,
} from "../workspace/store"
import { selectCaseMeta, selectRows } from "../workspace/store-core"
import { caseGateNotice, caseListEmpty } from "./lib/case-empty"
import { copyText } from "./lib/clipboard"
import {
  useRunController,
  type RunFailure,
} from "@/features/runs/lib/use-run-controller"
import {
  applyCaseFilters,
  countsOf,
  markerOptions,
  scopeLabelOf,
  skipKindOptions,
  treeOf,
} from "./lib/case-filters"
import { allCaseDirKeys } from "./lib/case-tree-rows"
import { createCaseIndex } from "./lib/case-health"
import type {
  BoundFilter,
  CaseFilters,
  CaseQuick,
  SkipKind,
} from "./types"
import "./case-page.css"

const PAGE_SIZE = 100
/** Host enforces the same ceiling; keep large explicit batches out of argv. */
const MAX_RUN_CASES = 100
const MODULE_WIDTH_KEY = "case-module-width"
const MODULE_COLLAPSED_KEY = "case-module-collapsed-v2"
const MODULE_WIDTH_MIN = 160
const MODULE_WIDTH_MAX = 320

// 代码 / 导航 / 详情两处分隔条。宽度存成比例，窗口缩放时按比例伸缩，
// 不会像固定像素那样把某一栏挤没；双击恢复 CSS 默认布局。
const CODE_SHARE_KEY = "case-code-share"
const NAV_SHARE_KEY = "case-nav-share"
const CODE_SHARE_MIN = 0.24
const CODE_SHARE_MAX = 0.68
const NAV_SHARE_MIN = 0.22
const NAV_SHARE_MAX = 0.78
const CODE_WIDTH_MIN = 240
const NAV_AREA_WIDTH_MIN = 340
const NAV_WIDTH_MIN = 160
const DETAIL_WIDTH_MIN = 160

function readShare(key: string, min: number, max: number): number | null {
  if (typeof window === "undefined") return null
  try {
    const raw = window.localStorage.getItem(key)
    if (!raw) return null
    const value = Number(raw)
    if (!Number.isFinite(value)) return null
    return Math.max(min, Math.min(max, value))
  } catch {
    // 隐私模式 / 存储被禁用时退回 CSS 默认宽度。
    return null
  }
}

function readModuleWidth(): number | null {
  if (typeof window === "undefined") return null
  try {
    const raw = window.localStorage.getItem(MODULE_WIDTH_KEY)
    if (!raw) return null
    const value = Number(raw)
    if (!Number.isFinite(value)) return null
    return Math.max(
      MODULE_WIDTH_MIN,
      Math.min(MODULE_WIDTH_MAX, Math.round(value))
    )
  } catch {
    // 隐私模式 / 存储被禁用时退回 CSS 默认宽度。
    return null
  }
}

function readModuleCollapsed(): boolean {
  if (typeof window === "undefined") return false
  try {
    const raw = window.localStorage.getItem(MODULE_COLLAPSED_KEY)
    if (raw !== null) return raw === "1"
    // 左右结构在最小窗口下先收起模块树，给代码列留出可读宽度。
    return window.innerWidth < 1100
  } catch {
    return false
  }
}

const INITIAL_FILTERS: CaseFilters = {
  tab: "all",
  quick: "none",
  q: "",
  scope: null,
  markers: [],
  skipKinds: [],
  bound: "any",
  git: [],
}

export type CaseManagementPageProps = {
  /** 页面常驻挂载，只有可见页响应快捷键、body class 与弹层。 */
  active: boolean
  aiOpen: boolean
  onAiOpenChange: (open: boolean) => void
  settingsOpen: boolean
  onOpenSettings: () => void
  /** 回填侧栏计数，保证导航数字与列表同源。 */
  onCountChange: (count: number) => void
  /** 回填侧栏“仓库”分组：Git 快照 + 索引来源。 */
  onNavStatusChange: (node: React.ReactNode) => void
  /** 跳到测试数据页，可选定位到某个 YAML group。 */
  onOpenCatalog?: (target?: { file: string; group: string }) => void
  /** 空态出口：去「项目配置」核对根与解释器。 */
  onOpenProjects?: () => void
  /** 从数据页「引用测试」卡片跳过来的定位目标（用例 id）。 */
  focus?: { caseId: string } | null
}

export default function CaseManagementPage({
  active,
  aiOpen,
  onAiOpenChange,
  settingsOpen,
  onOpenSettings,
  onCountChange,
  onNavStatusChange,
  onOpenCatalog,
  onOpenProjects,
  focus,
}: CaseManagementPageProps) {
  // 用例行来自 workspace 的 cases 投影；每个文件一条 unit，变更后整域重读。
  const workspaceState = useWorkspaceState()
  // 数据先到、用例索引后台收集：加载期间不要显示“0 条用例”。
  const casesReady = Boolean(workspaceState.cases)
  // 引擎能力由 workspace.open 声明；不提供 cases 时「0 条」不是空数据，是预期。
  const casesUnavailable = workspaceState.available?.cases === false
  // 没绑定引擎时能力全是 false，但不能说成“引擎不提供用例”：先分辨是哪一种空。
  const engineMissing =
    workspaceState.available !== null && workspaceState.engine === null
  // 未受信任时不会启动分析，cases 永远不会到；不能一直转“正在收集”。
  const untrusted = workspaceState.error?.code === "E_UNTRUSTED"
  const casesPending =
    !untrusted && !casesUnavailable && !casesReady && !workspaceState.casesError
  const casesFailed =
    !untrusted && !casesUnavailable && !casesReady && Boolean(workspaceState.casesError)
  const caseRoots = React.useMemo(
    () =>
      workspaceState.roots
        .filter((root) => root.kind === "testCase")
        .map((root) => root.path),
    [workspaceState.roots]
  )
  // 整页门：还没到「看列表」这一步。文案在 lib/case-empty.ts，这里只挑模式。
  const gate = React.useMemo(() => {
    if (untrusted) {
      return { mode: "untrusted" as const, notice: caseGateNotice({ mode: "untrusted" }) }
    }
    if (casesFailed) {
      return {
        mode: "failed" as const,
        notice: caseGateNotice({
          mode: "failed",
          errorMessage: workspaceState.casesError?.message,
        }),
      }
    }
    if (engineMissing) {
      return {
        mode: "no-engine" as const,
        notice: caseGateNotice({ mode: "no-engine" }),
      }
    }
    if (casesUnavailable) {
      return {
        mode: "no-cases" as const,
        notice: caseGateNotice({
          mode: "no-cases",
          engineId: workspaceState.engine?.id,
          engineRoot: workspaceState.engine?.root,
        }),
      }
    }
    if (casesPending) {
      return { mode: "pending" as const, notice: caseGateNotice({ mode: "pending" }) }
    }
    return null
  }, [
    casesFailed,
    casesPending,
    casesUnavailable,
    engineMissing,
    untrusted,
    workspaceState.casesError,
    workspaceState.engine,
  ])
  const index = React.useMemo(
    () =>
      createCaseIndex({
        rows: selectRows(workspaceState),
        meta: selectCaseMeta(workspaceState),
        gitFiles: workspaceState.git?.files ?? {},
      }),
    [workspaceState]
  )
  const items = index.items

  const counts = React.useMemo(() => countsOf(items), [items])
  const tree = React.useMemo(() => treeOf(items), [items])
  const markers = React.useMemo(() => markerOptions(items), [items])
  const skipKinds = React.useMemo(() => skipKindOptions(items), [items])
  const facts = React.useMemo(() => buildFacts(items, index.meta), [items, index.meta])

  const [filters, setFilters] = React.useState<CaseFilters>(INITIAL_FILTERS)
  // 筛选的「最新值」：同一批次内连续改两次筛选时，闭包里的 filters 还是旧值，
  // 第二次会把第一次的 patch 覆盖掉。所有写入都先更新 ref 再 setState，
  // 这里再用 effect 兜住外部直接 setFilters 的路径（不在渲染期写 ref）。
  const filtersRef = React.useRef(filters)
  React.useEffect(() => {
    filtersRef.current = filters
  }, [filters])
  const [page, setPage] = React.useState(0)
  const [checked, setChecked] = React.useState<Set<string>>(() => new Set())
  const [createOpen, setCreateOpen] = React.useState(false)
  const [createBusy, setCreateBusy] = React.useState(false)
  const [createTemplates, setCreateTemplates] = React.useState<CreateTemplate[]>(
    []
  )
  // 用例模块树：拖拽调宽 / 收起；宽度为 null 时沿用 CSS 默认值。
  const [moduleWidth, setModuleWidth] = React.useState<number | null>(
    readModuleWidth
  )
  const [moduleCollapsed, setModuleCollapsed] =
    React.useState<boolean>(readModuleCollapsed)
  // 代码列 / 导航列占各自容器的比例；null 表示沿用 CSS 默认布局。
  const [codeShare, setCodeShare] = React.useState<number | null>(() =>
    readShare(CODE_SHARE_KEY, CODE_SHARE_MIN, CODE_SHARE_MAX)
  )
  const [navShare, setNavShare] = React.useState<number | null>(() =>
    readShare(NAV_SHARE_KEY, NAV_SHARE_MIN, NAV_SHARE_MAX)
  )
  const [expanded, setExpanded] = React.useState<Set<string>>(
    () => new Set(allCaseDirKeys(tree))
  )
  // 上一批目录：用来区分「新出现的目录」（默认展开）和「用户折叠过的目录」（保持折叠）。
  const knownDirs = React.useRef<Set<string> | null>(null)

  // 刷新快照后目录集合会变：新目录并入展开集合，已删除目录的 key 一并清掉，
  // 否则 Set 只增不减，用户折叠过的目录也会在下次刷新时被误展开。
  React.useEffect(() => {
    const paths = new Set(allCaseDirKeys(tree))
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

  const [activeId, setActiveId] = React.useState<string | null>(null)
  // 再次点击已选中的用例时递增，代码面板据此滚回该用例首行。
  const [codeLocate, setCodeLocate] = React.useState(0)

  const searchRef = React.useRef<HTMLInputElement>(null)
  const codeRef = React.useRef<HTMLDivElement>(null)
  const navAreaRef = React.useRef<HTMLDivElement>(null)
  const navRef = React.useRef<HTMLDivElement>(null)
  const handledFocus = React.useRef<CaseManagementPageProps["focus"]>(null)

  const notify = React.useCallback(
    (message: string, kind?: "warn") => {
      if (kind === "warn") sonnerToast.warning(message)
      else sonnerToast.success(message)
    },
    []
  )

  // 工具链/信任失败不是「重试一下就好」：把可操作的解释器路径与「去项目配置」
  // 一起给出，避免用户只看到一句 ModuleNotFoundError。
  const notifyRunFailure = React.useCallback(
    (failure: RunFailure) => {
      const data =
        failure.data && typeof failure.data === "object"
          ? (failure.data as { hint?: unknown; python?: unknown })
          : {}
      const detail = [
        typeof data.hint === "string" ? data.hint : null,
        typeof data.python === "string" ? `解释器：${data.python}` : null,
      ]
        .filter(Boolean)
        .join(" · ")
      if (
        (failure.code === "E_TOOLCHAIN" || failure.code === "E_UNTRUSTED") &&
        onOpenProjects
      ) {
        sonnerToast.warning(`运行失败：${failure.message}`, {
          description: detail || undefined,
          action: { label: "去项目配置", onClick: () => onOpenProjects() },
        })
        return
      }
      notify(`运行失败：${failure.message}`, "warn")
    },
    [notify, onOpenProjects]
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

  // 刷新回调要保持稳定，否则每次换选中行都会让快捷键监听重绑。
  // 用 effect 同步选中值到 ref，而不是在渲染期写 ref（渲染期写 ref 会被
  // React Compiler 判为不可优化，也可能在并发渲染下读到未来值）。
  const activeIdRef = React.useRef(activeId)
  React.useEffect(() => {
    activeIdRef.current = activeId
  }, [activeId])

  // 重新扫描是全局操作：cases/data/git 一起重建，页面只负责给反馈。
  const refreshAll = React.useCallback(async () => {
    const beforeVersion = getWorkspaceState().versions.cases
    const result = await refreshWorkspace(["cases", "data", "git"])
    if (!result.ok) return
    const nextState = getWorkspaceState()
    const rows = selectRows(nextState)
    const meta = selectCaseMeta(nextState)
    // 刷新后对账：已消失的选中与勾选必须丢弃，否则详情会停在幽灵用例上。
    // 放在事件里而不是 effect 里：只有刷新会改变 id 集合，不需要每次渲染都检查。
    const known = new Set(rows.map((row) => row.id))
    setChecked((prev) => {
      const next = new Set([...prev].filter((id) => known.has(id)))
      return next.size === prev.size ? prev : next
    })
    const currentActive = activeIdRef.current
    if (currentActive && !known.has(currentActive)) {
      setActiveId(null)
      notify("原选中用例已不存在，已回到当前列表首条", "warn")
    }
    setPage(0)
    if (beforeVersion && beforeVersion === nextState.versions.cases) {
      notify("已是最新 · 无变更")
    } else {
      notify(`已刷新 · ${meta.caseCount} 条用例 / ${meta.fileCount} 文件`)
    }
  }, [notify])

  const visible = React.useMemo(
    () => applyCaseFilters(items, filters),
    [items, filters]
  )
  // Git 计数跟随“除 Git 外的当前筛选”，这样勾选 Git 时数字不会跳，
  // 搜索 / 目录 / 标记变化时也能看到当前范围内各状态的分布。
  const gitScope = React.useMemo(
    () => applyCaseFilters(items, { ...filters, git: [] }),
    [items, filters]
  )
  const gitCounts = React.useMemo(
    () => countGitFilters(gitScope.map((item) => item.git)),
    [gitScope]
  )

  const pageCount = Math.max(1, Math.ceil(visible.length / PAGE_SIZE))
  const currentPage = Math.min(page, pageCount - 1)
  const pageRows = React.useMemo(
    () => visible.slice(currentPage * PAGE_SIZE, (currentPage + 1) * PAGE_SIZE),
    [visible, currentPage]
  )

  const activeCase = React.useMemo(() => {
    const selected = activeId ? items.find((item) => item.id === activeId) : null
    // 左右结构里代码列常驻：尚未点选、或选中的用例被 watcher 重新分析后消失时，
    // 回落到当前筛选结果的第一条，而不是留一块空白面板。
    return selected ?? visible[0] ?? null
  }, [items, activeId, visible])

  // 数据页「引用测试」卡片反向跳转：先清掉可能挡住目标的筛选，再按排序后的
  // 全量位置翻页选中（目标可能不在第一页）。focus 是父级每次跳转新建的对象，
  // 只能靠 identity 判断「又跳了一次」；放到 rAF 里执行，避免同步阶段级联渲染。
  React.useEffect(() => {
    if (!focus || handledFocus.current === focus) return
    handledFocus.current = focus
    const target = items.find((item) => item.id === focus.caseId) ?? null
    const frame = window.requestAnimationFrame(() => {
      if (!target) {
        notify(
          "用例索引里没有这条用例 · 可能已删除，刷新后再试",
          "warn"
        )
        return
      }
      const nextFilters: CaseFilters = { ...INITIAL_FILTERS }
      const position = items.findIndex((item) => item.id === target.id)
      filtersRef.current = nextFilters
      setFilters(nextFilters)
      setPage(position >= 0 ? Math.floor(position / PAGE_SIZE) : 0)
      setActiveId(target.id)
      // 左侧代码面板按 locateSignal 滚回该用例首行，与再次点选行为一致。
      setCodeLocate((value) => value + 1)
    })
    return () => window.cancelAnimationFrame(frame)
  }, [focus, items, notify])


  const checkedCases = React.useMemo(
    () => items.filter((item) => checked.has(item.id)),
    [items, checked]
  )

  const visibleIdSet = React.useMemo(
    () => new Set(visible.map((item) => item.id)),
    [visible]
  )
  const hiddenChecked = React.useMemo(
    () => checkedCases.filter((item) => !visibleIdSet.has(item.id)).length,
    [checkedCases, visibleIdSet]
  )

  // 从 AI 面板打开的用例可能被当前筛选排除：此时用全量做翻页上下文。
  const navigationCases = React.useMemo(() => {
    if (activeCase && visibleIdSet.has(activeCase.id)) return visible
    return items
  }, [activeCase, visible, visibleIdSet, items])
  const activeIndex = activeCase
    ? navigationCases.findIndex((item) => item.id === activeCase.id)
    : -1

  const scopeLabel = React.useMemo(() => {
    if (!filters.scope) return "全部用例"
    return scopeLabelOf(tree, filters.scope)
  }, [filters.scope, tree])

  const contextLabel = activeCase ? activeCase.displayTitle : scopeLabel

  const rangeText =
    visible.length === 0
      ? "0 / 0"
      : `${currentPage * PAGE_SIZE + 1}–${currentPage * PAGE_SIZE + pageRows.length} / ${visible.length}`
  const pageLabel = pageCount > 1 ? `第 ${currentPage + 1} / ${pageCount} 页` : ""

  const focusSearch = React.useCallback(() => {
    const input = searchRef.current
    if (!input) return
    input.focus()
    input.select()
  }, [])

  const focusRow = React.useCallback((id: string | null) => {
    if (!id) {
      searchRef.current?.focus()
      return
    }
    const row = document.querySelector<HTMLElement>(
      `tr[data-case-id="${CSS.escape(id)}"]`
    )
    ;(row ?? searchRef.current)?.focus()
  }, [])

  const syncActive = React.useCallback(
    (rows: readonly { id: string }[]) => {
      if (!activeId) return
      const index = rows.findIndex((item) => item.id === activeId)
      if (index >= 0) {
        // 筛选后把列表带到当前用例所在页，右侧导航与左侧代码保持对应。
        setPage(Math.floor(index / PAGE_SIZE))
        return
      }
      if (!rows.length) {
        setActiveId(null)
        return
      }
      setActiveId(rows[0].id)
      setPage(0)
    },
    [activeId]
  )

  const commitFilters = React.useCallback(
    (next: CaseFilters) => {
      filtersRef.current = next
      setFilters(next)
      setPage(0)
      syncActive(applyCaseFilters(items, next))
    },
    [items, syncActive]
  )

  const applyFilters = React.useCallback(
    (patch: Partial<CaseFilters>) => {
      commitFilters({ ...filtersRef.current, ...patch })
    },
    [commitFilters]
  )

  const setQuick = React.useCallback(
    (quick: CaseQuick) => {
      const current = filtersRef.current.quick
      applyFilters({ quick: current === quick ? "none" : quick })
    },
    [applyFilters]
  )

  const toggleMarker = (marker: string) => {
    const current = filtersRef.current.markers
    applyFilters({
      markers: current.includes(marker)
        ? current.filter((item) => item !== marker)
        : [...current, marker],
    })
  }

  const toggleSkipKind = (kind: SkipKind) => {
    const current = filtersRef.current.skipKinds
    applyFilters({
      skipKinds: current.includes(kind)
        ? current.filter((item) => item !== kind)
        : [...current, kind],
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

  const setBound = (bound: BoundFilter) => applyFilters({ bound })

  const clearFacets = () =>
    applyFilters({ markers: [], skipKinds: [], bound: "any", git: [], quick: "none" })

  const showUnsubmitted = React.useCallback(() => {
    // 保留搜索 / 目录 / tab 等上下文，只切换 Git 维度；
    // 否则从“已合入”空态点过来会把用户刚输入的搜索条件一起清掉。
    applyFilters({ git: ["unsubmitted"] })
  }, [applyFilters])

  const clearGit = React.useCallback(() => {
    applyFilters({ git: [] })
  }, [applyFilters])

  const clearAll = React.useCallback(() => {
    commitFilters({ ...INITIAL_FILTERS })
  }, [commitFilters])

  // 新建入口：模板先取好再打开对话框，组件里就不需要同步 props 的 effect。
  // 提到 emptyState 之前，是因为「索引确实为空」的空态把「新建用例」当出口。
  const openCreate = React.useCallback(async () => {
    if (createBusy) return
    setCreateBusy(true)
    try {
      const result = await caseTemplates()
      setCreateTemplates(result.templates ?? [])
      setCreateOpen(true)
    } catch (reason) {
      notify(
        reason instanceof Error ? reason.message : "读取新建模板失败",
        "warn"
      )
    } finally {
      setCreateBusy(false)
    }
  }, [createBusy, notify])

  const emptyState = React.useMemo(() => {
    // 整页门已经把这页盖住了：再在背后放一句「没有用例根」只会自相矛盾。
    if (gate) return undefined
    // 索引确实是 0 条（不是被筛掉的）：这时候「清除筛选」帮不上忙，
    // 要说清是没声明用例根，还是根里没有用例文件——两种出口不同。
    const untouched =
      filters.tab === "all" &&
      filters.quick === "none" &&
      filters.q.trim() === "" &&
      filters.scope === null &&
      filters.markers.length === 0 &&
      filters.skipKinds.length === 0 &&
      filters.bound === "any" &&
      filters.git.length === 0
    if (untouched) {
      const empty = caseListEmpty({ total: counts.all, caseRoots })
      if (empty) {
        return {
          title: empty.title,
          hint: empty.hint,
          actionLabel: empty.actionLabel,
          onAction:
            empty.action === "projects"
              ? () => onOpenProjects?.()
              : () => void openCreate(),
        }
      }
    }

    if (filters.git.length === 1) {
      const filter = filters.git[0]
      if (filter === "merged") {
        return {
          title: "没有已合入的用例",
          hint: "当前筛选范围内还没有内容进入远端默认分支；engine/ 可能尚未提交。",
          actionLabel: "查看未提交",
          onAction: showUnsubmitted,
        }
      }
      if (filter === "committed") {
        return {
          title: "没有待合并的用例",
          hint: "当前筛选范围内的文件没有“已提交但未合入”的状态。",
          actionLabel: "查看未提交",
          onAction: showUnsubmitted,
        }
      }
      if (filter === "ignored") {
        return {
          title: "没有已忽略的用例",
          hint: "当前筛选范围内没有被 .gitignore 排除的用例文件。",
          actionLabel: "清除 Git 筛选",
          onAction: clearGit,
        }
      }
      return {
        title: "没有未提交的用例",
        hint: "当前筛选范围内的文件都已提交；可以清除 Git 筛选查看全部。",
        actionLabel: "清除 Git 筛选",
        onAction: clearGit,
      }
    }

    if (filters.quick === "needsMeta") {
      return {
        title: "没有待完善用例",
        hint: "当前范围内所有用例都有 marker 或 feature/story。",
        actionLabel: "清除快速视图",
        onAction: () => setQuick("none"),
      }
    }
    if (filters.quick === "attention") {
      return {
        title: "当前没有需关注用例",
        hint: "没有跳过、失败或未运行；可以清除快速视图查看全部。",
        actionLabel: "清除快速视图",
        onAction: () => setQuick("none"),
      }
    }
    if (filters.quick === "skipped") {
      return {
        title: "当前没有跳过用例",
        hint: "当前范围内没有静态 skipif 或上次运行跳过。",
        actionLabel: "清除快速视图",
        onAction: () => setQuick("none"),
      }
    }
    if (filters.quick === "unrun") {
      return {
        title: "当前没有未运行用例",
        hint: "当前数据已经覆盖范围内的全部用例。",
        actionLabel: "清除快速视图",
        onAction: () => setQuick("none"),
      }
    }
    if (filters.quick === "failed") {
      return {
        title: "当前没有失败用例",
        hint: "当前数据里没有 failed / error。",
        actionLabel: "清除快速视图",
        onAction: () => setQuick("none"),
      }
    }

    if (filters.tab === "business") {
      return {
        title: "没有带业务标签的用例",
        hint: "给用例补 allure feature/story 后，会出现在这里；分类只说明索引里能证明的标签，不代表业务覆盖。",
        actionLabel: "查看全部用例",
        onAction: clearAll,
      }
    }
    if (filters.tab === "sample") {
      return {
        title: "没有示例用例",
        hint: "当前范围没有“属于 E2E、且没有 feature/story”的示例用例。",
        actionLabel: "查看全部用例",
        onAction: clearAll,
      }
    }
    if (filters.tab === "framework") {
      return {
        title: "没有框架自测用例",
        hint: "当前范围没有“未标记业务标签、且不属于 E2E”的其余用例。",
        actionLabel: "查看全部用例",
        onAction: clearAll,
      }
    }
    return undefined
  }, [
    caseRoots,
    clearAll,
    clearGit,
    counts.all,
    filters.bound,
    filters.git,
    filters.markers.length,
    filters.q,
    filters.quick,
    filters.scope,
    filters.skipKinds.length,
    filters.tab,
    gate,
    onOpenProjects,
    openCreate,
    setQuick,
    showUnsubmitted,
  ])

  const selectScope = (path: string | null) => {
    applyFilters({ scope: path })
    if (path) {
      // Selecting a nested file/dir expands every ancestor directory so the
      // target row is actually visible in the tree.
      const segments = path.split("/")
      setExpanded((prev) => {
        const next = new Set(prev)
        for (let index = 1; index <= segments.length; index += 1) {
          next.add(segments.slice(0, index).join("/"))
        }
        return next
      })
    }
  }

  // 新建成功后：文件还没进索引，先重算 cases，再把列表范围切到新文件。
  const handleCaseCreated = async (path: string) => {
    setCreateOpen(false)
    notify(`已创建 ${path}`)
    await refreshWorkspace(["cases", "git"])
    selectScope(path)
  }

  const toggleDir = (path: string) => {
    const isExpanded = expanded.has(path)
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(path)) next.delete(path)
      else next.add(path)
      return next
    })
    // 折叠时把落在该目录下的 scope 收回到目录本身，避免列表和树对不上。
    if (isExpanded && filters.scope?.startsWith(`${path}/`)) {
      applyFilters({ scope: path })
    }
  }

  const selectCase = React.useCallback(
    (id: string) => {
      // 已经是当前用例：再点一次不是重复选中，而是把左侧代码滚到它的首行。
      if (activeCase?.id === id) {
        setCodeLocate((value) => value + 1)
        return
      }
      setActiveId(id)
    },
    [activeCase?.id]
  )

  const stepCase = (delta: number) => {
    if (activeIndex < 0) return
    const target = navigationCases[activeIndex + delta]
    if (!target) return
    setActiveId(target.id)
    // 上一条 / 下一条可能跨页：把表格切到目标行所在页，选中行保持可见。
    const visibleIndex = visible.findIndex((item) => item.id === target.id)
    if (visibleIndex >= 0) {
      const targetPage = Math.floor(visibleIndex / PAGE_SIZE)
      setPage((prev) => (prev === targetPage ? prev : targetPage))
    }
  }

  const toggleChecked = (id: string) => {
    setChecked((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const toggleAll = () => {
    const ids = pageRows.map((item) => item.id)
    const allSelected = ids.length > 0 && ids.every((id) => checked.has(id))
    setChecked((prev) => {
      const next = new Set(prev)
      if (allSelected) ids.forEach((id) => next.delete(id))
      else ids.forEach((id) => next.add(id))
      return next
    })
  }

  // 「运行选中」走宿主的 run.start：结果由运行账本落库，运行中心随事件刷新。
  const runController = useRunController({
    onFinished: (finished) => {
      const counts = finished.counts ?? {}
      notify(
        `运行完成 · ${counts.passed ?? 0}/${counts.total ?? 0} 通过` +
          (finished.status === "failed" ? "（有失败）" : "")
      )
    },
    onError: notifyRunFailure,
  })
  const runSelection = React.useCallback(() => {
    if (!checkedCases.length) {
      notify("请先勾选用例", "warn")
      return
    }
    if (checkedCases.length > MAX_RUN_CASES) {
      notify(
        `一次最多运行 ${MAX_RUN_CASES} 条用例，当前选中 ${checkedCases.length} 条；请缩小筛选范围后分批运行`,
        "warn"
      )
      return
    }
    if (workspaceState.available?.run === false) {
      notify("当前引擎没有 execution 能力，不能运行", "warn")
      return
    }
    void runController.start(
      checkedCases.map((item) => item.runTarget ?? item.id),
      `选中 ${checkedCases.length} 条`
    )
  }, [checkedCases, notify, runController, workspaceState.available])

  // 翻页后选中目标页第一条，左侧代码与右侧导航一起切过去。
  const goToPage = (nextPage: number) => {
    const targetPage = Math.max(0, Math.min(pageCount - 1, nextPage))
    setPage(targetPage)
    const first = visible[targetPage * PAGE_SIZE]
    if (first) setActiveId(first.id)
  }

  // 行内操作只剩「运行用例」：复制 nodeid / 命令、路径与测试数据入口都在右侧
  // 详情，再次点击当前行则把代码面板定位回该用例。
  const runCase = React.useCallback(
    (id: string) => {
      const item = items.find((entry) => entry.id === id)
      if (!item) return
      if (workspaceState.available?.run === false) {
        notify("当前引擎没有 execution 能力，不能运行", "warn")
        return
      }
      void runController.start(
        [item.runTarget ?? item.id],
        item.displayTitle
      )
    },
    [items, notify, runController, workspaceState.available]
  )

  // 勾选可以跨页、跨筛选：清除时一次清空全部，不只是当前页。
  const clearSelection = React.useCallback(() => {
    setChecked(new Set())
  }, [])

  const openCatalogAt = (file: string, group: string) => {
    if (onOpenCatalog) onOpenCatalog({ file, group })
    else notify(`打开测试数据 · ${file}#${group}`, "warn")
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
    document.body.classList.toggle("case-ai-open", aiOpen)
    return () => document.body.classList.remove("case-ai-open")
  }, [active, aiOpen])

  // 模块宽度 / 收起状态跨刷新保留：调过一次后不用每次重来。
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

  // 代码 / 导航的比例同样跨刷新保留；双击分隔条后删除 key，回到响应式默认。
  React.useEffect(() => {
    try {
      if (codeShare === null) {
        window.localStorage.removeItem(CODE_SHARE_KEY)
      } else {
        window.localStorage.setItem(CODE_SHARE_KEY, String(codeShare))
      }
    } catch {
      // 存储被禁用时只影响持久化，不影响当前布局。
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

  // 外壳的侧栏计数与最近运行只消费页面数据，避免导航里再写死一份。
  React.useEffect(() => {
    onCountChange(index.meta.caseCount)
  }, [onCountChange, index.meta.caseCount])

  // 仓库状态（分支 / 未提交计数 / 索引来源）渲染到侧栏底部：它描述的是仓库与
  // 索引的现状，不属于本页操作，页头因此只剩标题与工具栏。
  const navStatus = React.useMemo(
    () => (
      <>
        <GitRepoChip
          scopeLabel="条用例"
          counts={gitCounts}
          fileCount={index.meta.fileCount}
          activeGit={filters.git}
          onToggleGit={toggleGit}
          onClearGit={clearGit}
          onShowUnsubmitted={showUnsubmitted}
          onCopy={copy}
          compact
        />
        <CaseSnapshotChip
          meta={index.meta}
          onCopy={copy}
          compact
          refreshing={workspaceState.refreshing}
        />
      </>
    ),
    [
      clearGit,
      copy,
      filters.git,
      gitCounts,
      index.meta,
      showUnsubmitted,
      workspaceState.error,
      workspaceState.refreshing,
      toggleGit,
    ]
  )

  React.useEffect(() => {
    onNavStatusChange(navStatus)
  }, [navStatus, onNavStatusChange])

  // 源码面板打开、翻页或上/下条切换后，保证选中的行仍在表格视口内。
  // 只滚表格自己的纵向容器：scrollIntoView 会连带滚动 overflow-hidden 的外壳，
  // 在 1100px 附近会把整页内容横向推歪。
  React.useEffect(() => {
    if (!activeId) return
    const frame = window.requestAnimationFrame(() => {
      const scroller = document.querySelector<HTMLElement>(".case-table-scroll")
      const row = scroller?.querySelector<HTMLElement>(
        `tr[data-case-id="${CSS.escape(activeId)}"]`
      )
      if (!scroller || !row) return
      const rowRect = row.getBoundingClientRect()
      const viewRect = scroller.getBoundingClientRect()
      // 表头是 sticky 的，行滚到容器顶部会被表头盖住，留出表头高度。
      const stickyHead =
        scroller.querySelector("thead")?.getBoundingClientRect().height ?? 0
      const visibleTop = viewRect.top + stickyHead
      if (rowRect.top < visibleTop) {
        scroller.scrollTop -= visibleTop - rowRect.top
      } else if (rowRect.bottom > viewRect.bottom) {
        scroller.scrollTop += rowRect.bottom - viewRect.bottom
      }
    })
    return () => window.cancelAnimationFrame(frame)
  }, [activeId, currentPage])

  const hasBeenInactive = React.useRef(false)
  React.useEffect(() => {
    if (!active) {
      hasBeenInactive.current = true
      return
    }
    if (hasBeenInactive.current) focusSearch()
  }, [active, focusSearch])

  React.useEffect(() => {
    // 页面常驻后台，只有可见时才响应全局快捷键，避免和数据页抢键。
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
        if (settingsOpen) return
        if (aiOpen) {
          const panel = document.getElementById("case-ai-panel")
          if (panel?.contains(document.activeElement)) {
            onAiOpenChange(false)
            return
          }
        }
        return
      }

      if (event.key === "/" && !ctrlOrMeta && !editable && !settingsOpen) {
        event.preventDefault()
        focusSearch()
        return
      }

      if (!ctrlOrMeta || event.altKey) return

      // Ctrl+Shift+R 重新扫描全部数据；不用 Ctrl+R，避免与窗口/页面刷新混淆。
      if (event.shiftKey && event.key.toLowerCase() === "r") {
        event.preventDefault()
        void refreshAll()
        return
      }

      if (event.key === ",") {
        event.preventDefault()
        onOpenSettings()
        return
      }

      if (event.key.toLowerCase() === "j") {
        event.preventDefault()
        if (!settingsOpen) onAiOpenChange(!aiOpen)
        return
      }

      if (event.key.toLowerCase() === "k") {
        event.preventDefault()
        if (!settingsOpen) focusSearch()
      }
    }

    window.addEventListener("keydown", onKeyDown)
    return () => window.removeEventListener("keydown", onKeyDown)
  }, [
    active,
    aiOpen,
    focusSearch,
    onAiOpenChange,
    onOpenSettings,
    refreshAll,
    settingsOpen,
  ])

  return (
    <>
      {/* 壳层间距：块与块之间 3px，与窗口左（侧栏容器）/右（本行 pr-1）/下边 4px，顶部贴标题栏。 */}
      <div className="flex min-h-0 min-w-0 flex-1 gap-[3px] pr-1">
        <div className="flex min-w-0 flex-1 flex-col pt-0 pb-1 pl-[3px]">
          {/* 与测试数据页一致：页面标题与按钮紧随工具栏，同一张卡片包住。 */}
          <section
            aria-label="用例列表"
            className="relative flex min-h-0 flex-1 flex-col overflow-hidden rounded-[6px] border border-border bg-background shadow-xs"
          >
            {gate ? (
              <CasesGate
                mode={gate.mode}
                notice={gate.notice}
                onRetry={() => void ensureCases(true)}
                onOpenProjects={onOpenProjects}
              />
            ) : null}
            <CasePageHead>
              <CaseToolbar
                filters={filters}
                counts={counts}
                gitCounts={gitCounts}
                markers={markers}
                skipKinds={skipKinds}
                searchRef={searchRef}
                onQuickChange={setQuick}
                onSearchChange={(q) => applyFilters({ q })}
                onToggleMarker={toggleMarker}
                onToggleSkipKind={toggleSkipKind}
                onToggleGit={toggleGit}
                onBoundChange={setBound}
                onClearFacets={clearFacets}
                trailing={
                  <>
                    <span className="flex shrink-0 items-center">
                      <button
                        type="button"
                        onClick={() => void openCreate()}
                        disabled={createBusy}
                        title="按引擎清单里的模板新建用例文件"
                        className="inline-flex h-[30px] shrink-0 items-center gap-1.5 rounded-md border border-border bg-background px-2 text-xs whitespace-nowrap text-foreground/80 shadow-xs transition-colors hover:border-muted-foreground/40 hover:bg-muted/60 disabled:cursor-not-allowed disabled:opacity-60"
                      >
                        <FilePlus2Icon
                          className="size-3.5 text-muted-foreground"
                          aria-hidden="true"
                        />
                        {createBusy ? "读取中" : "新建"}
                      </button>
                    </span>
                    {runController.running ? (
                      <button
                        type="button"
                        title={`正在运行 ${runController.runId ?? ""}`}
                        onClick={() => void runController.cancel()}
                        disabled={runController.canceling}
                        className="inline-flex h-[30px] shrink-0 items-center gap-1.5 rounded-md border border-border bg-background px-2 text-xs whitespace-nowrap text-foreground/80 shadow-xs transition-colors hover:border-destructive/40 hover:bg-destructive/10 hover:text-destructive disabled:cursor-progress disabled:opacity-70"
                      >
                        <TriangleAlertIcon
                          className="size-3.5"
                          aria-hidden="true"
                        />
                        {runController.canceling ? "取消中…" : "停止运行"}
                      </button>
                    ) : null}
                  </>
                }
              />
            </CasePageHead>

            <CaseFacetBar
              filters={filters}
              skipKinds={skipKinds}
              onQuickChange={setQuick}
              onToggleMarker={toggleMarker}
              onToggleSkipKind={toggleSkipKind}
              onToggleGit={toggleGit}
              onBoundChange={setBound}
              onClearAll={clearAll}
            />

            <div className="flex min-h-0 flex-1">
              <CaseModuleTree
                tree={tree}
                roots={caseRoots}
                total={counts.all}
                scope={filters.scope}
                expanded={expanded}
                onSelectScope={selectScope}
                onToggleDir={toggleDir}
                width={moduleWidth}
                collapsed={moduleCollapsed}
                onWidthChange={setModuleWidth}
                onToggleCollapsed={() => setModuleCollapsed((value) => !value)}
              />

              <div className="flex min-h-0 min-w-0 flex-1">
                <div
                  ref={codeRef}
                  className="case-code-column relative flex min-h-0 min-w-0 flex-1 flex-col"
                  style={
                    codeShare !== null ? { flex: `${codeShare} 1 0` } : undefined
                  }
                >
                  <CaseCodePanel
                    item={activeCase}
                    onCopy={copy}
                    onNotify={notify}
                    locateSignal={codeLocate}
                  />
                  <PaneResizer
                    label="调整用例代码宽度"
                    targetRef={codeRef}
                    min={CODE_WIDTH_MIN}
                    minNext={NAV_AREA_WIDTH_MIN}
                    onResize={resizeCode}
                    onReset={() => setCodeShare(null)}
                  />
                </div>

                <div
                  ref={navAreaRef}
                  className={`case-nav-area flex min-h-0 flex-none border-l border-border${
                    navShare !== null ? " case-nav-area--split" : ""
                  }`}
                  style={
                    codeShare !== null || navShare !== null
                      ? ({
                          ...(codeShare !== null
                            ? { flex: `${1 - codeShare} 1 0` }
                            : {}),
                          ...(navShare !== null
                            ? {
                                "--case-nav-weight": navShare,
                                "--case-detail-weight": 1 - navShare,
                              }
                            : {}),
                        } as React.CSSProperties)
                      : undefined
                  }
                >
                  <div
                    ref={navRef}
                    className="case-nav-column relative flex min-h-0 flex-1 flex-col bg-background"
                  >
                    <CaseTable
                      rows={pageRows}
                      checked={checked}
                      activeId={activeCase?.id ?? null}
                      onRowClick={selectCase}
                      onToggleChecked={toggleChecked}
                      onToggleAll={toggleAll}
                      onRunCase={runCase}
                      onClearSelection={clearSelection}
                      onClearFilters={clearAll}
                      rangeText={rangeText}
                      pageLabel={pageLabel}
                      canPrev={currentPage > 0}
                      canNext={currentPage < pageCount - 1}
                      onPrevPage={() => goToPage(currentPage - 1)}
                      onNextPage={() => goToPage(currentPage + 1)}
                      selectionCount={checkedCases.length}
                      hiddenCount={hiddenChecked}
                      onRunSelection={
                        workspaceState.available?.run === false
                          ? undefined
                          : runSelection
                      }
                      runBusy={runController.running}
                      emptyState={emptyState}
                    />
                    <PaneResizer
                      label="调整用例导航与详情宽度"
                      targetRef={navRef}
                      min={NAV_WIDTH_MIN}
                      minNext={DETAIL_WIDTH_MIN}
                      onResize={resizeNav}
                      onReset={() => setNavShare(null)}
                      className="case-nav-resizer"
                    />
                  </div>

                  <div className="case-detail-column flex min-h-0 flex-1 flex-col border-l border-border bg-background">
                    <CaseDetailPanel
                      item={activeCase}
                      index={activeIndex}
                      total={navigationCases.length}
                      canPrev={activeIndex > 0}
                      canNext={
                        activeIndex >= 0 &&
                        activeIndex < navigationCases.length - 1
                      }
                      onPrev={() => stepCase(-1)}
                      onNext={() => stepCase(1)}
                      onOpenData={openCatalogAt}
                      onCopy={copy}
                    />
                  </div>
                </div>
              </div>
            </div>
          </section>
        </div>

        {createOpen ? (
          <CreateCaseDialog
            templates={createTemplates}
            onClose={() => setCreateOpen(false)}
            onCreated={(path) => void handleCaseCreated(path)}
          />
        ) : null}

        <CaseAiPanel
          open={active && aiOpen}
          onClose={() => onAiOpenChange(false)}
          contextLabel={contextLabel}
          facts={facts}
          activeCaseId={activeCase?.id ?? null}
          onOpenCase={(id) => {
            onAiOpenChange(false)
            selectCase(id)
            focusRow(id)
          }}
          onOpenSource={(id) => {
            onAiOpenChange(false)
            selectCase(id)
            focusRow(id)
          }}
          onCopy={copy}
        />
      </div>
    </>
  )
}
