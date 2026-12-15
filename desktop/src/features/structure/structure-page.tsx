/**
 * V5 workspace structure page.
 *
 * This page is deliberately independent of the legacy project/engine state:
 * adding a workspace scans the selected directory read-only and shows the
 * component/test-scope map. It does not run project code.
 */

import * as React from "react"
import { toast } from "sonner"
import {
  CheckCircle2Icon,
  CircleSlash2Icon,
  FileTextIcon,
  FolderGit2Icon,
  FolderOpenIcon,
  FolderPlusIcon,
  FolderTreeIcon,
  GitBranchIcon,
  LayersIcon,
  LoaderCircleIcon,
  PlusIcon,
  RefreshCwIcon,
  Trash2Icon,
  TriangleAlertIcon,
} from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { cn } from "cn"

import { pickDirectory } from "@/lib/pick-directory"

import {
  cancelScanJob,
  getScanJob,
  getResolved,
  getWorkspace,
  hasStructureChannel,
  listWorkspaces,
  onScanJobEvent,
  relocateWorkspace,
  removeWorkspace,
  resolveScope,
  selectWorkspace as selectWorkspaceRequest,
  setComponentOverride,
  startAddWorkspaceJob,
  startProjectInitJob,
  startRescanWorkspaceJob,
  type Component,
  type ProjectInitRequest,
  type Role,
  type ResolvedExecution,
  type ScanJob,
  type Side,
  type TestScope,
  type Workspace,
  type WorkspaceList,
} from "./client"
import {
  AddWorkspaceDialog,
  type AddWorkspaceMode,
} from "./components/add-workspace-dialog"
import { RunPanel } from "./components/run-panel"
import { RuntimePanel } from "./components/runtime-panel"
import { SemanticPanel } from "./components/semantic-panel"
import {
  ROLE_TONES,
  componentDepth,
  componentPathLabel,
  confidenceLabel,
  formatScannedAt,
  roleLabel,
  runnerLabel,
  sideLabel,
  sortComponents,
  sortScopes,
  workspaceCounts,
} from "./lib/view"

export type StructurePageProps = {
  active?: boolean
  onCountChange?: (count: number) => void
}

const EMPTY_LIST: WorkspaceList = { current: null, workspaces: [] }

function failureMessage(reason: unknown): string {
  if (reason instanceof Error) return reason.message
  if (typeof reason === "string") return reason
  return "工作区操作失败"
}

function scanJobKindLabel(kind: string): string {
  if (kind === "add") return "添加工作区"
  if (kind === "init") return "新建测试项目"
  return "重新扫描"
}

function scanJobActive(job: ScanJob | null): boolean {
  return job?.state === "queued" || job?.state === "running"
}

function nearestComponentForPath(
  workspace: Workspace,
  path: string
): Component | null {
  const components = sortComponents(workspace.components)
  const candidates = components.filter(
    (component) =>
      component.path === "." ||
      path === component.path ||
      path.startsWith(`${component.path}/`)
  )
  if (candidates.length === 0) return components[0] ?? null
  return candidates.sort((left, right) => right.path.length - left.path.length)[0]
}

function RoleBadge({ role }: { role: Component["role"] }) {
  return (
    <Badge
      variant="outline"
      className={cn("h-[22px] border px-2 text-[11px]", ROLE_TONES[role])}
    >
      {roleLabel(role)}
    </Badge>
  )
}

function SideBadges({ sides }: { sides: Component["sides"] }) {
  if (sides.length === 0) {
    return <span className="text-[11px] text-muted-foreground">—</span>
  }
  return (
    <span className="flex flex-wrap gap-1">
      {sides.map((side) => (
        <Badge
          key={side}
          variant="secondary"
          className="h-[20px] px-1.5 text-[10.5px]"
        >
          {sideLabel(side)}
        </Badge>
      ))}
    </span>
  )
}

function StackBadges({ values }: { values: string[] }) {
  if (values.length === 0) {
    return <span className="text-[11px] text-muted-foreground">—</span>
  }
  return (
    <span className="flex flex-wrap gap-1">
      {values.map((value) => (
        <Badge
          key={value}
          variant="ghost"
          className="h-[20px] bg-muted px-1.5 text-[10.5px] text-muted-foreground"
        >
          {value}
        </Badge>
      ))}
    </span>
  )
}

function runtimeStateLabel(state: string | null | undefined): string {
  switch (state) {
    case "ready":
      return "运行时可用"
    case "missing":
      return "缺少运行时"
    case "explicit-invalid":
      return "显式运行时无效"
    case "project-incompatible":
      return "项目运行时不满足要求"
    default:
      return "未检查"
  }
}

