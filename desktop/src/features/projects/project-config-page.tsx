import * as React from "react"
import {
  FolderCogIcon,
  FolderIcon,
  Loader2Icon,
  PencilIcon,
  RefreshCwIcon,
  SearchIcon,
  SparklesIcon,
  Trash2Icon,
  TriangleAlertIcon,
  XIcon,
} from "lucide-react"
import { toast as sonnerToast } from "sonner"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"

import { ConfirmDialog } from "./components/confirm-dialog"
import { PathKindIcon } from "./components/kind-icon"
import { PathFormDialog } from "./components/path-form-dialog"
import { PathList } from "./components/path-list"
import { ProjectFormDialog } from "./components/project-form-dialog"
import type { ProjectFormSubmission } from "./components/project-form-dialog"
import {
  activeProjectOf,
  addPath,
  addPaths,
  countPaths,
  deletePath,
  deleteProject,
  dismissProjectConfigWarnings,
  refreshPathInspection,
  refreshProjectInspections,
  setPathEnabled,
  updatePath,
  updateProject,
  useProjectConfig,
} from "./lib/project-store"
import {
  discoverProjectPaths,
  hasDiscoveryChannel,
  hasInspectionChannel,
} from "./lib/path-inspection"
import {
  PATH_KINDS,
  PATH_KIND_LABEL,
  PATH_STATUS_FILTERS,
  PATH_STATUS_FILTER_LABEL,
  filterProjectPaths,
  primaryDetectionTags,
} from "./types"
import type {
  FieldErrors,
  PathInspection,
  PathKind,
  PathStatusFilter,
  Project,
  ProjectPath,
  ProjectPathDraft,
} from "./types"
import "./project-config-page.css"

type PathFormState = {
  kind: PathKind
  path: ProjectPath | null
}

type ConfirmState =
  | { type: "project"; project: Project }
  | { type: "path"; project: Project; path: ProjectPath }

function firstError(errors: FieldErrors): string {
  return Object.values(errors).find((message) => Boolean(message)) ?? "操作失败"
}

function detectedLabel(
  kind: PathKind,
  inspection: PathInspection
): string {
  const tags = primaryDetectionTags(kind, inspection)
  if (tags.length > 0) return tags.map((tag) => tag.label).join("、")
  return inspection.message
}

function confirmCopy(target: ConfirmState): {
  title: string
  description: string
  confirmLabel: string
} {
  if (target.type === "project") {
    return {
      title: `删除项目「${target.project.name}」？`,
      description: `项目下的 ${target.project.paths.length} 条路径配置会一并删除，该操作不可撤销；磁盘上的文件不会被改动。`,
      confirmLabel: "删除项目",
    }
  }
  return {
    title: `删除${PATH_KIND_LABEL[target.path.kind]}「${target.path.name}」？`,
    description: "只会删除这条路径配置，不影响磁盘上的文件；删除后可以重新添加。",
    confirmLabel: "删除路径",
  }
}

/**
 * 项目配置页。
 *
 * 只配置「路径数据」：项目根路径 + 三组路径清单。语言引擎、测试框架与数据格式
 * 不在表单里手填，保存后由桌面端扫描目录自动识别；识别结果只在内存中缓存。
 */
