/**
 * 项目配置：根 + 本机解释器，保存后重新生成 `.autotest/autotest.project.yaml`。
 *
 * 这是页面上唯一会写磁盘的动作。两点必须一直说清楚：
 *
 * 1. **根是用户填的**，不会按 `tests/`、`test_data/` 这类引擎约定目录去猜；
 * 2. **yaml 是生成物**，保存即覆盖，手工改它没有意义。
 *
 * 引擎不可选：pytest 项目由宿主自动绑定内置引擎，非 pytest 目录按只读打开。
 *
 * 校验规则与 sidecar 的 `normalize_roots` 一致（id 正则、kind 枚举、项目相对
 * POSIX 路径、无 `..`），所以在这里能保存的配置，一定能生成出可读的项目文件。
 */

import * as React from "react"

import { FileCode2Icon, PlusIcon, RotateCwIcon, SaveIcon, Trash2Icon, Wand2Icon } from "lucide-react"

import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"

import {
  detectProjectPythons,
  type ProjectConfig,
  type ProjectConfigRoot,
  type ProjectPythonCandidate,
} from "@/features/workspace/client"

import {
  ROOT_KIND_OPTIONS,
  configRootDrafts,
  draftErrorsByKey,
  draftRoots,
  draftsDirty,
  formatOpenedAt,
  newRootDraft,
  normalizeDraftPath,
  validateRootDrafts,
  type ConfigRootDraft,
  type DraftField,
} from "../lib/project-view"
import { Callout } from "./callout"
import { SectionCard } from "./section-card"

export type ConfigSaveResult = {
  tone: "ok" | "error"
  text: string
  detail?: string | null
}

export type ProjectConfigCardProps = {
  config: ProjectConfig | null
  busy: boolean
  result: ConfigSaveResult | null
  onSave: (options: {
    roots: ProjectConfigRoot[]
    python: string | null
  }) => void
  onReopen: () => void
}

function FieldError({ message }: { message?: string }) {
  if (!message) return null
  return <p className="m-0 mt-0.5 text-[10.5px] text-destructive">{message}</p>
}