function ScopeCard({
  workspaceId,
  scope,
}: {
  workspaceId: string
  scope: TestScope
}) {
  const [resolved, setResolved] = React.useState<ResolvedExecution | null>(null)
  const [loading, setLoading] = React.useState(scope.supported)
  const [resolving, setResolving] = React.useState(false)
  const [error, setError] = React.useState<string | null>(null)

  React.useEffect(() => {
    if (!scope.supported) {
      setLoading(false)
      return
    }
    let alive = true
    setLoading(true)
    void getResolved(workspaceId, scope.id)
      .then((next) => {
        if (alive) setResolved(next)
      })
      .catch((reason: unknown) => {
        if (alive) setError(failureMessage(reason))
      })
      .finally(() => {
        if (alive) setLoading(false)
      })
    return () => {
      alive = false
    }
  }, [scope.id, scope.supported, workspaceId])

  const resolve = React.useCallback(async () => {
    if (resolving) return
    setResolving(true)
    setError(null)
    try {
      const next = await resolveScope(workspaceId, scope.id)
      setResolved(next)
    } catch (reason) {
      setError(failureMessage(reason))
    } finally {
      setResolving(false)
    }
  }, [resolving, scope.id, workspaceId])

  const failed = resolved?.error ?? null

  return (
    <div className="rounded-xl border border-border/80 bg-background p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-muted">
          {scope.supported ? (
            <CheckCircle2Icon className="size-3.5 text-emerald-600" />
          ) : (
            <CircleSlash2Icon className="size-3.5 text-muted-foreground" />
          )}
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-xs font-semibold text-foreground">
              {runnerLabel(scope.runner)}
            </span>
            <Badge
              variant="outline"
              className="h-[20px] px-1.5 text-[10px] text-muted-foreground"
            >
              {scope.supported ? "首期适配器" : "仅识别"}
            </Badge>
            {scope.overrideSource ? (
              <Badge
                variant="outline"
                className="h-[20px] border-amber-500/30 bg-amber-500/10 px-1.5 text-[10px] text-amber-700 dark:text-amber-300"
              >
                autotest.toml
              </Badge>
            ) : null}
          </div>
          <div className="mt-0.5 truncate text-[11px] text-muted-foreground">
            配置根：{componentPathLabel(scope.root)}
            {scope.configPath ? ` · ${scope.configPath}` : " · 未找到显式配置"}
          </div>
        </div>
        <div className="text-right">
          <div className="text-[11px] font-medium tabular-nums text-foreground">
            {scope.testFileCount} 个测试文件
          </div>
          <div className="text-[10.5px] text-muted-foreground">
            静态候选
          </div>
        </div>
      </div>

      {scope.testPaths.length > 0 ? (
        <div className="mt-2 flex flex-wrap gap-1">
          {scope.testPaths.slice(0, 8).map((path) => (
            <span
              key={path}
              className="max-w-full truncate rounded-md bg-muted px-1.5 py-0.5 font-mono text-[10.5px] text-muted-foreground"
              title={path}
            >
              {path}
            </span>
          ))}
          {scope.testPaths.length > 8 ? (
            <span className="text-[10.5px] text-muted-foreground">
              +{scope.testPaths.length - 8}
            </span>
          ) : null}
        </div>
      ) : null}

      {scope.supported ? (
        <div className="mt-2 border-t border-border/60 pt-2">
          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="xs"
              variant="outline"
              onClick={() => void resolve()}
              disabled={resolving || loading}
              title="用该作用域的 Python 运行 pytest 原生配置解析；不会收集或运行测试"
            >
              {resolving ? (
                <LoaderCircleIcon className="animate-spin" />
              ) : (
                <RefreshCwIcon />
              )}
              {resolving ? "解析中…" : resolved ? "重新解析" : "解析配置"}
            </Button>
            {loading && !resolved ? (
              <span className="text-[10.5px] text-muted-foreground">
                读取解析缓存…
              </span>
            ) : resolved ? (
              <span className="flex flex-wrap items-center gap-1.5">
                <Badge
                  variant="outline"
                  className={cn(
                    "h-[20px] px-1.5 text-[10px]",
                    resolved.stale
                      ? "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300"
                      : resolved.state === "resolved"
                        ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                        : "border-destructive/30 bg-destructive/10 text-destructive"
                  )}
                >
                  {resolved.stale
                    ? "已过期"
                    : resolved.state === "resolved"
                      ? "已解析"
                      : "解析失败"}
                </Badge>
                <span className="text-[10.5px] text-muted-foreground">
                  {formatScannedAt(resolved.resolvedAt)}
                </span>
              </span>
            ) : (
              <span className="text-[10.5px] text-muted-foreground">
                尚未解析
              </span>
            )}
          </div>
          <p className="m-0 mt-2 text-[10.5px] leading-relaxed text-muted-foreground">
            解析会以该作用域的项目运行时启动 pytest，可能执行 conftest 和已安装插件，
            但会在收集/运行测试前退出；结果只作为索引缓存，运行仍以项目框架配置为准。
          </p>
          {resolved?.stale && resolved.staleReason ? (
            <p className="m-0 mt-2 rounded-md border border-amber-500/30 bg-amber-500/10 px-2.5 py-2 text-[11px] text-amber-800 dark:text-amber-200">
              配置或运行时已变化：{resolved.staleReason}
            </p>
          ) : null}
          {error ? (
            <p className="m-0 mt-2 rounded-md border border-destructive/30 bg-destructive/10 px-2.5 py-2 text-[11px] text-destructive">
              {error}
            </p>
          ) : null}
          {failed ? (
            <div className="mt-2 rounded-md border border-destructive/30 bg-destructive/5 px-2.5 py-2">
              <div className="text-[11px] font-medium text-destructive">
                {failed.code} · {failed.message}
              </div>
              {failed.detail ? (
                <pre className="mt-1.5 max-h-32 overflow-auto whitespace-pre-wrap break-words font-mono text-[10.5px] leading-relaxed text-muted-foreground">
                  {failed.detail}
                </pre>
              ) : null}
            </div>
          ) : null}
          {resolved?.state === "resolved" ? (
            <div className="mt-2 grid gap-x-4 gap-y-1.5 rounded-lg bg-muted/30 px-2.5 py-2 text-[11px] sm:grid-cols-2">
              <div className="min-w-0">
                <span className="text-muted-foreground">配置来源：</span>
                <span className="break-all">
                  {resolved.inipathRelative ??
                    resolved.inipath ??
                    "pytest 默认"}
                </span>
              </div>
              <div className="min-w-0">
                <span className="text-muted-foreground">rootdir：</span>
                <span className="break-all">
                  {resolved.rootdirRelative ?? resolved.rootdir ?? "—"}
                </span>
              </div>
              <div className="min-w-0 sm:col-span-2">
                <span className="text-muted-foreground">testpaths：</span>
                <span className="break-all">
                  {resolved.testpaths.length > 0
                    ? resolved.testpaths.join(", ")
                    : "未显式设置（pytest 默认收集）"}
                </span>
              </div>
              <div className="min-w-0">
                <span className="text-muted-foreground">markers：</span>
                <span>
                  {resolved.markers.length > 0
                    ? resolved.markers.map((marker) => marker.name).join(", ")
                    : "无"}
                </span>
              </div>
              <div className="min-w-0">
                <span className="text-muted-foreground">addopts：</span>
                <span className="break-all">
                  {resolved.addopts.length > 0
                    ? resolved.addopts.join(" ")
                    : "无"}
                </span>
              </div>
              <div className="min-w-0 sm:col-span-2">
                <span className="text-muted-foreground">运行时：</span>
                {resolved.runtime ? (
                  <span className="break-all">
                    {resolved.runtime.source} ·{" "}
                    {resolved.runtime.path} · Python{" "}
                    {resolved.runtime.pythonVersion ?? "?"} · pytest{" "}
                    {resolved.runtime.pytestVersion ?? "?"}
                  </span>
                ) : (
                  <span>
                    {runtimeStateLabel(resolved.runtimeState)}
                  </span>
                )}
              </div>
              {resolved.provenance.length > 0 ? (
                <details className="min-w-0 sm:col-span-2">
                  <summary className="cursor-pointer text-[10.5px] text-muted-foreground">
                    来源链与解析输入（{resolved.provenance.length} 项）
                  </summary>
                  <div className="mt-1.5 flex flex-col gap-1">
                    {resolved.provenance.map((entry) => (
                      <div
                        key={`${entry.field}:${entry.source}`}
                        className="text-[10.5px] leading-relaxed"
                      >
                        <span className="font-mono text-foreground">
                          {entry.field}
                        </span>
                        <span className="text-muted-foreground">
                          {" "}← {entry.source}：{entry.value}
                        </span>
                      </div>
                    ))}
                  </div>
                </details>
              ) : null}
            </div>
          ) : null}
          <SemanticPanel workspaceId={workspaceId} scope={scope} />
          <RunPanel workspaceId={workspaceId} scope={scope} />
        </div>
      ) : (
        <p className="m-0 mt-2 text-[11px] leading-relaxed text-muted-foreground">
          {scope.unsupportedReason ??
            "首期只内置 pytest 适配器；该框架已识别，暂不支持解析和运行。"}
        </p>
      )}
    </div>
  )
}

