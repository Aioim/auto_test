/**
 * 项目配置页：当前项目「绑定了什么、能读写哪里、哪里有问题」。
 *
 * 页面维护**项目配置**（引擎 + 根，存在应用数据目录）；项目里的
 * `.autotest/autotest.project.yaml` 是它的生成物，只由 sidecar 生成、页面不手写。
 * 读取 `project.info`、体检 `project.validate`、保存配置 `project.config.set`。
 *
 * 加载失败时保留上一次成功的内容（与工作区数据层同一原则）：切页、重新读取
 * 或体检失败都不该把已经读到的绑定事实清空。
 */

import * as React from "react"

import { toast } from "sonner"

import { FolderOpenIcon, LoaderCircleIcon, RefreshCwIcon, ShieldCheckIcon } from "lucide-react"

import { Button } from "@/components/ui/button"

import { copyText } from "@/features/cases/lib/clipboard"
import {
  getProjectInfo,
  hasWorkspaceChannel,
  recentProjects,
  saveProjectConfig,
  toWorkspaceFailure,
  validateProject,
  type ProjectConfigRoot,
  type ProjectInfo,
  type RecentProject,
} from "@/features/workspace/client"
import { useWorkspaceState } from "@/features/workspace/store"

import { EngineBindingCard } from "./components/engine-binding-card"
import { ProjectConfigCard, type ConfigSaveResult } from "./components/project-config-card"
import { ProjectIdentityCard } from "./components/project-identity-card"
import {
  ProjectEmptyPanel,
  ProjectEmptyState,
  ProjectPageSkeleton,
} from "./components/project-empty-state"
import { RecentProjectsCard } from "./components/recent-projects-card"
import { RootListCard } from "./components/root-list-card"
import { ValidationCard } from "./components/validation-card"
import {
  engineBindingState,
  formatOpenedAt,
  normalizeChecks,
  summarizeChecks,
  type ProjectCheck,
} from "./lib/project-view"

type Phase = "loading" | "ready" | "unsupported" | "failed"

export type ProjectPageProps = {
  /** 打开「打开项目」对话框（侧栏项目切换与空状态共用同一入口）。 */
  onOpenProject?: () => void
  /** 切换 / 重新打开项目；由 App 统一执行，保证外壳与页面同源。 */
  onSelectProject?: (path: string, name: string) => void
  /**
   * 强制重新打开当前项目（重新读项目文件）。与 `onSelectProject` 的区别是
   * 不做「当前项目就只刷新工作区」的短路——生成项目文件后必须走这条。
   */
  onReopenProject?: (path: string) => Promise<void>
}

function clockOf(date: Date): string {
  const pad = (value: number) => (value < 10 ? `0${value}` : String(value))
  return `${pad(date.getHours())}:${pad(date.getMinutes())}`
}