export function ProjectConfigCard({
  config,
  busy,
  result,
  onSave,
  onReopen,
}: ProjectConfigCardProps) {
  const [drafts, setDrafts] = React.useState<ConfigRootDraft[]>(() => configRootDrafts(config))
  const [python, setPython] = React.useState(config?.python ?? "")
  const [candidates, setCandidates] = React.useState<ProjectPythonCandidate[] | null>(null)
  const [detecting, setDetecting] = React.useState(false)
  const [pythonError, setPythonError] = React.useState<string | null>(null)

  const errors = validateRootDrafts(drafts)
  const errorMap = draftErrorsByKey(errors)
  const pythonDirty = python.trim() !== (config?.python ?? "").trim()
  const dirty = draftsDirty(drafts, config) || pythonDirty

  const patchDraft = (key: string, patch: Partial<ConfigRootDraft>) => {
    setDrafts((current) =>
      current.map((draft) => (draft.key === key ? { ...draft, ...patch } : draft))
    )
  }

  const addRoot = () => {
    setDrafts((current) => [...current, newRootDraft(current)])
  }

  const removeRoot = (key: string) => {
    setDrafts((current) => current.filter((draft) => draft.key !== key))
  }

  const detectPython = async () => {
    if (detecting) return
    setDetecting(true)
    setPythonError(null)
    try {
      const result = await detectProjectPythons(config?.root ?? null)
      setCandidates(result.candidates)
      if (result.candidates.length === 0) {
        setPythonError("没有找到可用的 Python 解释器")
      }
    } catch (reason) {
      setCandidates(null)
      setPythonError(reason instanceof Error ? reason.message : "探测解释器失败")
    } finally {
      setDetecting(false)
    }
  }

  const submit = () => {
    if (errors.length > 0 || !dirty || busy) return
    onSave({
      roots: draftRoots(drafts),
      python: python.trim() || null,
    })
  }

  const showError = (key: string, field: DraftField): string | undefined =>
    errorMap[key]?.[field]

  const fileExists = config?.file.exists ?? false

  return (
    <SectionCard
      title="项目配置"
      description="根与本机解释器都在这里维护。保存后自动生成 .autotest/autotest.project.yaml（生成物，勿手改）。"
      actions={
        <Button
          type="button"
          size="xs"
          variant="ghost"
          disabled={busy}
          onClick={addRoot}
          title="添加一条根"
        >
          <PlusIcon className="size-3" aria-hidden="true" />
          添加根
        </Button>
      }
    >
      <div className="space-y-3">
        {config?.legacyFile.exists ? (
          <Callout tone="warn" title="根目录还有旧的 autotest.project.yaml">
            它已不再被读取（包括体检和打开项目）。确认不再需要后可以删除。
          </Callout>
        ) : null}

        <div className="space-y-1">
          <label
            htmlFor="project-python"
            className="text-[11px] font-medium text-foreground/80"
          >
            Python 解释器
          </label>
          <div className="flex items-center gap-1.5">
            <Input
              id="project-python"
              aria-label="Python 解释器"
              placeholder="留空自动选择（项目 .venv → 当前解释器 → PATH）"
              value={python}
              onChange={(event) => {
                setPython(event.target.value)
                setPythonError(null)
              }}
              className="h-8 min-w-0 flex-1 font-mono text-xs"
              spellCheck={false}
              autoComplete="off"
            />
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={busy || detecting}
              onClick={() => void detectPython()}
              title="探测候选解释器（会启动短进程检查版本与 pytest）"
            >
              <Wand2Icon
                className={detecting ? "size-3.5 animate-pulse" : "size-3.5"}
                aria-hidden="true"
              />
              {detecting ? "探测中…" : "探测"}
            </Button>
          </div>
          {candidates && candidates.length > 0 ? (
            <select
              aria-label="探测到的解释器"
              value=""
              onChange={(event) => {
                const value = event.target.value
                if (!value) return
                setPython(value)
                setPythonError(null)
              }}
              className="h-8 w-full rounded-lg border border-input bg-transparent px-2 text-xs outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 dark:bg-input/30"
            >
              <option value="">选择探测到的解释器…</option>
              {candidates.map((item) => (
                <option key={item.path} value={item.path}>
                  {item.ok ? "✓" : "✗"} {item.path} · {item.version ?? "版本未知"} ·
                  pytest {item.pytest ?? "未安装"}（{item.source}）
                </option>
              ))}
            </select>
          ) : null}
          {pythonError ? <FieldError message={pythonError} /> : null}
          <p className="m-0 text-[10.5px] leading-relaxed text-muted-foreground/70">
            运行、用例分析与体检共用这个解释器。留空按「项目 .venv → 当前解释器 →
            PATH」自动选择；填写的是本机绝对路径，不会写进项目文件。
          </p>
        </div>

        <div className="space-y-1.5">
          <p className="m-0 text-[11px] font-medium text-foreground/80">
            根（读写边界）
          </p>

          {drafts.length === 0 ? (
            <Callout tone="info">
              还没有根。至少添加一条用例根，用例页与运行中心才会有内容；根是项目相对路径，
              与引擎自己的目录结构无关。
            </Callout>
          ) : (
            <ul className="m-0 space-y-1.5 p-0">
              {drafts.map((draft, index) => (
                <li
                  key={draft.key}
                  className="rounded-lg border border-border/70 bg-muted/20 px-2 py-1.5"
                >
                  <div className="flex flex-wrap items-start gap-1.5">
                    <select
                      aria-label={`第 ${index + 1} 条根的用途`}
                      value={draft.kind}
                      onChange={(event) => patchDraft(draft.key, { kind: event.target.value })}
                      className="h-8 shrink-0 rounded-lg border border-input bg-transparent px-1.5 text-xs outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 dark:bg-input/30"
                    >
                      {ROOT_KIND_OPTIONS.map((option) => (
                        <option key={option.value} value={option.value}>
                          {option.label}
                        </option>
                      ))}
                    </select>
                    <div className="w-[132px] shrink-0">
                      <Input
                        aria-label={`第 ${index + 1} 条根的 id`}
                        placeholder="cases"
                        value={draft.id}
                        onChange={(event) => patchDraft(draft.key, { id: event.target.value })}
                        className="h-8 font-mono text-xs"
                        spellCheck={false}
                        aria-invalid={Boolean(showError(draft.key, "id"))}
                      />
                      <FieldError message={showError(draft.key, "id")} />
                    </div>
                    <div className="min-w-[160px] flex-1">
                      <Input
                        aria-label={`第 ${index + 1} 条根的路径`}
                        placeholder="qa/tests"
                        value={draft.path}
                        onChange={(event) => patchDraft(draft.key, { path: event.target.value })}
                        onBlur={(event) =>
                          patchDraft(draft.key, {
                            path: normalizeDraftPath(event.target.value),
                          })
                        }
                        className="h-8 font-mono text-xs"
                        spellCheck={false}
                        aria-invalid={Boolean(showError(draft.key, "path"))}
                      />
                      <FieldError message={showError(draft.key, "path")} />
                    </div>
                    <Button
                      type="button"
                      size="icon-sm"
                      variant="ghost"
                      aria-label={`删除第 ${index + 1} 条根`}
                      title="删除这条根（只删配置，不动磁盘文件）"
                      onClick={() => removeRoot(draft.key)}
                    >
                      <Trash2Icon className="size-3.5" aria-hidden="true" />
                    </Button>
                  </div>
                </li>
              ))}
            </ul>
          )}

          {errors.length > 0 ? (
            <Callout tone="error" title={`${errors.length} 个字段需要修正`}>
              修正后才能保存；路径是项目相对路径（例如 qa/tests），不能以 / 或盘符开头。
            </Callout>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <Button
            type="button"
            size="sm"
            disabled={busy || !dirty || errors.length > 0}
            onClick={submit}
            title={
              errors.length > 0
                ? "先修正字段错误"
                : dirty
                  ? "保存配置并重新生成项目文件"
                  : "没有改动"
            }
          >
            <SaveIcon className="size-3.5" aria-hidden="true" />
            {busy ? "保存中…" : "保存配置"}
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={onReopen}
            title="重新读取配置并重新生成项目文件"
          >
            <RotateCwIcon className="size-3.5" aria-hidden="true" />
            重新打开
          </Button>
          {dirty && errors.length === 0 ? (
            <span className="text-[10.5px] text-warning">有未保存的改动</span>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 border-t border-border/60 pt-2 font-mono text-[10.5px] text-muted-foreground/70">
          <FileCode2Icon className="size-3 shrink-0" aria-hidden="true" />
          <span title={config?.file.path ?? ""}>{config?.file.relative ?? ".autotest/autotest.project.yaml"}</span>
          <span className={fileExists ? "text-success" : "text-warning"}>
            {fileExists ? "已生成" : "尚未生成"}
          </span>
          {config?.updatedAt ? (
            <span>· 配置更新于 {formatOpenedAt(config.updatedAt)}</span>
          ) : null}
        </div>

        {result ? (
          <Callout tone={result.tone} title={result.text}>
            {result.detail}
          </Callout>
        ) : null}
      </div>
    </SectionCard>
  )
}