function DetailRows({ component }: { component: Component }) {
  const rows: Array<[string, React.ReactNode]> = [
    ["角色", roleLabel(component.role)],
    ["端类型", <SideBadges key="sides" sides={component.sides} />],
    ["语言", <StackBadges key="languages" values={component.languages} />],
    ["技术栈", <StackBadges key="stacks" values={component.stacks} />],
    ["置信度", confidenceLabel(component.confidence)],
    [
      "VCS",
      component.vcs.kind === "none" ? (
        <span className="text-muted-foreground">未发现 Git 仓库</span>
      ) : (
        <span className="inline-flex items-center gap-1.5">
          <GitBranchIcon className="size-3.5 text-muted-foreground" />
          {componentPathLabel(component.vcs.root)}
        </span>
      ),
    ],
    [
      "清单",
      component.manifests.length === 0 ? (
        <span className="text-muted-foreground">由测试配置/测试文件推断</span>
      ) : (
        <span className="flex flex-wrap gap-1">
          {component.manifests.map((manifest) => (
            <span
              key={`${manifest.path}:${manifest.ecosystem}`}
              className="rounded-md bg-muted px-1.5 py-0.5 font-mono text-[10.5px] text-muted-foreground"
            >
              {manifest.path}
            </span>
          ))}
        </span>
      ),
    ],
  ]
  return (
    <div className="grid gap-x-6 gap-y-2 sm:grid-cols-2">
      {rows.map(([label, value]) => (
        <div key={label} className="flex min-w-0 items-start gap-2 text-xs">
          <span className="w-14 shrink-0 text-muted-foreground">{label}</span>
          <span className="min-w-0 flex-1 break-words text-foreground">
            {value}
          </span>
        </div>
      ))}
    </div>
  )
}

const ROLE_OPTIONS: Role[] = [
  "business",
  "test-project",
  "test-framework",
  "shared",
  "infra",
  "container",
  "unknown",
]

const SIDE_OPTIONS: Side[] = [
  "frontend",
  "backend",
  "desktop",
  "mobile",
  "fullstack",
  "shared",
  "unknown",
]

function LabelOverride({
  workspaceId,
  component,
  onWorkspaceChange,
}: {
  workspaceId: string
  component: Component
  onWorkspaceChange: (workspace: Workspace) => void
}) {
  const [role, setRole] = React.useState<Role>(component.role)
  const [sides, setSides] = React.useState<Side[]>(component.sides)
  const [busy, setBusy] = React.useState(false)
  const [error, setError] = React.useState<string | null>(null)

  const toggleSide = React.useCallback((side: Side) => {
    setSides((current) =>
      current.includes(side)
        ? current.filter((value) => value !== side)
        : [...current, side]
    )
  }, [])

  const applyUpdated = React.useCallback(
    (updated: Workspace) => {
      onWorkspaceChange(updated)
      const next = updated.components.find(
        (item) => item.id === component.id
      )
      if (next) {
        setRole(next.role)
        setSides(next.sides)
      }
    },
    [component.id, onWorkspaceChange]
  )

  const save = React.useCallback(async () => {
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      const updated = await setComponentOverride(
        workspaceId,
        component.path,
        role,
        sides,
        false
      )
      applyUpdated(updated)
      toast.success("已写入 autotest.toml，并重新扫描")
    } catch (reason) {
      setError(failureMessage(reason))
    } finally {
      setBusy(false)
    }
  }, [applyUpdated, busy, component.path, role, sides, workspaceId])

  const clear = React.useCallback(async () => {
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      const updated = await setComponentOverride(
        workspaceId,
        component.path,
        null,
        null,
        true
      )
      applyUpdated(updated)
      toast.success("已移除该组件的标签覆盖")
    } catch (reason) {
      setError(failureMessage(reason))
    } finally {
      setBusy(false)
    }
  }, [applyUpdated, busy, component.path, workspaceId])

  return (
    <section className="rounded-2xl border border-border/80 bg-background p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="m-0 text-[13px] font-semibold">标签纠正</h3>
        {component.overrideSource ? (
          <Badge
            variant="outline"
            className="h-[20px] border-amber-500/30 bg-amber-500/10 px-1.5 text-[10px] text-amber-700 dark:text-amber-300"
          >
            当前来自 autotest.toml
          </Badge>
        ) : null}
      </div>
      <p className="m-0 mt-1 text-[11px] leading-relaxed text-muted-foreground">
        只把纠正写入工作区根目录的 autotest.toml；不会生成其他项目文件，也不会授予写入或运行权限。
      </p>
      <div className="mt-3 flex flex-wrap items-end gap-4">
        <label className="flex flex-col gap-1 text-[11px] text-muted-foreground">
          角色
          <select
            value={role}
            onChange={(event) => setRole(event.target.value as Role)}
            disabled={busy}
            className="h-8 min-w-[150px] rounded-lg border border-border bg-background px-2 text-xs text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring/40 disabled:opacity-60"
          >
            {ROLE_OPTIONS.map((option) => (
              <option key={option} value={option}>
                {roleLabel(option)}
              </option>
            ))}
          </select>
        </label>
        <div className="flex min-w-0 flex-col gap-1 text-[11px] text-muted-foreground">
          端类型（可多选）
          <div className="flex flex-wrap gap-1">
            {SIDE_OPTIONS.map((option) => {
              const active = sides.includes(option)
              return (
                <button
                  key={option}
                  type="button"
                  aria-pressed={active}
                  disabled={busy}
                  onClick={() => toggleSide(option)}
                  className={cn(
                    "h-7 rounded-full border px-2.5 text-[11px] transition-colors disabled:opacity-60",
                    active
                      ? "border-foreground bg-foreground text-background"
                      : "border-border bg-background text-muted-foreground hover:bg-muted"
                  )}
                >
                  {sideLabel(option)}
                </button>
              )
            })}
          </div>
        </div>
      </div>
      {error ? (
        <p className="m-0 mt-2 rounded-md border border-destructive/30 bg-destructive/10 px-2.5 py-2 text-[11px] text-destructive">
          {error}
        </p>
      ) : null}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <Button
          size="sm"
          variant="outline"
          onClick={() => void save()}
          disabled={busy}
        >
          {busy ? <LoaderCircleIcon className="animate-spin" /> : null}
          保存到 autotest.toml
        </Button>
        {component.overrideSource ? (
          <Button
            size="sm"
            variant="ghost"
            onClick={() => void clear()}
            disabled={busy}
          >
            移除覆盖
          </Button>
        ) : null}
        <span className="text-[10.5px] text-muted-foreground">
          自动判定与覆盖分离；重新扫描后仍保留
        </span>
      </div>
    </section>
  )
}

