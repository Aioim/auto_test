/**
 * Scope-local semantic index (cases/data) for V5.
 *
 * The summary is cached state; building or refreshing it executes pytest
 * collection (and therefore conftest/test module imports), so it only starts
 * after an explicit user action. Tests are never executed here.
 */

import * as React from "react"
import {
  DatabaseIcon,
  FileTextIcon,
  ListTreeIcon,
  LoaderCircleIcon,
  RefreshCwIcon,
  TriangleAlertIcon,
} from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { cn } from "cn"

import {
  analyzeScopeSemantic,
  getScopeAnalysis,
  getScopeSemantic,
  type SemanticAnalysis,
  type SemanticSummary,
  type TestScope,
} from "../client"
import { formatDuration, formatScannedAt } from "../lib/view"

export type SemanticPanelProps = {
  workspaceId: string
  scope: TestScope
}

function failureMessage(reason: unknown): string {
  if (reason instanceof Error) return reason.message
  if (typeof reason === "string") return reason
  return "语义分析失败"
}

function textField(value: unknown): string {
  return typeof value === "string" ? value : ""
}

function caseTags(item: Record<string, unknown>): string[] {
  const traits = item.traits
  if (!traits || typeof traits !== "object") return []
  const tags = (traits as { tags?: unknown }).tags
  return Array.isArray(tags)
    ? tags.filter((tag): tag is string => typeof tag === "string").slice(0, 6)
    : []
}

