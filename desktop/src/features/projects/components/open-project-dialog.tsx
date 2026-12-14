/**
 * 「添加项目」对话框。
 *
 * 先给出**测试路径**（也就是项目根）与**代码路径**，再在测试路径下查找
 * `tests` / `page` / `test_data` 一类的目录并填进表单。真实项目的目录名
 * 可能不同，所以查找结果仍可手工增删；引擎不是用户输入：pytest 项目由
 * `project.open` 自动绑定内置引擎，非 pytest 目录按只读打开。
 *
 * 四件辅助（都由用户触发或可撤销，不会静默写进配置）：
 * 1. 「浏览…」走原生目录选择器（只有 Tauri 窗口里有，浏览器预览自动隐藏）；
 * 2. 选中/输入测试路径后扫描目录，给出带证据的建议（`project.scan`）。
 *    未被用户改过的字段会按扫描结果自动更新：测试用例、Page、测试数据、
 *    代码路径各取第一条，底部明确提示「已预填，请核对」；
 * 3. 每条路径都用 `project.paths` 当场检查是否存在，写错立刻变红；
 * 4. 项目里自带的引擎包（目录里有 `autotest.engine.yaml`）不作用例/数据候选。
 *
 * 弹窗只负责输入与校验；保存配置与打开项目由 App 统一执行。
 */

import * as React from "react"
import { FolderOpenIcon, InfoIcon, PlusIcon, Trash2Icon } from "lucide-react"

import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"

import {
  checkProjectPaths,
  scanProject,
  type ProjectConfigRoot,
  type ProjectPathCheck,
  type ProjectScanResult,
  type RootSuggestion,
} from "@/features/workspace/client"

import {
  addErrorsByField,
  addFormConfigured,
  addFormRoots,
  addPath,
  emptyAddForm,
  isAbsolutePath,
  pathsOf,
  relativePathInRoot,
  removePath,
  setPath,
  setPaths,
  validateAddForm,
  type AddPathField,
  type AddProjectForm,
} from "../lib/add-project-form"
import { pickDirectory } from "../lib/pick-directory"
import { normalizeDraftPath } from "../lib/project-view"

export interface AddProjectInput {
  path: string
  roots: ProjectConfigRoot[]
}

export type OpenProjectDialogProps = {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** 保存配置（有内容时）并打开项目；失败抛出错误，由对话框就地展示。 */
  onAdd: (input: AddProjectInput) => Promise<void>
}

const SUGGESTION_KIND: Record<
  AddPathField,
  "testCase" | "testData" | "pages" | "code"
> = {
  casePath: "testCase",
  dataPath: "testData",
  codePath: "code",
  pagePath: "pages",
}

/** 测试路径（项目根）+ 相对路径 → 选择器的起始绝对路径。 */
function absoluteFor(root: string, relative: string): string | undefined {
  const base = root.trim().replace(/[\\/]+$/, "")
  if (!base) return undefined
  const rel = relative.trim().replace(/\\/g, "/").replace(/^\/+|\/+$/g, "")
  if (!rel || rel === ".") return base
  return `${base}/${rel}`
}

function FieldError({ message }: { message?: string | null }) {
  if (!message) return null
  return <p className="m-0 mt-0.5 text-[10.5px] text-destructive">{message}</p>
}

function Hint({ children }: { children: React.ReactNode }) {
  return (
    <p className="m-0 mt-0.5 text-[10.5px] leading-relaxed text-muted-foreground/70">
      {children}
    </p>
  )
}