function ComponentDetail({
  workspace,
  component,
  onWorkspaceChange,
}: {
  workspace: Workspace
  component: Component
  onWorkspaceChange: (workspace: Workspace) => void
}) {
  const scopes = sortScopes(component.testScopes)
  return (
    <div className="flex flex-col gap-4">
      <section className="rounded-2xl border border-border/80 bg-background p-4">
        <div className="flex flex-wrap items-start gap-3">
          <div className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-muted">
            <LayersIcon className="size-5 text-muted-foreground" />
          </div>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="m-0 truncate text-[15px] font-semibold tracking-tight">
                {component.name}
              </h2>
              <RoleBadge role={component.role} />
              {component.status === "missing" ? (
                <Badge
                  variant="destructive"
                  className="h-[22px] px-2 text-[11px]"
                >
                  目录缺失
                </Badge>
              ) : null}
              {component.overrideSource ? (
                <Badge
                  variant="outline"
                  className="h-[22px] border-amber-500/30 bg-amber-500/10 px-2 text-[11px] text-amber-700 dark:text-amber-300"
                >
                  已手动纠正
                </Badge>
              ) : null}
            </div>
            <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted-foreground">
              <span className="font-mono">{componentPathLabel(component.path)}</span>
              <span className="truncate">{component.id}</span>
              {component.packageName ? <span>{component.packageName}</span> : null}
              {component.version ? <span>v{component.version}</span> : null}
            </div>
          </div>
        </div>

        <div className="mt-4 border-t border-border/70 pt-3">
          <DetailRows component={component} />
        </div>
      </section>

      <LabelOverride
        key={`${workspace.id}:${component.id}:${component.role}:${component.sides.join(",")}:${component.overrideSource}`}
        workspaceId={workspace.id}
        component={component}
        onWorkspaceChange={onWorkspaceChange}
      />

      <RuntimePanel
        key={`${workspace.id}:${component.id}`}
        workspaceId={workspace.id}
        component={component}
      />

      <section className="rounded-2xl border border-border/80 bg-background p-4">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="m-0 text-[13px] font-semibold">测试作用域</h3>
          <span className="text-[11px] text-muted-foreground">
            {scopes.length} 个
          </span>
        </div>
        <p className="m-0 mt-1 text-[11px] leading-relaxed text-muted-foreground">
          作用域是配置解析、语义分析和运行的单元。路径与参数最终以框架原生解析为准，
          这里的路径只是静态发现候选。
        </p>
        <div className="mt-3 flex flex-col gap-2">
          {scopes.length === 0 ? (
            <div className="rounded-xl border border-dashed border-border p-4 text-xs text-muted-foreground">
              没有识别到测试作用域。该组件仍可作为业务代码/共享库浏览。
            </div>
          ) : (
            scopes.map((scope) => (
              <ScopeCard
                key={`${workspace.id}:${workspace.scannedAt}:${scope.id}`}
                workspaceId={workspace.id}
                scope={scope}
              />
            ))
          )}
        </div>
      </section>

      <section className="rounded-2xl border border-border/80 bg-background p-4">
        <h3 className="m-0 text-[13px] font-semibold">判定证据</h3>
        <p className="m-0 mt-1 text-[11px] leading-relaxed text-muted-foreground">
          标签由清单、依赖、配置和测试文件加权得出；证据不足时会明确显示未识别。
        </p>
        <div className="mt-3 flex flex-col gap-1.5">
          {component.evidence.length === 0 ? (
            <div className="text-xs text-muted-foreground">暂无证据</div>
          ) : (
            component.evidence.map((evidence, index) => (
              <div
                key={`${evidence.file}:${evidence.signal}:${index}`}
                className="flex items-start gap-2 rounded-lg bg-muted/50 px-2.5 py-2"
              >
                <FileTextIcon className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />
                <div className="min-w-0 flex-1">
                  <div className="break-words text-[11.5px] text-foreground">
                    {evidence.signal}
                  </div>
                  <div className="mt-0.5 break-all font-mono text-[10.5px] text-muted-foreground">
                    {evidence.file}
                  </div>
                </div>
                <span className="shrink-0 text-[10px] tabular-nums text-muted-foreground">
                  {Math.round(evidence.weight * 100)}%
                </span>
              </div>
            ))
          )}
        </div>
      </section>

      {workspace.warnings.length > 0 ? (
        <section className="rounded-2xl border border-amber-500/30 bg-amber-500/5 p-4">
          <h3 className="m-0 flex items-center gap-1.5 text-[13px] font-semibold">
            <TriangleAlertIcon className="size-4 text-amber-600" />
            扫描提示
          </h3>
          <div className="mt-2 flex flex-col gap-1.5">
            {workspace.warnings.map((warning, index) => (
              <div
                key={`${warning.code}:${warning.path ?? ""}:${index}`}
                className="text-[11.5px] leading-relaxed text-amber-800 dark:text-amber-200"
              >
                {warning.message}
                {warning.path ? (
                  <span className="ml-1 font-mono text-[10.5px] opacity-80">
                    ({warning.path})
                  </span>
                ) : null}
              </div>
            ))}
          </div>
        </section>
      ) : null}
    </div>
  )
}