export default function ProjectConfigPage({
  active = true,
}: {
  /** 页面是否可见；不可见时不发起目录扫描。 */
  active?: boolean
}) {
  const state = useProjectConfig()
  const project = activeProjectOf(state.document)
  const counts = project ? countPaths(project) : null
  const detectionAvailable = hasInspectionChannel()
  const discoveryAvailable = hasDiscoveryChannel()

  const [editingProject, setEditingProject] = React.useState<Project | null>(
    null
  )
  const [pathForm, setPathForm] = React.useState<PathFormState | null>(null)
  const [confirmTarget, setConfirmTarget] = React.useState<ConfirmState | null>(
    null
  )
  const [query, setQuery] = React.useState("")
  const [statusFilter, setStatusFilter] =
    React.useState<PathStatusFilter>("all")
  const [discovering, setDiscovering] = React.useState(false)
  const [scanPath, setScanPath] = React.useState("")

  const notify = React.useCallback(
    (message: string, kind: "ok" | "warn" = "ok") => {
      if (kind === "warn") sonnerToast.warning(message)
      else sonnerToast.success(message)
    },
    []
  )

  // 只依赖项目 id、根路径与路径数组：识别结果更新不会改文档，因此不会重复扫描。
  const projectId = project?.id
  const projectRoot = project?.rootPath
  const projectPaths = project?.paths
  React.useEffect(() => {
    if (
      !active ||
      !projectId ||
      !projectRoot ||
      !projectPaths ||
      !detectionAvailable
    ) {
      return
    }
    void refreshProjectInspections(projectId).catch((error: unknown) => {
      notify(
        error instanceof Error ? error.message : "自动识别失败",
        "warn"
      )
    })
  }, [
    active,
    projectId,
    projectRoot,
    projectPaths,
    detectionAvailable,
    notify,
  ])

  const submitProject = (
    submission: ProjectFormSubmission
  ): FieldErrors | null => {
    if (!editingProject) return { _form: "表单已关闭，请重新打开" }
    const result = updateProject(editingProject.id, submission.project)
    if (!result.ok) return result.errors
    notify(`已更新项目「${result.value.name}」`)
    return null
  }

  const submitPath = (draft: ProjectPathDraft): FieldErrors | null => {
    if (!pathForm) return { _form: "表单已关闭，请重新打开" }
    if (!project) return { _form: "项目不存在或已被删除" }
    const result = pathForm.path
      ? updatePath(project.id, pathForm.path.id, draft)
      : addPath(project.id, draft)
    if (!result.ok) return result.errors
    // 新增的路径未必匹配当前筛选，保存后清掉筛选，避免“刚添加就看不见”。
    if (!pathForm.path) {
      setQuery("")
      setStatusFilter("all")
    }
    const suffix = detectionAvailable ? "，正在自动识别" : ""
    notify(
      pathForm.path
        ? `已更新${PATH_KIND_LABEL[result.value.kind]}「${result.value.name}」${suffix}`
        : `已添加${PATH_KIND_LABEL[result.value.kind]}「${result.value.name}」${suffix}`
    )
    return null
  }

  const togglePath = (path: ProjectPath) => {
    if (!project) return
    const result = setPathEnabled(project.id, path.id, !path.enabled)
    if (!result.ok) notify(firstError(result.errors), "warn")
  }

  const inspectPath = async (path: ProjectPath) => {
    if (!project) return
    try {
      const inspection = await refreshPathInspection(project.id, path.id, {
        force: true,
      })
      if (!inspection) return
      if (inspection.status === "ok") {
        notify(`已识别 ${path.name}：${detectedLabel(path.kind, inspection)}`)
      } else {
        notify(`${path.name}：${inspection.message}`, "warn")
      }
    } catch (error) {
      notify(
        error instanceof Error ? error.message : "自动识别失败",
        "warn"
      )
    }
  }

  const inspectAll = async () => {
    if (!project) return
    try {
      const results = await refreshProjectInspections(project.id, {
        force: true,
      })
      const ok = results.filter((item) => item.status === "ok").length
      if (results.length === 0) {
        notify("没有可检测的启用路径", "warn")
        return
      }
      notify(`重新检测完成：${ok}/${results.length} 条路径识别成功`)
    } catch (error) {
      notify(
        error instanceof Error ? error.message : "自动识别失败",
        "warn"
      )
    }
  }

  const discoverAndAdd = async () => {
    if (!project) return
    setDiscovering(true)
    try {
      const discovery = await discoverProjectPaths(project.rootPath, scanPath)
      if (discovery.candidates.length === 0) {
        notify(
          discovery.warnings[0] ?? "未发现可识别的路径，请手动添加",
          "warn"
        )
        return
      }

      const result = addPaths(
        project.id,
        discovery.candidates.map((candidate) => ({
          kind: candidate.kind,
          name: candidate.name,
          path: candidate.path,
          description: candidate.reason,
          enabled: true,
        }))
      )
      if (!result.ok) {
        notify(firstError(result.errors), "warn")
        return
      }
      notify(
        `已从 ${discovery.scanRoot || "指定目录"} 添加 ${
          result.value.length
        } 条推荐路径，正在自动识别${
          discovery.truncated ? "（目录较大，仅扫描了一部分）" : ""
        }`
      )
    } catch (error) {
      notify(
        error instanceof Error ? error.message : "自动发现失败",
        "warn"
      )
    } finally {
      setDiscovering(false)
    }
  }

  const confirmDelete = () => {
    if (!confirmTarget) return
    if (confirmTarget.type === "project") {
      const result = deleteProject(confirmTarget.project.id)
      if (!result.ok) notify(firstError(result.errors), "warn")
      else notify(`已删除项目「${result.value.name}」`)
    } else {
      const result = deletePath(confirmTarget.project.id, confirmTarget.path.id)
      if (!result.ok) notify(firstError(result.errors), "warn")
      else {
        notify(
          `已删除${PATH_KIND_LABEL[result.value.kind]}「${result.value.name}」`
        )
      }
    }
    setConfirmTarget(null)
  }

  const confirmText = confirmTarget ? confirmCopy(confirmTarget) : null
  const enabledPaths = project
    ? project.paths.filter((path) => path.enabled)
    : []
  const detectedCount = enabledPaths.filter(
    (path) => state.inspections[path.id]?.status === "ok"
  ).length
  const pendingCount = enabledPaths.filter(
    (path) => !state.inspections[path.id]
  ).length
  const issueCount = enabledPaths.filter((path) => {
    const inspection = state.inspections[path.id]
    return Boolean(inspection && inspection.status !== "ok")
  }).length
  const currentInspecting = project
    ? project.paths.filter((path) => state.inspecting.includes(path.id)).length
    : 0

  const kindStats = PATH_KINDS.map((kind) => {
    const entry = counts?.[kind] ?? { total: 0, enabled: 0 }
    const detected = project
      ? project.paths.filter(
          (path) =>
            path.kind === kind &&
            path.enabled &&
            state.inspections[path.id]?.status === "ok"
        ).length
      : 0
    return { kind, ...entry, detected }
  })

  const visiblePaths = filterProjectPaths(
    project?.paths ?? [],
    state.inspections,
    { query, status: statusFilter }
  )

  const filtering = query.trim().length > 0 || statusFilter !== "all"
  const visibleByKind: Record<PathKind, ProjectPath[]> = {
    code: [],
    testData: [],
    testCase: [],
  }
  for (const path of visiblePaths) visibleByKind[path.kind].push(path)
  const visibleKinds = filtering
    ? PATH_KINDS.filter((kind) => visibleByKind[kind].length > 0)
    : PATH_KINDS

  const clearFilters = () => {
    setQuery("")
    setStatusFilter("all")
  }

  return (
    <>
      <div className="flex min-h-0 min-w-0 flex-1 gap-[3px] pr-1">
        <div className="flex min-w-0 flex-1 flex-col pt-0 pb-1 pl-[3px]">
          <section
            aria-label="项目配置"
            className="pc-page flex min-h-0 flex-1 flex-col overflow-hidden"
          >
            <header className="pc-head">
              <div className="pc-head-copy">
                <h1>项目配置</h1>
                <p>
                  当前项目的路径与自动识别结果；切换或新增项目请使用标题栏项目下拉。
                </p>
              </div>
              <div className="pc-head-actions">
                {currentInspecting > 0 ? (
                  <span className="pc-scanning" role="status">
                    <Loader2Icon className="pc-spin" aria-hidden="true" />
                    检测中 {currentInspecting}
                  </span>
                ) : null}
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={
                    !detectionAvailable ||
                    !project ||
                    enabledPaths.length === 0 ||
                    currentInspecting > 0
                  }
                  title={
                    detectionAvailable
                      ? "重新扫描当前项目下所有启用路径"
                      : "自动检测需在桌面端运行"
                  }
                  onClick={() => void inspectAll()}
                >
                  <RefreshCwIcon data-icon="inline-start" aria-hidden="true" />
                  全部重新检测
                </Button>
              </div>
            </header>

            {state.warnings.length > 0 ? (
              <div className="pc-banner pc-banner-warning" role="status">
                <TriangleAlertIcon
                  className="pc-banner-icon"
                  aria-hidden="true"
                />
                <div className="pc-banner-copy">
                  <strong>本地配置已自动修复</strong>
                  <ul>
                    {state.warnings.slice(0, 6).map((warning, index) => (
                      <li key={`${index}-${warning}`}>{warning}</li>
                    ))}
                  </ul>
                  {state.warnings.length > 6 ? (
                    <p>还有 {state.warnings.length - 6} 条提示未展开。</p>
                  ) : null}
                </div>
                <button
                  type="button"
                  className="pc-banner-close"
                  aria-label="关闭修复提示"
                  title="关闭修复提示"
                  onClick={dismissProjectConfigWarnings}
                >
                  <XIcon aria-hidden="true" />
                </button>
              </div>
            ) : null}

            {state.persistError ? (
              <div className="pc-banner pc-banner-error" role="alert">
                <TriangleAlertIcon
                  className="pc-banner-icon"
                  aria-hidden="true"
                />
                <div className="pc-banner-copy">
                  <strong>配置未能写入本地存储</strong>
                  <p>{state.persistError}</p>
                </div>
              </div>
            ) : null}

            <div className="pc-detail">
              {project && counts ? (
                <div className="pc-detail-scroll">
                  <header className="pc-project-summary">
                    <span className="pc-summary-icon">
                      <FolderCogIcon className="size-5" aria-hidden="true" />
                    </span>
                    <div className="pc-summary-main">
                      <div className="pc-summary-title">
                        <h2>{project.name}</h2>
                        <Badge variant="secondary">当前项目</Badge>
                      </div>
                      <div className="pc-root-path">
                        <FolderIcon className="size-3.5" aria-hidden="true" />
                        <code title={project.rootPath}>
                          {project.rootPath || "未设置根路径"}
                        </code>
                      </div>
                      {project.description ? (
                        <p className="pc-summary-desc">{project.description}</p>
                      ) : null}
                      <div
                        className="pc-health"
                        data-state={
                          issueCount > 0
                            ? "issue"
                            : pendingCount > 0
                              ? "pending"
                              : "ok"
                        }
                      >
                        <SparklesIcon
                          className="pc-health-icon"
                          aria-hidden="true"
                        />
                        {detectionAvailable ? (
                          <>
                            <span className="pc-health-main">
                              <strong>{detectedCount}</strong> /{" "}
                              {enabledPaths.length} 条启用路径已识别
                            </span>
                            {pendingCount > 0 ? (
                              <span className="pc-health-chip is-pending">
                                {pendingCount} 待检测
                              </span>
                            ) : null}
                            {issueCount > 0 ? (
                              <span className="pc-health-chip is-issue">
                                {issueCount} 有异常
                              </span>
                            ) : null}
                          </>
                        ) : (
                          <span className="pc-health-main">
                            自动识别需在桌面端运行
                          </span>
                        )}
                      </div>
                    </div>
                    <div className="pc-summary-actions">
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => setEditingProject(project)}
                      >
                        <PencilIcon data-icon="inline-start" aria-hidden="true" />
                        编辑项目
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="pc-danger-action"
                        onClick={() =>
                          setConfirmTarget({ type: "project", project })
                        }
                      >
                        <Trash2Icon data-icon="inline-start" aria-hidden="true" />
                        删除
                      </Button>
                    </div>
                  </header>

                  {project.paths.length === 0 ? (
                    <section className="pc-discovery" aria-label="自动发现路径">
                      <span className="pc-discovery-icon">
                        <SparklesIcon className="size-4" aria-hidden="true" />
                      </span>
                      <div className="pc-discovery-copy">
                        <strong>这个项目还没有路径配置</strong>
                        <p>
                          扫描指定目录（默认项目根），自动推荐代码、测试数据与测试用例路径；
                          目录可以在项目外，适合刚克隆或多个仓库并存的项目。
                        </p>
                      </div>
                      <div className="pc-discovery-controls">
                        <Input
                          value={scanPath}
                          onChange={(event) => setScanPath(event.target.value)}
                          placeholder="默认项目根目录，可填其他绝对路径"
                          aria-label="扫描目录"
                          autoComplete="off"
                          spellCheck={false}
                          className="pc-mono"
                        />
                        <Button
                          type="button"
                          size="sm"
                          disabled={!discoveryAvailable || discovering}
                          title={
                            discoveryAvailable
                              ? "扫描指定目录并添加推荐路径"
                              : "自动发现需在桌面端运行"
                          }
                          onClick={() => void discoverAndAdd()}
                        >
                          {discovering ? (
                            <Loader2Icon
                              className="pc-spin"
                              data-icon="inline-start"
                              aria-hidden="true"
                            />
                          ) : (
                            <SparklesIcon
                              data-icon="inline-start"
                              aria-hidden="true"
                            />
                          )}
                          {discovering ? "扫描中…" : "扫描并添加"}
                        </Button>
                      </div>
                    </section>
                  ) : null}

                  <div className="pc-stats" aria-label="路径统计">
                    {kindStats.map((stat) => {
                      const percent =
                        stat.enabled > 0
                          ? Math.round((stat.detected / stat.enabled) * 100)
                          : 0
                      return (
                        <div
                          className="pc-stat"
                          key={stat.kind}
                          data-kind={stat.kind}
                        >
                          <div className="pc-stat-head">
                            <span className="pc-stat-icon" data-kind={stat.kind}>
                              <PathKindIcon
                                kind={stat.kind}
                                className="size-3.5"
                              />
                            </span>
                            <span className="pc-stat-label">
                              {PATH_KIND_LABEL[stat.kind]}
                            </span>
                            <strong className="pc-stat-value">
                              {stat.total}
                            </strong>
                          </div>
                          <div className="pc-stat-meta">
                            <span>{stat.enabled} 启用</span>
                            <span>
                              {detectionAvailable
                                ? `${stat.detected} 已识别`
                                : "自动识别未启用"}
                            </span>
                          </div>
                          {detectionAvailable ? (
                            <span className="pc-stat-bar" aria-hidden="true">
                              <span style={{ width: `${percent}%` }} />
                            </span>
                          ) : null}
                        </div>
                      )
                    })}
                  </div>

                  <div className="pc-toolbar">
                    <div className="pc-toolbar-title">
                      <h2>路径配置</h2>
                      <span className="pc-toolbar-count">
                        {filtering
                          ? `${visiblePaths.length} / ${project.paths.length}`
                          : `${project.paths.length} 条`}
                      </span>
                    </div>
                    <div className="pc-toolbar-controls">
                      <div className="pc-search">
                        <SearchIcon aria-hidden="true" />
                        <input
                          type="search"
                          value={query}
                          onChange={(event) => setQuery(event.target.value)}
                          placeholder="搜索名称、路径或识别结果"
                          aria-label="搜索路径"
                        />
                        {query ? (
                          <button
                            type="button"
                            onClick={() => setQuery("")}
                            aria-label="清空搜索"
                            title="清空搜索"
                          >
                            <XIcon aria-hidden="true" />
                          </button>
                        ) : null}
                      </div>
                      <select
                        className="pc-filter"
                        value={statusFilter}
                        aria-label="按状态筛选路径"
                        onChange={(event) =>
                          setStatusFilter(
                            event.target.value as PathStatusFilter
                          )
                        }
                      >
                        {PATH_STATUS_FILTERS.map((value) => (
                          <option key={value} value={value}>
                            {PATH_STATUS_FILTER_LABEL[value]}
                          </option>
                        ))}
                      </select>
                      {filtering ? (
                        <Button
                          type="button"
                          variant="ghost"
                          size="xs"
                          onClick={clearFilters}
                        >
                          清除筛选
                        </Button>
                      ) : null}
                    </div>
                  </div>

                  {filtering && visiblePaths.length === 0 ? (
                    <div className="pc-filter-empty">
                      <SearchIcon className="pc-filter-empty-icon" aria-hidden="true" />
                      <p>没有匹配的路径</p>
                      <span>试试更短的关键词，或切换到全部状态。</span>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={clearFilters}
                      >
                        清除筛选
                      </Button>
                    </div>
                  ) : (
                    <div className="pc-sections">
                      {visibleKinds.map((kind) => (
                        <PathList
                          key={kind}
                          kind={kind}
                          paths={visibleByKind[kind]}
                          totalCount={counts[kind].total}
                          filtering={filtering}
                          inspections={state.inspections}
                          inspecting={state.inspecting}
                          detectionAvailable={detectionAvailable}
                          onAdd={() => setPathForm({ kind, path: null })}
                          onEdit={(path) =>
                            setPathForm({ kind: path.kind, path })
                          }
                          onDelete={(path) =>
                            setConfirmTarget({
                              type: "path",
                              project,
                              path,
                            })
                          }
                          onToggle={togglePath}
                          onInspect={(path) => void inspectPath(path)}
                        />
                      ))}
                    </div>
                  )}
                </div>
              ) : (
                <div className="pc-empty">
                  <FolderCogIcon className="pc-empty-icon" aria-hidden="true" />
                  <h2>还没有项目</h2>
                  <p>
                    请在标题栏的项目下拉中添加项目，或切换到已有项目。
                    本页只维护当前选中项目的代码、测试数据与测试用例路径。
                  </p>
                </div>
              )}
            </div>

            <div className="pc-page-foot">
              配置只保存在本机，仅对当前项目生效。
            </div>
          </section>
        </div>
      </div>

      {editingProject ? (
        <ProjectFormDialog
          open
          project={editingProject}
          onOpenChange={(open) => {
            if (!open) setEditingProject(null)
          }}
          onSubmit={submitProject}
        />
      ) : null}

      {pathForm ? (
        <PathFormDialog
          open
          kind={pathForm.kind}
          path={pathForm.path}
          onOpenChange={(open) => {
            if (!open) setPathForm(null)
          }}
          onSubmit={submitPath}
        />
      ) : null}

      {confirmTarget && confirmText ? (
        <ConfirmDialog
          open
          title={confirmText.title}
          description={confirmText.description}
          confirmLabel={confirmText.confirmLabel}
          onOpenChange={(open) => {
            if (!open) setConfirmTarget(null)
          }}
          onConfirm={confirmDelete}
        />
      ) : null}
    </>
  )
}