export function SemanticPanel({ workspaceId, scope }: SemanticPanelProps) {
  const [summary, setSummary] = React.useState<SemanticSummary | null>(null)
  const [analysis, setAnalysis] = React.useState<SemanticAnalysis | null>(null)
  const [loading, setLoading] = React.useState(scope.supported)
  const [busy, setBusy] = React.useState(false)
  const [error, setError] = React.useState<string | null>(null)
  const [showIndex, setShowIndex] = React.useState(false)

  React.useEffect(() => {
    if (!scope.supported) {
      setLoading(false)
      return
    }
    let alive = true
    void getScopeSemantic(workspaceId, scope.id)
      .then((next) => {
        if (alive) setSummary(next)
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

  const analyze = React.useCallback(async () => {
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      const next = await analyzeScopeSemantic(workspaceId, scope.id)
      setSummary(next)
      if (showIndex) {
        setAnalysis(await getScopeAnalysis(workspaceId, scope.id))
      }
    } catch (reason) {
      setError(failureMessage(reason))
    } finally {
      setBusy(false)
    }
  }, [busy, scope.id, showIndex, workspaceId])

  const toggleIndex = React.useCallback(async () => {
    if (showIndex) {
      setShowIndex(false)
      return
    }
    setShowIndex(true)
    if (!analysis) {
      try {
        setAnalysis(await getScopeAnalysis(workspaceId, scope.id))
      } catch (reason) {
        setError(failureMessage(reason))
      }
    }
  }, [analysis, scope.id, showIndex, workspaceId])

  if (!scope.supported) return null

  const errors = summary?.diagnostics.filter((item) => item.severity === "error").length ?? 0
  const warnings = (summary?.diagnostics.length ?? 0) - errors

  return (
    <section className="rounded-2xl border border-border/80 bg-background p-4">
      <div className="flex flex-wrap items-center gap-2">
        <ListTreeIcon className="size-4 text-muted-foreground" />
        <h3 className="m-0 text-[13px] font-semibold">用例与数据索引</h3>
        {summary ? (
          <span className="flex flex-wrap items-center gap-1.5">
            <Badge
              variant="outline"
              className={cn(
                "h-[20px] px-1.5 text-[10px]",
                summary.stale
                  ? "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300"
                  : "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
              )}
            >
              {summary.stale ? "已过期" : "已分析"}
            </Badge>
            {errors > 0 ? (
              <Badge
                variant="outline"
                className="h-[20px] border-red-500/30 bg-red-500/10 px-1.5 text-[10px] text-red-700 dark:text-red-300"
              >
                {errors} 错误
              </Badge>
            ) : null}
            {warnings > 0 ? (
              <Badge
                variant="outline"
                className="h-[20px] border-amber-500/30 bg-amber-500/10 px-1.5 text-[10px] text-amber-700 dark:text-amber-300"
              >
                {warnings} 提示
              </Badge>
            ) : null}
          </span>
        ) : null}
        {loading ? (
          <LoaderCircleIcon className="size-3.5 animate-spin text-muted-foreground" />
        ) : null}
        <div className="ml-auto flex flex-wrap items-center gap-1.5">
          <Button
            size="xs"
            variant="outline"
            onClick={() => void analyze()}
            disabled={busy || loading}
            title="运行 pytest 收集以刷新用例/数据索引；会加载 conftest/测试模块，但不会运行测试"
          >
            {busy ? (
              <LoaderCircleIcon className="animate-spin" />
            ) : (
              <RefreshCwIcon />
            )}
            {busy ? "分析中…" : summary ? "重新分析" : "分析用例与数据"}
          </Button>
          {summary ? (
            <Button
              size="xs"
              variant="ghost"
              onClick={() => void toggleIndex()}
              disabled={busy}
              title="查看已缓存的用例/数据索引预览"
            >
              <FileTextIcon />
              {showIndex ? "收起索引" : "查看索引"}
            </Button>
          ) : null}
        </div>
      </div>
      <p className="m-0 mt-1 text-[11px] leading-relaxed text-muted-foreground">
        分析会用该作用域的项目运行时执行 pytest 收集（可能加载 conftest 和测试模块），
        不会收集执行测试。索引缓存位于应用状态目录，失败不会阻止运行测试代码。
      </p>
      {error ? (
        <p className="m-0 mt-2 rounded-md border border-destructive/30 bg-destructive/10 px-2.5 py-2 text-[11px] text-destructive">
          {error}
        </p>
      ) : null}
      {summary?.stale && summary.staleReason ? (
        <p className="m-0 mt-2 rounded-md border border-amber-500/30 bg-amber-500/10 px-2.5 py-2 text-[11px] text-amber-800 dark:text-amber-200">
          {summary.staleReason}
        </p>
      ) : null}
      {summary ? (
        <div className="mt-2 grid gap-1.5 rounded-lg bg-muted/30 px-2.5 py-2 text-[11px] sm:grid-cols-2">
          <div>
            <span className="text-muted-foreground">用例：</span>
            <b>{summary.caseCount}</b>
            <span className="text-muted-foreground"> / {summary.caseFileCount} 个文件</span>
          </div>
          <div>
            <span className="text-muted-foreground">数据：</span>
            <b>{summary.dataGroupCount}</b>
            <span className="text-muted-foreground"> 组 / {summary.dataRowCount} 行</span>
          </div>
          <div className="min-w-0 break-all sm:col-span-2">
            <span className="text-muted-foreground">数据根：</span>
            {summary.dataRoot}
          </div>
          <div>
            <span className="text-muted-foreground">pytest：</span>
            {summary.pytestVersion ?? "—"}
            {summary.env ? ` · ${summary.env}` : ""}
          </div>
          <div>
            <span className="text-muted-foreground">分析：</span>
            {formatScannedAt(summary.analyzedAt)} ·{" "}
            {formatDuration(summary.durationMs)}
          </div>
        </div>
      ) : loading ? null : (
        <div className="mt-2 text-[11px] text-muted-foreground">
          尚未分析该作用域。点击上方按钮生成用例/数据索引。
        </div>
      )}
      {summary && summary.diagnostics.length > 0 ? (
        <div className="mt-2 rounded-lg border border-amber-500/30 bg-amber-500/5 px-2.5 py-2">
          <div className="flex items-center gap-1.5 text-[11px] font-medium text-amber-800 dark:text-amber-200">
            <TriangleAlertIcon className="size-3.5" />
            分析诊断
          </div>
          <div className="mt-1.5 flex max-h-40 flex-col gap-1 overflow-y-auto">
            {summary.diagnostics.slice(0, 40).map((diagnostic, index) => (
              <div
                key={`${diagnostic.code}:${diagnostic.uri}:${index}`}
                className="text-[10.5px] leading-relaxed"
              >
                <span
                  className={cn(
                    "font-medium",
                    diagnostic.severity === "error"
                      ? "text-destructive"
                      : "text-amber-800 dark:text-amber-200"
                  )}
                >
                  {diagnostic.code}
                </span>
                <span className="text-muted-foreground">
                  {" "}
                  {diagnostic.message}
                  {diagnostic.uri ? `（${diagnostic.uri}）` : ""}
                </span>
              </div>
            ))}
            {summary.diagnostics.length > 40 ? (
              <div className="text-[10.5px] text-muted-foreground">
                其余 {summary.diagnostics.length - 40} 条诊断已省略
              </div>
            ) : null}
          </div>
        </div>
      ) : null}
      {showIndex && analysis ? (
        <div className="mt-3 flex flex-col gap-2 border-t border-border/60 pt-2.5">
          <div className="flex items-center gap-1.5 text-[11px] font-medium text-muted-foreground">
            <ListTreeIcon className="size-3.5" />
            用例文件（{analysis.caseFiles.length}）
          </div>
          {analysis.caseFiles.length === 0 ? (
            <div className="text-[10.5px] text-muted-foreground">
              没有收束到用例。检查诊断或测试配置。
            </div>
          ) : (
            analysis.caseFiles.map((file) => (
              <details
                key={file.uri}
                className="rounded-lg border border-border/70 bg-muted/20 px-2.5 py-2"
              >
                <summary className="cursor-pointer break-all font-mono text-[10.5px] text-muted-foreground">
                  {file.uri.replace(/^file:/, "")} · {file.cases.length} 个用例
                </summary>
                <div className="mt-1.5 flex flex-col gap-1">
                  {file.cases.slice(0, 120).map((item, index) => {
                    const key = textField(item.key)
                    const title = textField(item.title)
                    const tags = caseTags(item)
                    return (
                      <div
                        key={`${key}:${index}`}
                        className="flex min-w-0 flex-wrap items-center gap-1.5"
                      >
                        <span className="break-all font-mono text-[10.5px] text-foreground">
                          {key || title || "(unnamed)"}
                        </span>
                        {tags.map((tag) => (
                          <span
                            key={tag}
                            className="rounded bg-background px-1 py-0.5 text-[9.5px] text-muted-foreground"
                          >
                            {tag}
                          </span>
                        ))}
                      </div>
                    )
                  })}
                  {file.cases.length > 120 ? (
                    <div className="text-[10px] text-muted-foreground">
                      其余 {file.cases.length - 120} 个用例已省略
                    </div>
                  ) : null}
                </div>
              </details>
            ))
          )}
          <div className="mt-1 flex items-center gap-1.5 text-[11px] font-medium text-muted-foreground">
            <DatabaseIcon className="size-3.5" />
            数据文件（{analysis.dataFiles.length}）
          </div>
          {analysis.dataFiles.length === 0 ? (
            <div className="text-[10.5px] text-muted-foreground">
              没有发现数据组。
            </div>
          ) : (
            analysis.dataFiles.map((file) => (
              <div
                key={file.uri}
                className="rounded-lg border border-border/70 bg-muted/20 px-2.5 py-2"
              >
                <div className="break-all font-mono text-[10.5px] text-muted-foreground">
                  {file.uri.replace(/^file:/, "")}
                </div>
                <div className="mt-1 flex flex-wrap gap-1">
                  {file.groups.map((group) => (
                    <span
                      key={group.id}
                      className="rounded-md bg-background px-1.5 py-0.5 text-[10.5px] text-foreground"
                    >
                      {group.name}
                      <span className="ml-1 text-muted-foreground">
                        {group.rowCount} 行
                      </span>
                    </span>
                  ))}
                </div>
              </div>
            ))
          )}
        </div>
      ) : null}
    </section>
  )
}