function EmptyState({
  onAdd,
  onCreate,
  busy = false,
}: {
  onAdd: () => void
  onCreate: () => void
  busy?: boolean
}) {
  return (
    <div className="flex min-h-0 flex-1 flex-col items-center justify-center px-6">
      <div className="flex size-14 items-center justify-center rounded-2xl bg-muted">
        <FolderTreeIcon className="size-7 text-muted-foreground" />
      </div>
      <h1 className="m-0 mt-4 text-lg font-semibold tracking-tight">
        添加或新建工作区
      </h1>
      <p className="m-0 mt-2 max-w-[460px] text-center text-xs leading-relaxed text-muted-foreground">
        打开已有项目目录，或新建一个最小 pytest 测试项目。宿主会通过 .git、清单、
        构建配置和测试框架配置识别组件、测试项目、业务代码、前端/后端属性以及测试作用域。
      </p>
      <ul className="m-0 mt-4 flex max-w-[460px] flex-col gap-1.5 p-0 text-[11.5px] leading-relaxed text-muted-foreground">
        <li className="flex items-start gap-1.5">
          <CheckCircle2Icon className="mt-0.5 size-3.5 shrink-0 text-emerald-600" />
          扫描只读，不运行项目代码、不安装依赖、不自动执行测试
        </li>
        <li className="flex items-start gap-1.5">
          <CheckCircle2Icon className="mt-0.5 size-3.5 shrink-0 text-emerald-600" />
          不读取旧的项目描述文件、引擎清单、注册表或信任记录
        </li>
        <li className="flex items-start gap-1.5">
          <CheckCircle2Icon className="mt-0.5 size-3.5 shrink-0 text-emerald-600" />
          自动判定是派生结果，可通过工作区根目录的可选 autotest.toml 纠正
        </li>
      </ul>
      <div className="mt-5 flex items-center gap-2">
        <Button variant="outline" onClick={onCreate} disabled={busy}>
          <FolderPlusIcon />
          新建测试项目
        </Button>
        <Button onClick={onAdd} disabled={busy}>
          <PlusIcon />
          添加工作区
        </Button>
      </div>
    </div>
  )
}