/** 一组多值路径：行编辑 + 建议 chips + 行级错误。 */
function PathGroup(props: {
  id: string
  label: string
  hint: string
  values: string[]
  placeholder: string
  errorOf: (index: number) => string | null
  suggestions: RootSuggestion[]
  busy: boolean
  onAdd: () => void
  onChange: (index: number, value: string) => void
  onRemove: (index: number) => void
  onBrowse: (index: number) => void
  onPick: (path: string) => void
}) {
  const {
    id,
    label,
    hint,
    values,
    placeholder,
    errorOf,
    suggestions,
    busy,
    onAdd,
    onChange,
    onRemove,
    onBrowse,
    onPick,
  } = props

  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between gap-2">
        <label htmlFor={`${id}-0`} className="text-[11px] font-medium text-foreground/80">
          {label}
          <span className="ml-1 font-normal text-muted-foreground/70">可多条</span>
        </label>
        <Button
          type="button"
          size="xs"
          variant="ghost"
          onClick={onAdd}
          disabled={busy}
          title={`再加一条${label}`}
        >
          <PlusIcon className="size-3" aria-hidden="true" />
          添加
        </Button>
      </div>

      <ul className="m-0 space-y-1.5 p-0">
        {values.map((value, index) => {
          const message = errorOf(index)
          return (
            <li key={index} className="flex items-start gap-1.5">
              <div className="min-w-0 flex-1">
                <Input
                  id={`${id}-${index}`}
                  aria-label={`${label} ${index + 1}`}
                  placeholder={placeholder}
                  value={value}
                  onChange={(event) => onChange(index, event.target.value)}
                  className="h-8 font-mono text-xs"
                  spellCheck={false}
                  aria-invalid={Boolean(message)}
                />
                <FieldError message={message} />
              </div>
              <Button
                type="button"
                size="icon-sm"
                variant="ghost"
                aria-label={`浏览${label} ${index + 1}`}
                title="选择测试路径里的目录"
                onClick={() => onBrowse(index)}
                disabled={busy}
              >
                <FolderOpenIcon className="size-3.5" aria-hidden="true" />
              </Button>              <Button
                type="button"
                size="icon-sm"
                variant="ghost"
                aria-label={`删除${label} ${index + 1}`}
                title="删除这一条（只删配置，不动磁盘文件）"
                onClick={() => onRemove(index)}
                disabled={busy}
              >
                <Trash2Icon className="size-3.5" aria-hidden="true" />
              </Button>
            </li>
          )
        })}
      </ul>

      {suggestions.length > 0 ? (
        <div className="flex flex-wrap items-center gap-1">
          <span className="text-[10.5px] text-muted-foreground/60">建议</span>
          {suggestions.map((item) => (
            <button
              key={item.path}
              type="button"
              onClick={() => onPick(item.path)}
              disabled={busy}
              title={`采用 ${item.path}`}
              className="inline-flex max-w-full items-center gap-1 rounded-full border border-border bg-muted/40 px-2 py-0.5 text-[10.5px] text-foreground/80 transition-colors hover:border-muted-foreground/40 hover:bg-muted disabled:opacity-60"
            >
              <span className="max-w-[180px] truncate font-mono">
                {item.path === "." ? "测试路径" : item.path}
              </span>
              <span className="shrink-0 text-muted-foreground/60">{item.reason}</span>
            </button>
          ))}
        </div>
      ) : null}

      <Hint>{hint}</Hint>
    </div>
  )
}