export function ProjectPage({
  onOpenProject,
  onSelectProject,
  onReopenProject,
}: ProjectPageProps) {
  const workspace = useWorkspaceState()

  const [phase, setPhase] = React.useState<Phase>("loading")
  const [info, setInfo] = React.useState<ProjectInfo | null>(null)
  const [failure, setFailure] = React.useState<{ message: string; detail: string | null } | null>(
    null
  )
  const [refreshing, setRefreshing] = React.useState(false)

  const [recent, setRecent] = React.useState<RecentProject[]>([])
  const [recentCurrent, setRecentCurrent] = React.useState<string | null>(null)
  const [recentLoading, setRecentLoading] = React.useState(true)
  const [recentError, setRecentError] = React.useState<string | null>(null)
  const [switching, setSwitching] = React.useState<string | null>(null)

  const [checks, setChecks] = React.useState<ProjectCheck[] | null>(null)
  const [validationValid, setValidationValid] = React.useState<boolean | null>(null)
  const [validationError, setValidationError] = React.useState<string | null>(null)
  const [checkedAt, setCheckedAt] = React.useState<string | null>(null)
  const [validating, setValidating] = React.useState(false)

  const [savingConfig, setSavingConfig] = React.useState(false)
  const [configResult, setConfigResult] = React.useState<ConfigSaveResult | null>(null)

  // 刷新失败时用来判断「有没有旧内容可以留着」；放进 state 会让 load 的依赖抖动。
  const infoRef = React.useRef<ProjectInfo | null>(null)
  React.useEffect(() => {
    infoRef.current = info
  }, [info])

  const load = React.useCallback(async (mode: "initial" | "refresh" = "initial") => {
    if (!hasWorkspaceChannel()) {
      setPhase("unsupported")
      return
    }
    if (mode === "refresh") setRefreshing(true)
    try {
      const next = await getProjectInfo()
      const previousRoot = infoRef.current?.project?.root ?? null
      const nextRoot = next.project?.root ?? null
      // 项目换了：上一次的体检结论、体检时刻与生成结果都不再属于当前项目。
      if (previousRoot !== nextRoot) {
        setChecks(null)
        setValidationValid(null)
        setValidationError(null)
        setCheckedAt(null)
        setConfigResult(null)
        setSwitching(null)
      }
      setInfo(next)
      setFailure(null)
      setPhase("ready")
    } catch (reason) {
      const failed = toWorkspaceFailure(reason)
      if (failed.code === "E_NO_PROVIDER") {
        setPhase("unsupported")
      } else if (infoRef.current) {
        // 已有内容：保留页面，只提示这次刷新失败。
        toast.error(`读取项目配置失败：${failed.message}`)
      } else {
        setFailure({ message: failed.message, detail: failed.detail ?? null })
        setPhase("failed")
      }
    } finally {
      if (mode === "refresh") setRefreshing(false)
    }
  }, [])

  const loadRecent = React.useCallback(() => {
    if (!hasWorkspaceChannel()) {
      setRecentLoading(false)
      return
    }
    setRecentLoading(true)
    void recentProjects()
      .then((payload) => {
        setRecent(payload.recent)
        setRecentCurrent(payload.current)
        setRecentError(null)
      })
      .catch((reason: unknown) => {
        setRecentError(toWorkspaceFailure(reason).message)
      })
      .finally(() => setRecentLoading(false))
  }, [])

  // 打开 / 切换项目后重新读绑定与最近项目：页面不会停留在上一个项目上。
  React.useEffect(() => {
    void load()
    loadRecent()
  }, [load, loadRecent, workspace.workspaceId])

  const project = info?.project ?? null
  const binding = engineBindingState(project)

  const copy = React.useCallback((text: string, note: string) => {
    void copyText(text).then((ok) => {
      if (ok) toast.success(note)
      else toast.error("复制失败：剪贴板不可用")
    })
  }, [])

  const reopen = React.useCallback(async () => {
    if (!project) return
    if (!onReopenProject) {
      // 没有外壳回调时退化为「原地重读」，至少刷新项目文件与体检结果。
      setRefreshing(true)
      await load("refresh")
      loadRecent()
      return
    }
    setRefreshing(true)
    try {
      await onReopenProject(project.root)
      await load("refresh")
      loadRecent()
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : "重新打开项目失败")
    } finally {
      setRefreshing(false)
    }
  }, [load, loadRecent, onReopenProject, project])

  const runValidate = React.useCallback(async () => {
    if (!project) return
    setValidating(true)
    setValidationError(null)
    try {
      const result = await validateProject(project.root)
      const next = normalizeChecks(result.checks)
      setChecks(next)
      setValidationValid(result.valid)
      setCheckedAt(clockOf(new Date()))
      const summary = summarizeChecks(next)
      if (summary.error > 0) {
        toast.warning(`体检发现 ${summary.error} 项错误、${summary.warn} 项提示`)
      } else if (summary.warn > 0) {
        toast.success(`体检通过，${summary.warn} 项提示`)
      } else {
        toast.success("体检全部通过")
      }
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : "体检失败"
      setValidationError(message)
      toast.error(`体检失败：${message}`)
    } finally {
      setValidating(false)
    }
  }, [project])

  const saveConfig = React.useCallback(
    async ({
      roots,
      python,
    }: {
      roots: ProjectConfigRoot[]
      python: string | null
    }) => {
      setSavingConfig(true)
      setConfigResult(null)
      try {
        const result = await saveProjectConfig({ roots, python })
        // 配置保存后立刻重新打开项目：否则 currentRoot 不变，用例/数据页不会
        // 重读工作区，用户会以为“配置了却加载不出来”。重开失败不算保存失败。
        let reopened = false
        if (project && onReopenProject) {
          try {
            await onReopenProject(project.root)
            reopened = true
          } catch (reason) {
            console.warn("项目配置已保存，但重新打开项目失败", reason)
            reopened = false
          }
        }
        setConfigResult({
          tone: "ok",
          text: reopened
            ? `已保存配置并重新打开项目（生成 ${result.relative}）`
            : `已保存配置并生成 ${result.relative}`,
          detail: `${result.roots.length} 个根 · ${
            result.python
              ? `Python ${result.python.split(/[\\/]/).pop()}`
              : "Python 自动选择"
          }${reopened ? " · 用例/数据已按新根重读" : " · 重新打开项目后生效"}`,
        })
        toast.success(reopened ? "项目配置已保存，已重新打开" : "项目配置已保存")
        await load("refresh")
        loadRecent()
        // 根变了，旧体检结论作废。
        setChecks(null)
        setValidationValid(null)
        setCheckedAt(null)
      } catch (reason) {
        const message = reason instanceof Error ? reason.message : "保存项目配置失败"
        setConfigResult({ tone: "error", text: "保存失败", detail: message })
        toast.error(message)
      } finally {
        setSavingConfig(false)
      }
    },
    [load, loadRecent, onReopenProject, project]
  )

  const selectRecent = React.useCallback(
    (path: string, name: string) => {
      if (!onSelectProject) return
      setSwitching(path)
      onSelectProject(path, name)
      // App 的切换是异步的；转圈只用于防重复点击，1.5s 后自动收起。
      window.setTimeout(() => setSwitching((value) => (value === path ? null : value)), 1500)
    },
    [onSelectProject]
  )

  const recentCard = (
    <RecentProjectsCard
      recent={recent}
      current={recentCurrent}
      loading={recentLoading}
      error={recentError}
      switching={switching}
      onSelect={selectRecent}
      onOpenOther={onOpenProject}
    />
  )

  return (
    <section
      className="flex h-full min-h-0 w-full min-w-0 flex-col bg-muted/40"
      aria-label="项目配置"
    >
      <header className="flex min-h-[46px] flex-none flex-wrap items-center gap-x-3 gap-y-1 border-b border-border bg-background px-3.5 py-2">
        <h1 className="m-0 shrink-0 text-base leading-tight font-semibold tracking-tight">
          项目配置
        </h1>
        {project ? (
          <code
            className="min-w-0 max-w-[46ch] truncate font-mono text-[11px] text-muted-foreground"
            title={project.root}
          >
            {project.root}
          </code>
        ) : null}
        {/*
         * 没有 sidecar 通道时，「体检 / 重新读取」必然失败，干脆不显示：
         * 留给用户一个点了就报错的按钮，比没有按钮更糟。
         */}
        {phase !== "unsupported" ? (
          <div className="ml-auto flex shrink-0 items-center gap-1.5">
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={!project || validating}
              onClick={() => void runValidate()}
              title="逐项检查项目文件、引擎、工具链、根与 Git（只读，会探测工具链）"
            >
              {validating ? (
                <LoaderCircleIcon className="size-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <ShieldCheckIcon className="size-3.5" aria-hidden="true" />
              )}
              体检
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={!project || refreshing}
              onClick={() => void reopen()}
              title="重新读取项目文件、引擎绑定与根"
            >
              <RefreshCwIcon
                className={refreshing ? "size-3.5 animate-spin" : "size-3.5"}
                aria-hidden="true"
              />
              重新读取
            </Button>
            {onOpenProject ? (
              <Button type="button" size="sm" onClick={onOpenProject}>
                <FolderOpenIcon className="size-3.5" aria-hidden="true" />
                添加项目…
              </Button>
            ) : null}
          </div>
        ) : null}
      </header>

      <div className="min-h-0 flex-1 overflow-auto">
        {phase === "loading" ? (
          <ProjectPageSkeleton />
        ) : phase === "unsupported" ? (
          <ProjectEmptyState tone="unsupported" />
        ) : phase === "failed" ? (
          <ProjectEmptyState
            tone="failed"
            message={failure?.message}
            detail={failure?.detail}
            onRetry={() => void load()}
          />
        ) : !project ? (
          <div className="flex min-h-full w-full items-start justify-center p-4">
            <div className="w-full max-w-[520px] space-y-3">
              <ProjectEmptyPanel tone="empty" onOpenProject={onOpenProject} />
              {recent.length > 0 || recentError ? recentCard : null}
            </div>
          </div>
        ) : (
          <div className="w-full min-w-0 space-y-3 px-3.5 py-4">
            <ProjectIdentityCard
              project={project}
              openedAt={formatOpenedAt(project.openedAt)}
              onCopy={copy}
            />

            <div className="grid items-start gap-3 xl:grid-cols-[minmax(0,1fr)_minmax(300px,360px)]">
              <div className="min-w-0 space-y-3">
                <EngineBindingCard
                  binding={binding}
                  engine={info?.engine ?? null}
                  python={project.python}
                />
                <RootListCard
                  roots={project.roots}
                  checks={checks ?? []}
                  checked={checks !== null}
                  onCopy={copy}
                />
                <ValidationCard
                  checks={checks}
                  valid={validationValid}
                  busy={validating}
                  error={validationError}
                  checkedAt={checkedAt}
                  onValidate={() => void runValidate()}
                  disabled={!project}
                />
              </div>

              <div className="min-w-0 space-y-3">
                <ProjectConfigCard
                  /* 保存成功后 updatedAt 变化会重建卡片：编辑器回到「已保存」状态，
                     未保存的草稿不会跨项目或跨保存混在一起。 */
                  key={`${project.root}:${info?.config?.updatedAt ?? "unconfigured"}`}
                  config={info?.config ?? null}
                  busy={savingConfig}
                  result={configResult}
                  onSave={(options) => void saveConfig(options)}
                  onReopen={() => void reopen()}
                />
                {recentCard}
              </div>
            </div>
          </div>
        )}
      </div>
    </section>
  )
}