export function StructurePage({
  active = true,
  onCountChange,
}: StructurePageProps) {
  const [list, setList] = React.useState<WorkspaceList>(EMPTY_LIST)
  const [workspace, setWorkspace] = React.useState<Workspace | null>(null)
  const [selectedId, setSelectedId] = React.useState<string | null>(null)
  const [loading, setLoading] = React.useState(true)
  const [busy, setBusy] = React.useState<string | null>(null)
  const [scanJob, setScanJob] = React.useState<ScanJob | null>(null)
  const [scanCancelRequested, setScanCancelRequested] = React.useState(false)
  const [error, setError] = React.useState<string | null>(null)
  const [addOpen, setAddOpen] = React.useState(false)
  const [addMode, setAddMode] = React.useState<AddWorkspaceMode>("open")
  const loadedOnce = React.useRef(false)
  const terminalScanRef = React.useRef<string | null>(null)

  const supported = hasStructureChannel()
  const scanning = scanJobActive(scanJob)
  const scanJobId = scanJob?.id ?? null

  React.useEffect(() => {
    onCountChange?.(workspace ? workspace.components.length : 0)
  }, [onCountChange, workspace])

  const adoptWorkspace = React.useCallback(
    (next: Workspace, preferredPath?: string | null) => {
      setWorkspace(next)
      setSelectedId((current) => {
        if (
          current &&
          next.components.some((component) => component.id === current)
        ) {
          return current
        }
        if (preferredPath) {
          return nearestComponentForPath(next, preferredPath)?.id ?? null
        }
        return sortComponents(next.components)[0]?.id ?? null
      })
    },
    []
  )

  const reload = React.useCallback(async (preferredId?: string | null) => {
    if (!hasStructureChannel()) {
      setLoading(false)
      return
    }
    setLoading(true)
    setError(null)
    try {
      const nextList = await listWorkspaces()
      setList(nextList)
      const id = preferredId ?? nextList.current
      if (id) {
        const next = await getWorkspace(id)
        if (next) {
          adoptWorkspace(next)
        } else {
          setWorkspace(null)
          setSelectedId(null)
        }
      } else {
        setWorkspace(null)
        setSelectedId(null)
      }
    } catch (reason) {
      setError(failureMessage(reason))
    } finally {
      setLoading(false)
    }
  }, [adoptWorkspace])

  React.useEffect(() => {
    if (!active && loadedOnce.current) return
    loadedOnce.current = true
    void reload()
  }, [active, reload])

  const selectWorkspace = React.useCallback(
    async (id: string) => {
      if (busy || scanning) return
      setBusy(`select:${id}`)
      setError(null)
      try {
        const nextList = await selectWorkspaceRequest(id)
        setList(nextList)
        const next = await getWorkspace(id)
        if (next) adoptWorkspace(next)
      } catch (reason) {
        setError(failureMessage(reason))
      } finally {
        setBusy(null)
      }
    },
    [adoptWorkspace, busy, scanning]
  )

  const refresh = React.useCallback(async () => {
    if (!workspace || busy || scanning) return
    setError(null)
    try {
      const job = await startRescanWorkspaceJob(workspace.id)
      setScanJob(job)
      setScanCancelRequested(false)
      toast.info("已开始重新扫描工作区")
    } catch (reason) {
      setError(failureMessage(reason))
    }
  }, [busy, scanning, workspace])

  const openAddDialog = React.useCallback((mode: AddWorkspaceMode) => {
    setAddMode(mode)
    setAddOpen(true)
  }, [])

  const add = React.useCallback(
    async (path: string) => {
      setError(null)
      try {
        const job = await startAddWorkspaceJob(path)
        setScanJob(job)
        setScanCancelRequested(false)
        toast.info("已开始扫描工作区")
      } catch (reason) {
        const message = failureMessage(reason)
        setError(message)
        throw reason
      }
    },
    []
  )

  const create = React.useCallback(async (request: ProjectInitRequest) => {
    setError(null)
    try {
      const job = await startProjectInitJob(request)
      setScanJob(job)
      setScanCancelRequested(false)
      toast.info("已开始创建并扫描测试项目")
    } catch (reason) {
      const message = failureMessage(reason)
      setError(message)
      throw reason
    }
  }, [])

  const cancelScan = React.useCallback(async () => {
    if (!scanJob || !scanJobActive(scanJob) || scanCancelRequested) return
    setScanCancelRequested(true)
    try {
      const accepted = await cancelScanJob(scanJob.id)
      if (!accepted) {
        setScanCancelRequested(false)
        setError("扫描已结束或无法取消。")
      }
    } catch (reason) {
      setScanCancelRequested(false)
      setError(failureMessage(reason))
    }
  }, [scanCancelRequested, scanJob])

  const handleScanUpdate = React.useCallback(
    (next: ScanJob) => {
      setScanJob(next)
      if (scanJobActive(next)) return
      const key = `${next.id}:${next.state}`
      if (terminalScanRef.current === key) return
      terminalScanRef.current = key
      setScanCancelRequested(false)
      if (next.state === "done") {
        toast.success(next.message || "扫描完成")
        void reload(next.workspaceId ?? null)
      } else if (next.state === "failed" || next.state === "timed-out") {
        const message = next.error?.message ?? next.message ?? "扫描失败"
        setError(message)
        toast.error(message)
      } else if (next.state === "canceled") {
        toast.info("扫描已取消")
      }
    },
    [reload]
  )

  React.useEffect(() => {
    if (!scanJobId || !scanning) return
    const jobId = scanJobId
    let disposed = false
    const unlisteners: Array<() => void> = []
    const handle = (next: ScanJob) => {
      if (disposed || next.id !== jobId) return
      handleScanUpdate(next)
    }
    void Promise.all([
      onScanJobEvent("workspace.scan.progress", handle),
      onScanJobEvent("workspace.scan.done", handle),
    ]).then((listeners) => {
      if (disposed) {
        for (const unlisten of listeners) unlisten()
      } else {
        unlisteners.push(...listeners)
      }
    })
    void getScanJob(jobId)
      .then((next) => {
        if (!disposed && next && next.id === jobId) handleScanUpdate(next)
      })
      .catch(() => {})
    return () => {
      disposed = true
      for (const unlisten of unlisteners) unlisten()
    }
  }, [handleScanUpdate, scanJobId, scanning])

  const remove = React.useCallback(async () => {
    if (!workspace || busy || scanning) return
    const confirmed = window.confirm(
      `移除工作区「${workspace.name}」？\n\n只会删除应用内的工作区记录、历史、快照和缓存，不会修改或删除项目目录中的任何文件。`
    )
    if (!confirmed) return
    setBusy("remove")
    setError(null)
    try {
      await removeWorkspace(workspace.id)
      setWorkspace(null)
      setSelectedId(null)
      await reload()
      toast.success("工作区已移除")
    } catch (reason) {
      const message = failureMessage(reason)
      setError(message)
      toast.error(message)
    } finally {
      setBusy(null)
    }
  }, [busy, reload, scanning, workspace])

  const relocate = React.useCallback(async () => {
    if (!workspace || busy || scanning) return
    const selected = await pickDirectory({
      title: "选择工作区的新目录",
      defaultPath: workspace.root,
    })
    if (!selected) return
    setBusy("relocate")
    setError(null)
    try {
      const outcome = await relocateWorkspace(workspace.id, selected)
      adoptWorkspace(outcome.workspace)
      const nextList = await listWorkspaces()
      setList(nextList)
      toast.success("已重新定位工作区；组件 ID 与历史保留")
    } catch (reason) {
      const message = failureMessage(reason)
      setError(message)
      toast.error(message)
    } finally {
      setBusy(null)
    }
  }, [adoptWorkspace, busy, scanning, workspace])

  const ordered = React.useMemo(
    () => sortComponents(workspace?.components ?? []),
    [workspace]
  )
  const selected =
    ordered.find((component) => component.id === selectedId) ??
    ordered[0] ??
    null
  const counts = workspace ? workspaceCounts(workspace) : null

  if (!supported) {
    return (
      <div className="flex min-h-0 flex-1 flex-col items-center justify-center gap-3 px-6 text-center">
        <FolderTreeIcon className="size-10 text-muted-foreground" />
        <h1 className="m-0 text-base font-semibold">工作区页面需要桌面宿主</h1>
        <p className="m-0 max-w-[440px] text-xs leading-relaxed text-muted-foreground">
          当前是浏览器预览，没有 Tauri 通道。请在 AutoTest 桌面窗口中打开此页面。
        </p>
      </div>
    )
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col bg-background">
      <header className="flex flex-none flex-wrap items-center gap-3 border-b border-border/80 px-5 py-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <FolderTreeIcon className="size-4 text-muted-foreground" />
            <h1 className="m-0 text-[15px] font-semibold tracking-tight">工作区</h1>
            {workspace ? (
              <Badge
                variant="outline"
                className="h-[22px] px-2 text-[11px] text-muted-foreground"
              >
                {workspace.status === "missing" ? "目录缺失" : "已扫描"}
              </Badge>
            ) : null}
          </div>
          <p className="m-0 mt-0.5 truncate text-[11px] text-muted-foreground">
            {workspace
              ? `${workspace.root} · ${formatScannedAt(workspace.scannedAt)}`
              : "目录 → 组件 → 测试作用域"}
          </p>
        </div>
        <div className="flex items-center gap-1.5">
          {workspace ? (
            <>
              <Button
                variant="outline"
                size="sm"
                onClick={() => void refresh()}
                disabled={busy !== null || loading || scanning}
                title="只读重新扫描当前工作区"
              >
                <RefreshCwIcon
                  className={scanning ? "animate-spin" : undefined}
                />
                重新扫描
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() => void relocate()}
                disabled={busy !== null || scanning}
                title="把工作区指向新目录，保留稳定 ID 与历史"
              >
                <FolderOpenIcon />
                重新定位
              </Button>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => void remove()}
                disabled={busy !== null || scanning}
                title="只移除应用内工作区状态，不删除项目目录"
                className="text-muted-foreground hover:text-destructive"
              >
                <Trash2Icon />
                移除
              </Button>
            </>
          ) : null}
          <Button
            size="sm"
            onClick={() => openAddDialog("open")}
            disabled={scanning}
          >
            <PlusIcon />
            添加工作区
          </Button>
        </div>
      </header>

      {error ? (
        <div className="flex flex-none items-start gap-2 border-b border-destructive/20 bg-destructive/5 px-5 py-2 text-xs text-destructive">
          <TriangleAlertIcon className="mt-0.5 size-4 shrink-0" />
          <span className="min-w-0 flex-1 break-words">{error}</span>
          <button
            type="button"
            className="text-[11px] underline-offset-2 hover:underline"
            onClick={() => setError(null)}
          >
            关闭
          </button>
        </div>
      ) : null}

      {scanning && scanJob ? (
        <div className="flex flex-none flex-wrap items-center gap-2 border-b border-border/80 bg-muted/30 px-5 py-2.5">
          <LoaderCircleIcon className="size-4 shrink-0 animate-spin text-muted-foreground" />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="font-medium text-foreground">
                {scanJobKindLabel(scanJob.kind)}
              </span>
              <span className="truncate text-muted-foreground">
                {scanJob.message}
              </span>
              {scanJob.percent !== undefined &&
              scanJob.percent !== null ? (
                <span className="text-[10.5px] tabular-nums text-muted-foreground">
                  {scanJob.percent}%
                </span>
              ) : null}
            </div>
            <div className="mt-1 h-1 overflow-hidden rounded-full bg-border">
              <div
                className="h-full rounded-full bg-foreground transition-all"
                style={{ width: `${scanJob.percent ?? 8}%` }}
              />
            </div>
            <div className="mt-1 truncate font-mono text-[10px] text-muted-foreground">
              {scanJob.phase} · {scanJob.path}
            </div>
          </div>
          <Button
            size="xs"
            variant="outline"
            onClick={() => void cancelScan()}
            disabled={scanCancelRequested}
          >
            {scanCancelRequested ? (
              <LoaderCircleIcon className="animate-spin" />
            ) : null}
            {scanCancelRequested ? "取消中…" : "取消扫描"}
          </Button>
        </div>
      ) : null}

      {loading && !workspace ? (
        <div className="flex min-h-0 flex-1 items-center justify-center gap-2 text-xs text-muted-foreground">
          <LoaderCircleIcon className="size-4 animate-spin" />
          正在读取工作区…
        </div>
      ) : !workspace && list.workspaces.length === 0 ? (
        <EmptyState
          onAdd={() => openAddDialog("open")}
          onCreate={() => openAddDialog("create")}
          busy={scanning}
        />
      ) : (
        <div className="flex min-h-0 flex-1">
          <aside className="flex w-[330px] flex-none flex-col border-r border-border/80 bg-muted/20">
            <div className="flex max-h-[42%] flex-none flex-col gap-1 overflow-y-auto border-b border-border/70 p-2.5">
              <div className="flex items-center justify-between px-1.5 pb-1 pt-1">
                <span className="text-[11px] font-semibold tracking-wide text-muted-foreground">
                  工作区
                </span>
                <span className="text-[10.5px] tabular-nums text-muted-foreground">
                  {list.workspaces.length}
                </span>
              </div>
              {list.workspaces.map((entry) => {
                const active = entry.id === workspace?.id
                return (
                  <button
                    key={entry.id}
                    type="button"
                    onClick={() => void selectWorkspace(entry.id)}
                    disabled={busy !== null || scanning}
                    className={cn(
                      "flex w-full items-start gap-2 rounded-lg border px-2 py-2 text-left transition-colors",
                      active
                        ? "border-border bg-background shadow-sm"
                        : "border-transparent hover:border-border/70 hover:bg-background/70"
                    )}
                  >
                    <span
                      className={cn(
                        "mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-lg",
                        active
                          ? "bg-foreground text-background"
                          : "bg-muted text-muted-foreground"
                      )}
                    >
                      <FolderGit2Icon className="size-3.5" />
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="flex items-center gap-1.5">
                        <b className="truncate text-xs font-medium text-foreground">
                          {entry.name}
                        </b>
                        {entry.status === "missing" ? (
                          <span className="size-1.5 shrink-0 rounded-full bg-destructive" />
                        ) : null}
                      </span>
                      <span className="mt-0.5 block truncate font-mono text-[10px] text-muted-foreground">
                        {entry.root}
                      </span>
                      <span className="mt-1 flex gap-2 text-[10.5px] tabular-nums text-muted-foreground">
                        <span>{entry.componentCount} 组件</span>
                        <span>{entry.testScopeCount} 作用域</span>
                      </span>
                    </span>
                  </button>
                )
              })}
            </div>

            {workspace ? (
              <>
                <div className="flex flex-none flex-wrap items-center gap-2 border-b border-border/70 px-3.5 py-2.5">
                  <span className="inline-flex items-center gap-1 text-[11px] text-muted-foreground">
                    <LayersIcon className="size-3.5" />
                    {counts?.components ?? 0} 组件
                  </span>
                  <span className="inline-flex items-center gap-1 text-[11px] text-muted-foreground">
                    <FileTextIcon className="size-3.5" />
                    {counts?.scopes ?? 0} 作用域
                  </span>
                  {counts && counts.missing > 0 ? (
                    <span className="inline-flex items-center gap-1 text-[11px] text-destructive">
                      <TriangleAlertIcon className="size-3.5" />
                      {counts.missing} 缺失
                    </span>
                  ) : null}
                </div>
                <div className="flex items-center justify-between px-3.5 pb-1 pt-2.5">
                  <span className="text-[11px] font-semibold tracking-wide text-muted-foreground">
                    组件地图
                  </span>
                  <span className="text-[10.5px] tabular-nums text-muted-foreground">
                    {ordered.length}
                  </span>
                </div>
                <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
                  {ordered.length === 0 ? (
                    <div className="rounded-xl border border-dashed border-border p-4 text-[11px] leading-relaxed text-muted-foreground">
                      未识别到组件。请确认目录包含清单/构建配置，或测试框架配置与测试文件。
                    </div>
                  ) : (
                    ordered.map((component) => {
                      const depth = componentDepth(component, ordered)
                      const active = component.id === selected?.id
                      return (
                        <button
                          key={component.id}
                          type="button"
                          onClick={() => setSelectedId(component.id)}
                          className={cn(
                            "mb-0.5 flex w-full items-start gap-2 rounded-lg px-2 py-1.5 text-left transition-colors",
                            active
                              ? "bg-foreground text-background"
                              : "hover:bg-muted"
                          )}
                          style={{ paddingLeft: 8 + depth * 14 }}
                        >
                          <span
                            className={cn(
                              "mt-0.5 size-1.5 shrink-0 rounded-full",
                              component.status === "missing"
                                ? "bg-destructive"
                                : active
                                  ? "bg-background"
                                  : "bg-muted-foreground/40"
                            )}
                          />
                          <span className="min-w-0 flex-1">
                            <span
                              className={cn(
                                "block truncate text-[12px] font-medium",
                                active ? "text-background" : "text-foreground"
                              )}
                            >
                              {component.name}
                            </span>
                            <span
                              className={cn(
                                "mt-0.5 block truncate font-mono text-[10px]",
                                active
                                  ? "text-background/70"
                                  : "text-muted-foreground"
                              )}
                            >
                              {componentPathLabel(component.path)}
                            </span>
                            <span className="mt-1 flex flex-wrap items-center gap-1">
                              <span
                                className={cn(
                                  "rounded-md px-1.5 py-0.5 text-[10px]",
                                  active
                                    ? "bg-background/15 text-background"
                                    : ROLE_TONES[component.role]
                                )}
                              >
                                {roleLabel(component.role)}
                              </span>
                              {component.testScopes.length > 0 ? (
                                <span
                                  className={cn(
                                    "text-[10px]",
                                    active
                                      ? "text-background/70"
                                      : "text-muted-foreground"
                                  )}
                                >
                                  {component.testScopes.length} 作用域
                                </span>
                              ) : null}
                            </span>
                          </span>
                        </button>
                      )
                    })
                  )}
                </div>
              </>
            ) : (
              <div className="flex min-h-0 flex-1 items-center justify-center p-4 text-xs text-muted-foreground">
                请选择一个工作区
              </div>
            )}
          </aside>

          <main className="min-w-0 flex-1 overflow-y-auto bg-muted/10 p-4">
            {workspace ? (
              <>
                <div className="mb-3 flex flex-wrap items-center gap-2 rounded-xl border border-border/70 bg-background px-3 py-2">
                  <span className="inline-flex items-center gap-1.5 text-[11px] text-muted-foreground">
                    <GitBranchIcon className="size-3.5" />
                    {workspace.gitRoot
                      ? `Git 根：${workspace.gitRoot}`
                      : "未发现 Git 仓库"}
                  </span>
                  <span className="text-[10.5px] text-muted-foreground/60">|</span>
                  <span className="text-[11px] text-muted-foreground">
                    扫描范围：{workspace.scanRoot}
                  </span>
                  <span className="text-[10.5px] text-muted-foreground/60">|</span>
                  <span className="text-[11px] text-muted-foreground">
                    {workspace.stats.files} 文件 / {workspace.stats.dirs} 目录 /{" "}
                    {workspace.stats.scanDurationMs}ms
                  </span>
                  {workspace.stats.truncated ? (
                    <>
                      <span className="text-[10.5px] text-muted-foreground/60">|</span>
                      <span className="inline-flex items-center gap-1 text-[11px] text-amber-700 dark:text-amber-300">
                        <TriangleAlertIcon className="size-3.5" />
                        结果已截断
                      </span>
                    </>
                  ) : null}
                </div>
                {ordered.length === 0 ? (
                  <div className="rounded-2xl border border-dashed border-border bg-background p-6">
                    <h2 className="m-0 text-sm font-semibold">未识别到组件</h2>
                    <p className="m-0 mt-2 text-xs leading-relaxed text-muted-foreground">
                      宿主只根据清单、构建边界、测试框架配置和测试文件建立组件地图。
                      如果目录确实包含项目，请检查是否有被忽略的目录/文件，或稍后重新扫描。
                    </p>
                  </div>
                ) : selected ? (
                  <ComponentDetail
                    workspace={workspace}
                    component={selected}
                    onWorkspaceChange={adoptWorkspace}
                  />
                ) : null}
              </>
            ) : (
              <div className="flex h-full items-center justify-center text-xs text-muted-foreground">
                选择左侧工作区以查看组件地图
              </div>
            )}
          </main>
        </div>
      )}

      <AddWorkspaceDialog
        key={addOpen ? `open:${addMode}` : "closed"}
        open={addOpen}
        initialMode={addMode}
        onOpenChange={setAddOpen}
        onAdd={add}
        onCreate={create}
      />
    </div>
  )
}