export function OpenProjectDialog({
  open,
  onOpenChange,
  onAdd,
}: OpenProjectDialogProps) {
  const [form, setForm] = React.useState<AddProjectForm>(emptyAddForm)
  const [busy, setBusy] = React.useState(false)
  const [error, setError] = React.useState<string | null>(null)
  // 校验错误只在「提交过」或「这个字段已经写了东西」时显示，刚打开时不要一片红。
  const [attempted, setAttempted] = React.useState(false)
  const wasOpen = React.useRef(false)

  // 扫描与路径检查：只读、可被下一次输入取代（seq 防止旧结果盖新结果）。
  const [scan, setScan] = React.useState<ProjectScanResult | null>(null)
  const [scanning, setScanning] = React.useState(false)
  const [scanError, setScanError] = React.useState<string | null>(null)
  const [checks, setChecks] = React.useState<Record<string, ProjectPathCheck>>({})
  const [prefilled, setPrefilled] = React.useState(0)
  const scanSeq = React.useRef(0)
  const checkSeq = React.useRef(0)
  // 用户改过的字段不再自动预填；按字段记录，这样先配好代码路径后，
  // 测试路径的扫描仍能填充用例 / Page / 数据三组。
  const editedFields = React.useRef<Set<AddPathField>>(new Set())
  // 扫描回调里拿「当前表单」而不是当初闭包里的表单。
  const formRef = React.useRef(form)

  React.useEffect(() => {
    formRef.current = form
  }, [form])

  // 每次打开都是新的一份草稿；关闭后不保留上一次的路径与扫描结果。
  React.useEffect(() => {
    if (open && !wasOpen.current) {
      setForm(emptyAddForm())
      setAttempted(false)
      setError(null)
      setBusy(false)
      setScan(null)
      setScanError(null)
      setScanning(false)
      setChecks({})
      setPrefilled(0)
      editedFields.current = new Set()
    }
    wasOpen.current = open
  }, [open])

  const rootText = form.root.trim()
  const rootReady = rootText !== "" && isAbsolutePath(rootText)
  // 根还没成形时，上一次的扫描结果不再代表这份草稿。
  const visibleScan = rootReady ? scan : null

  // -- 扫描：测试路径变化后给建议 ------------------------------------------
  React.useEffect(() => {
    if (!open) return
    if (!rootReady) return
    const seq = ++scanSeq.current
    const timer = window.setTimeout(() => {
      setScanning(true)
      setPrefilled(0)
      void scanProject({ path: rootText })
        .then((result) => {
          if (seq !== scanSeq.current) return
          setScan(result)
          setScanError(null)
          const current = formRef.current
          let next = current
          let changed = false
          let filled = 0
          const fill = (field: AddPathField, candidates: RootSuggestion[]) => {
            if (editedFields.current.has(field)) return
            const first = candidates[0]?.path
            // 代码路径与 Page 目录最终都是 code 根，不能让两边自动填成同一条。
            let duplicate = false
            if (first && (field === "codePath" || field === "pagePath")) {
              const other = field === "codePath" ? "pagePath" : "codePath"
              duplicate = pathsOf(next, other)
                .map(normalizeDraftPath)
                .includes(normalizeDraftPath(first))
            }
            const top = first && !duplicate ? first : undefined
            const values = top ? [top] : [""]
            const before = pathsOf(next, field)
            if (
              before.length === values.length &&
              before.every((value, index) => value === values[index])
            ) {
              return
            }
            next = setPaths(next, field, values)
            changed = true
            if (top) filled += 1
          }
          fill("casePath", result.suggestions.testCase)
          fill("dataPath", result.suggestions.testData)
          fill("codePath", result.suggestions.code)
          fill("pagePath", result.suggestions.pages ?? [])
          setPrefilled(filled)
          if (changed) {
            setForm(next)
          }
        })
        .catch((reason: unknown) => {
          if (seq !== scanSeq.current) return
          setScan(null)
          setScanError(
            reason instanceof Error ? reason.message : "扫描目录失败"
          )
        })
        .finally(() => {
          if (seq === scanSeq.current) setScanning(false)
        })
    }, 450)
    return () => window.clearTimeout(timer)
  }, [open, rootReady, rootText])

  // -- 存在性检查：路径变化后逐条核对 --------------------------------------
  const typedPaths = React.useMemo(() => {
    const all = [
      ...pathsOf(form, "casePath"),
      ...pathsOf(form, "dataPath"),
      ...pathsOf(form, "codePath"),
      ...pathsOf(form, "pagePath"),
    ]
    return Array.from(
      new Set(all.map(normalizeDraftPath).filter((path) => path !== ""))
    )
  }, [form])
  const checkSignature = typedPaths.join("\n")

  React.useEffect(() => {
    if (!open || !rootReady) return
    const paths = checkSignature.split("\n").filter(Boolean)
    if (paths.length === 0) return
    const seq = ++checkSeq.current
    const timer = window.setTimeout(() => {
      void checkProjectPaths({ path: rootText, paths })
        .then((result) => {
          if (seq !== checkSeq.current) return
          setChecks(
            Object.fromEntries(
              result.results.map((item) => [item.path, item] as const)
            )
          )
        })
        .catch(() => {
          // 检查失败不阻塞填写：错误由扫描/保存时再报。
        })
    }, 350)
    return () => window.clearTimeout(timer)
  }, [checkSignature, open, rootReady, rootText])

  const errors = validateAddForm(form)
  const byField = addErrorsByField(errors)
  const roots = addFormRoots(form)
  const configured = addFormConfigured(form)

  const checkOf = (raw: string): ProjectPathCheck | null => {
    const path = normalizeDraftPath(raw)
    return path ? (checks[path] ?? null) : null
  }

  /** 已存在的检查结论 → 行级错误（语法错误优先）。 */
  const pathError = (field: AddPathField, index: number): string | null => {
    const syntax = byField[fieldKey(field)][index]
    if (syntax) return syntax
    const entry = checkOf(pathsOf(form, field)[index] ?? "")
    if (!entry) return null
    if (entry.error) return entry.error
    if (!entry.exists) return "目录不存在"
    if (!entry.isDir) return "这是文件，不是目录"
    return null
  }

  const pathBlocks = (
    ["casePath", "dataPath", "codePath", "pagePath"] as AddPathField[]
  ).flatMap((field) =>
    pathsOf(form, field)
      .map((_, index) => pathError(field, index))
      .filter((message): message is string => message !== null)
  )

  const patch = (next: Partial<AddProjectForm>) => {
    setForm((current) => ({ ...current, ...next }))
  }

  const updatePath = (field: AddPathField, index: number, next: string) => {
    editedFields.current.add(field)
    setForm((current) => setPath(current, field, index, next))
  }

  const appendPath = (field: AddPathField) => {
    editedFields.current.add(field)
    setForm((current) => addPath(current, field))
  }

  const deletePath = (field: AddPathField, index: number) => {
    editedFields.current.add(field)
    setForm((current) => removePath(current, field, index))
  }

  const pickSuggested = (field: AddPathField, path: string) => {
    editedFields.current.add(field)
    setForm((current) => {
      const values = pathsOf(current, field)
      const blank = values.findIndex((item) => item.trim() === "")
      if (blank >= 0) return setPath(current, field, blank, path)
      const added = addPath(current, field)
      return setPath(added, field, values.length, path)
    })
  }

  const browseRoot = async () => {
    if (busy) return
    try {
      const picked = await pickDirectory({
        title: "选择测试路径（项目根目录）",
        defaultPath: rootText || undefined,
      })
      if (!picked) return
      patch({ root: picked })
      setError(null)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "打开目录选择器失败")
    }
  }

  const browsePath = async (field: AddPathField, index: number) => {
    if (busy) return
    if (!rootReady) {
      setError("先填测试路径，再浏览里面的子目录")
      return
    }
    try {
      const picked = await pickDirectory({
        title: "选择目录",
        defaultPath: absoluteFor(rootText, pathsOf(form, field)[index] ?? ""),
      })
      if (!picked) return
      const relative = relativePathInRoot(rootText, picked)
      if (relative === null) {
        setError(`所选目录不在测试路径内：${picked}`)
        return
      }
      updatePath(field, index, relative)
      setError(null)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "打开目录选择器失败")
    }
  }

  const close = (next: boolean) => {
    if (!next) setError(null)
    onOpenChange(next)
  }

  const submit = async () => {
    setAttempted(true)
    if (busy) return
    if (validateAddForm(form).length > 0) return
    if (pathBlocks.length > 0) return
    setBusy(true)
    setError(null)
    try {
      await onAdd({
        path: form.root.trim(),
        roots,
      })
      close(false)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "添加项目失败")
    } finally {
      setBusy(false)
    }
  }

  const suggestionsFor = (field: AddPathField): RootSuggestion[] => {
    const kind = SUGGESTION_KIND[field]
    const related: AddPathField[] =
      field === "codePath" || field === "pagePath"
        ? [field, field === "codePath" ? "pagePath" : "codePath"]
        : [field]
    const existing = new Set(
      related
        .flatMap((item) => pathsOf(form, item))
        .map((item) => normalizeDraftPath(item))
        .filter(Boolean)
    )
    return (scan?.suggestions[kind] ?? []).filter(
      (item) => !existing.has(item.path)
    )
  }

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent className="max-h-[88vh] grid-rows-[auto_minmax(0,1fr)_auto] sm:max-w-[640px]">
        <DialogHeader>
          <DialogTitle>添加项目</DialogTitle>
          <DialogDescription>
            先配置测试路径（项目根）和代码路径；会在测试路径下查找测试用例、Page
            与测试数据目录。保存后生成 .autotest/autotest.project.yaml（生成物，勿手改）。
          </DialogDescription>
        </DialogHeader>

        <div className="min-h-0 space-y-3 overflow-y-auto pr-1">
          <div className="space-y-1">
            <label
              htmlFor="add-project-root"
              className="text-[11px] font-medium text-foreground/80"
            >
              测试路径
              <span className="ml-1 font-normal text-muted-foreground/70">
                项目根目录
              </span>
              <span className="ml-0.5 text-destructive">*</span>
            </label>
            <div className="flex items-start gap-1.5">
              <div className="min-w-0 flex-1">
                <Input
                  id="add-project-root"
                  aria-label="测试路径（项目根目录）"
                  placeholder="E:/qa/demo-project/engine"
                  value={form.root}
                  onChange={(event) => patch({ root: event.target.value })}
                  className="h-8 font-mono text-xs"
                  spellCheck={false}
                  aria-invalid={Boolean(pathErrorRoot(form, attempted, byField.root))}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") void submit()
                  }}
                />
                <FieldError message={pathErrorRoot(form, attempted, byField.root)} />
              </div>
              <Button
                type="button"
                size="icon-sm"
                variant="outline"
                aria-label="浏览测试路径"
                title="选择测试路径（项目根目录）"
                onClick={() => void browseRoot()}
                disabled={busy}
              >
                <FolderOpenIcon className="size-3.5" aria-hidden="true" />
              </Button>
            </div>
            <Hint>
              绝对路径；下面放 tests / page / test_data 等目录。用例、Page 与数据路径都相对它来写。
            </Hint>
            <ScanStatus
              scanning={scanning}
              scan={visibleScan}
              error={scanError}
              prefilled={prefilled}
            />
          </div>

          <PathGroup
            id="add-project-code"
            label="代码路径"
            hint="被测系统 / SDK 源码，相对测试路径，可多条；手工填写后不会被扫描覆盖。"
            values={pathsOf(form, "codePath")}
            placeholder="src"
            errorOf={(index) => pathError("codePath", index)}
            suggestions={suggestionsFor("codePath")}
            busy={busy}
            onAdd={() => appendPath("codePath")}
            onChange={(index, next) => updatePath("codePath", index, next)}
            onRemove={(index) => deletePath("codePath", index)}
            onBrowse={(index) => void browsePath("codePath", index)}
            onPick={(path) => pickSuggested("codePath", path)}
          />

          <div className="flex items-center justify-between gap-2 pt-1">
            <span className="text-[11px] font-medium text-foreground/80">
              在测试路径下找到的目录
            </span>
            <span className="text-[10.5px] text-muted-foreground/60">
              可继续增删
            </span>
          </div>

          <PathGroup
            id="add-project-case"
            label="测试用例路径"
            hint="测试目录（pytest 用例）；由测试路径自动查找，按 api / e2e / unit 拆分时可加多条。"
            values={pathsOf(form, "casePath")}
            placeholder="tests"
            errorOf={(index) => pathError("casePath", index)}
            suggestions={suggestionsFor("casePath")}
            busy={busy}
            onAdd={() => appendPath("casePath")}
            onChange={(index, next) => updatePath("casePath", index, next)}
            onRemove={(index) => deletePath("casePath", index)}
            onBrowse={(index) => void browsePath("casePath", index)}
            onPick={(path) => pickSuggested("casePath", path)}
          />

          <PathGroup
            id="add-project-page"
            label="Page 目录"
            hint="Page Object 目录，保存为代码根；在测试路径下按 page / pages 名称查找。"
            values={pathsOf(form, "pagePath")}
            placeholder="pages"
            errorOf={(index) => pathError("pagePath", index)}
            suggestions={suggestionsFor("pagePath")}
            busy={busy}
            onAdd={() => appendPath("pagePath")}
            onChange={(index, next) => updatePath("pagePath", index, next)}
            onRemove={(index) => deletePath("pagePath", index)}
            onBrowse={(index) => void browsePath("pagePath", index)}
            onPick={(path) => pickSuggested("pagePath", path)}
          />

          <PathGroup
            id="add-project-data"
            label="测试数据路径"
            hint="测试数据目录（YAML / JSON 等）；由测试路径自动查找，按 test_cases / visual 拆分时可加多条。"
            values={pathsOf(form, "dataPath")}
            placeholder="test_data"
            errorOf={(index) => pathError("dataPath", index)}
            suggestions={suggestionsFor("dataPath")}
            busy={busy}
            onAdd={() => appendPath("dataPath")}
            onChange={(index, next) => updatePath("dataPath", index, next)}
            onRemove={(index) => deletePath("dataPath", index)}
            onBrowse={(index) => void browsePath("dataPath", index)}
            onPick={(path) => pickSuggested("dataPath", path)}
          />

          {error ? <p className="m-0 text-xs text-destructive">{error}</p> : null}

          {pathBlocks.length === 0 ? (
            <p className="m-0 text-[10.5px] leading-relaxed text-muted-foreground/70">
              {configured
                ? `${roots.length} 条根 · pytest（内置） · 保存后生成 .autotest/autotest.project.yaml`
                : "没填根：直接打开目录；pytest 项目会自动绑定内置引擎并生成配置，其他目录按只读打开。"}
            </p>
          ) : null}
        </div>

        <div className="flex flex-none flex-col gap-2">
          {attempted && pathBlocks.length > 0 ? (
            <p className="m-0 text-[11px] text-destructive">
              {pathBlocks.length} 条路径需要修正：红色提示的目录要真实存在，且路径必须是项目相对路径。
            </p>
          ) : null}
          <DialogFooter>
            <Button type="button" variant="ghost" disabled={busy} onClick={() => close(false)}>
              取消
            </Button>
            <Button
              type="button"
              disabled={busy || (attempted && pathBlocks.length > 0)}
              onClick={() => void submit()}
            >
              {busy ? "添加中…" : configured ? "添加并打开" : "打开"}
            </Button>
          </DialogFooter>
        </div>
      </DialogContent>
    </Dialog>
  )
}

/** 根目录的错误：只有提交过或已经写了东西才显示。 */
function pathErrorRoot(
  form: AddProjectForm,
  attempted: boolean,
  message?: string
): string | null {
  if (!message) return null
  if (attempted || form.root.trim() !== "") return message
  return null
}

function fieldKey(
  field: AddPathField
): "casePaths" | "dataPaths" | "codePaths" | "pagePaths" {
  if (field === "casePath") return "casePaths"
  if (field === "dataPath") return "dataPaths"
  if (field === "codePath") return "codePaths"
  return "pagePaths"
}

/** 扫描状态：一行字说清「扫了多少、找到几条、预填了几条 / 为什么没扫」。 */
function ScanStatus(props: {
  scanning: boolean
  scan: ProjectScanResult | null
  error: string | null
  prefilled: number
}) {
  const { scanning, scan, error, prefilled } = props
  if (scanning) {
    return (
      <p className="m-0 mt-0.5 flex items-center gap-1 text-[10.5px] text-muted-foreground/70">
        正在测试路径下查找测试 / Page / 测试数据目录…
      </p>
    )
  }
  if (error) {
    return <FieldError message={`扫描失败：${error}`} />
  }
  if (!scan) return null
  const total =
    scan.suggestions.testCase.length +
    scan.suggestions.testData.length +
    (scan.suggestions.pages?.length ?? 0) +
    scan.suggestions.code.length
  const engines = scan.engines ?? []
  const rootEngine = engines.find((item) => item.path === ".")
  const nestedEngines = engines
    .filter((item) => item.path !== ".")
    .map((item) => `${item.path}（${item.name || item.id || "清单不可读"}）`)
  return (
    <p className="m-0 mt-0.5 flex flex-wrap items-center gap-1 text-[10.5px] text-muted-foreground/70">
      <InfoIcon className="size-3 shrink-0" aria-hidden="true" />
      扫描 {scan.scanned} 个目录
      {scan.truncated ? "（目录太多，已截断）" : ""}
      {scan.pytest?.detected
        ? ` · 识别为 pytest 项目（${
            scan.pytest.evidence[0] ?? `${scan.pytest.testFiles} 个用例文件`
          }）`
        : ""}
      {total > 0 ? ` · ${total} 条候选` : " · 没有找到明显的候选"}
      {prefilled > 0
        ? ` · 已按目录结构预填 ${prefilled} 条，请核对`
        : ""}
      {rootEngine ? ` · 项目根是引擎包（${rootEngine.id || "清单不可读"}）` : ""}
      {nestedEngines.length > 0
        ? ` · 项目内的引擎目录不作用例/数据候选：${nestedEngines.join("、")}`
        : ""}
      {scan.warnings && scan.warnings.length > 0 ? ` · ${scan.warnings[0]}` : ""}
    </p>
  )
}
