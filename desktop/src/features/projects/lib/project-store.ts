/**
 * 项目路径配置仓库。
 *
 * 当前版本把配置持久化到 WebView 的 localStorage：
 * - 单用户 / 单机，不需要服务端；
 * - 纯浏览器 `npm run dev` 与 Tauri 窗口行为一致；
 * - 文档结构带 `schemaVersion`，后续可平滑迁移到
 *   `autotest.yaml` 或 Tauri Store / SQLite。
 *
 * 配置只保存路径本身。语言 / 框架 / 数据格式由 `path-inspection.ts` 调桌面端
 * 扫描目录得到，放在 `inspections` 里：这是内存缓存，不写 localStorage——
 * 目录内容会变，持久化一份过期识别结论比每次重新扫描更糟。
 *
 * 所有写操作都走 `project-path-rules.ts` 的校验，校验失败不落盘；
 * 成功后会同步更新内存、持久化并通知 `useSyncExternalStore` 订阅者。
 */

import * as React from "react"

import { inspectProjectPath, InspectionError } from "./path-inspection.ts"
import {
  MAX_PATHS_PER_KIND,
  PATH_KINDS,
  PROJECT_CONFIG_SCHEMA_VERSION,
  sanitizeDocument,
  validatePathInput,
  validateProjectInput,
} from "./project-path-rules.ts"
import type {
  FieldErrors,
  PathInspection,
  PathKind,
  Project,
  ProjectConfigDocument,
  ProjectDraft,
  ProjectPath,
  ProjectPathDraft,
  ProjectPathInput,
} from "./project-path-rules.ts"

/** localStorage 键；文档结构版本与键后缀保持一致，v1 只读迁移。 */
export const PROJECT_CONFIG_STORAGE_KEY = "autotest.project-config.v2"
/** 旧版本存储键：只在 v2 键为空时读取，迁移后保留作为备份。 */
export const LEGACY_PROJECT_CONFIG_STORAGE_KEYS = [
  "autotest.project-config.v1",
] as const
/** 损坏内容的备份键：避免一次解析失败就把用户配置永久覆盖。 */
export const PROJECT_CONFIG_BACKUP_KEY = `${PROJECT_CONFIG_STORAGE_KEY}.corrupt`

export interface ProjectConfigState {
  document: ProjectConfigDocument
  /** 加载期自动修复记录；由页面提示并允许关闭。 */
  warnings: string[]
  /** 最近一次写入 localStorage 的错误；null 表示正常。 */
  persistError: string | null
  /** pathId → 最近一次自动识别结果；临时状态，不持久化。 */
  inspections: Readonly<Record<string, PathInspection>>
  /** 正在扫描的 pathId，列表据此显示“检测中”。 */
  inspecting: readonly string[]
}

export type MutationResult<T> =
  | { ok: true; value: T }
  | { ok: false; errors: FieldErrors }

/** 新建项目时一并写入的初始路径。 */
export interface ProjectCreationResult {
  project: Project
  paths: ProjectPath[]
}

const listeners = new Set<() => void>()
let state: ProjectConfigState | null = null
/** 同一个 pathId 的扫描合并成一个 Promise；签名包含项目根与路径值，改路径后重扫。 */
interface InflightInspection {
  signature: string
  promise: Promise<PathInspection | null>
}
const inflight = new Map<string, InflightInspection>()

function nowIso(): string {
  return new Date().toISOString()
}

function createId(prefix: "prj" | "path"): string {
  const cryptoApi = globalThis.crypto
  if (cryptoApi && typeof cryptoApi.randomUUID === "function") {
    return `${prefix}_${cryptoApi.randomUUID()}`
  }
  return `${prefix}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 10)}`
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

function errorMessage(error: unknown): string {
  if (error instanceof Error && error.message) return error.message
  return "本地存储不可用"
}

function emit(): void {
  for (const listener of listeners) listener()
}

function subscribe(listener: () => void): () => void {
  // 保证首次订阅前状态已加载，避免 getSnapshot 在 null 上取值。
  getState()
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

function getState(): ProjectConfigState {
  if (!state) state = loadState()
  return state
}

/**
 * 首屏示例项目。
 *
 * 第一次打开（localStorage 为空）时给出一套可读的“当前仓库”配置，
 * 让页面不是空白；用户可以改名、改根路径或直接删除。
 */
function seedDocument(now: string): ProjectConfigDocument {
  const projectId = "prj_auto_test"
  const paths: ProjectPath[] = [
    {
      id: "path_engine_src",
      projectId,
      kind: "code",
      name: "Python 引擎源码",
      path: "engine/src",
      basePath: "",
      description: "配置、core、数据加载与安全模块。",
      enabled: true,
      createdAt: now,
      updatedAt: now,
    },
    {
      id: "path_desktop_src",
      projectId,
      kind: "code",
      name: "桌面客户端源码",
      path: "desktop/src",
      basePath: "",
      description: "Tauri + React 客户端。",
      enabled: true,
      createdAt: now,
      updatedAt: now,
    },
    {
      id: "path_test_data",
      projectId,
      kind: "testData",
      name: "引擎测试数据",
      path: "engine/test_data",
      basePath: "",
      description: "YAML 数据组与视觉基线。",
      enabled: true,
      createdAt: now,
      updatedAt: now,
    },
    {
      id: "path_tests_unit",
      projectId,
      kind: "testCase",
      name: "引擎单元测试",
      path: "engine/tests/unit",
      basePath: "",
      description: "不启动浏览器、不联网的回归用例。",
      enabled: true,
      createdAt: now,
      updatedAt: now,
    },
    {
      id: "path_tests_e2e",
      projectId,
      kind: "testCase",
      name: "引擎端到端测试",
      path: "engine/tests/e2e",
      basePath: "",
      description: "需要浏览器与可用环境的用例。",
      enabled: true,
      createdAt: now,
      updatedAt: now,
    },
  ]

  return {
    schemaVersion: PROJECT_CONFIG_SCHEMA_VERSION,
    activeProjectId: projectId,
    updatedAt: now,
    projects: [
      {
        id: projectId,
        name: "auto_test",
        rootPath: ".",
        description: "当前仓库：Python 引擎 + 桌面客户端（示例配置）。",
        createdAt: now,
        updatedAt: now,
        paths,
      },
    ],
  }
}

function persist(document: ProjectConfigDocument): string | null {
  if (typeof window === "undefined") return "当前环境不支持本地存储"
  try {
    window.localStorage.setItem(
      PROJECT_CONFIG_STORAGE_KEY,
      JSON.stringify(document, null, 2)
    )
    return null
  } catch (error) {
    return errorMessage(error)
  }
}

function backupRaw(raw: string): void {
  if (typeof window === "undefined") return
  try {
    window.localStorage.setItem(PROJECT_CONFIG_BACKUP_KEY, raw)
  } catch {
    // 备份失败不影响主流程：配置本身已经无法解析，至少先让应用能打开。
  }
}

/** 读取 v2 配置；为空时回退到 v1 键，供一次性迁移。 */
function readStored(): { raw: string; key: string } | null {
  const keys = [PROJECT_CONFIG_STORAGE_KEY, ...LEGACY_PROJECT_CONFIG_STORAGE_KEYS]
  for (const key of keys) {
    const raw = window.localStorage.getItem(key)
    if (raw) return { raw, key }
  }
  return null
}

function loadState(): ProjectConfigState {
  const now = nowIso()

  if (typeof window === "undefined") {
    return {
      document: seedDocument(now),
      warnings: [],
      persistError: "当前环境不支持本地存储",
      inspections: {},
      inspecting: [],
    }
  }

  let stored: { raw: string; key: string } | null = null
  try {
    stored = readStored()
  } catch (error) {
    return {
      document: seedDocument(now),
      warnings: ["无法读取本地配置，已加载示例项目"],
      persistError: errorMessage(error),
      inspections: {},
      inspecting: [],
    }
  }

  if (!stored) {
    const document = seedDocument(now)
    return {
      document,
      warnings: [],
      persistError: persist(document),
      inspections: {},
      inspecting: [],
    }
  }

  let parsed: unknown
  try {
    parsed = JSON.parse(stored.raw)
  } catch {
    backupRaw(stored.raw)
    const document = seedDocument(now)
    return {
      document,
      warnings: ["本地配置不是合法 JSON，已备份原内容并加载示例项目"],
      persistError: persist(document),
      inspections: {},
      inspecting: [],
    }
  }

  if (!isRecord(parsed)) {
    backupRaw(stored.raw)
    const document = seedDocument(now)
    return {
      document,
      warnings: ["本地配置内容无法识别，已备份原内容并加载示例项目"],
      persistError: persist(document),
      inspections: {},
      inspecting: [],
    }
  }

  // 版本判断交给 sanitizeDocument：它接受 v1 并升级到 v2。
  if (parsed.schemaVersion !== 1 && parsed.schemaVersion !== 2) {
    backupRaw(stored.raw)
    const document = seedDocument(now)
    return {
      document,
      warnings: ["本地配置版本无法识别，已备份原内容并加载示例项目"],
      persistError: persist(document),
      inspections: {},
      inspecting: [],
    }
  }

  const { document, warnings } = sanitizeDocument(parsed, now)
  return {
    document,
    warnings,
    // 发生迁移 / 自动修复时立刻回写，避免同一批 warning 每次启动都出现。
    persistError:
      warnings.length > 0 || stored.key !== PROJECT_CONFIG_STORAGE_KEY
        ? persist(document)
        : null,
    inspections: {},
    inspecting: [],
  }
}

function commit(
  document: ProjectConfigDocument,
  forgetInspections: readonly string[] = []
): ProjectConfigState {
  const previous = getState()
  const inspections = { ...previous.inspections }
  for (const pathId of forgetInspections) delete inspections[pathId]

  const next: ProjectConfigState = {
    ...previous,
    document,
    inspections,
    persistError: persist(document),
  }
  state = next
  emit()
  return next
}

function findProject(
  document: ProjectConfigDocument,
  projectId: string
): Project | null {
  return document.projects.find((project) => project.id === projectId) ?? null
}

function buildPath(
  input: ProjectPathInput,
  projectId: string,
  now: string,
  existing?: ProjectPath
): ProjectPath {
  return {
    id: existing?.id ?? createId("path"),
    projectId,
    kind: input.kind,
    name: input.name,
    path: input.path,
    basePath: input.basePath,
    description: input.description,
    enabled: input.enabled,
    createdAt: existing?.createdAt ?? now,
    updatedAt: now,
  }
}

/** 当前项目：优先 activeProjectId，失效时回退到列表第一条。 */
export function activeProjectOf(
  document: ProjectConfigDocument
): Project | null {
  return (
    document.projects.find(
      (project) => project.id === document.activeProjectId
    ) ??
    document.projects[0] ??
    null
  )
}

export function useProjectConfig(): ProjectConfigState {
  return React.useSyncExternalStore(subscribe, getState, getState)
}

const getDocument = (): ProjectConfigDocument => getState().document

/**
 * 只订阅持久化文档的 Hook。
 *
 * 自动识别结果更新很频繁，但外壳（标题栏、侧栏）只关心项目列表；单独暴露
 * 文档快照可以避免每次扫描都重渲染整个应用。
 */
export function useProjectDocument(): ProjectConfigDocument {
  return React.useSyncExternalStore(subscribe, getDocument, getDocument)
}

/** 非 React 消费者（脚本 / 测试 / 后续 IPC）读取当前快照。 */
export function getProjectConfigSnapshot(): ProjectConfigState {
  return getState()
}

/** 读取某条路径最近一次识别结果；没有扫描过时为 null。 */
export function getPathInspection(pathId: string): PathInspection | null {
  return getState().inspections[pathId] ?? null
}

export function dismissProjectConfigWarnings(): void {
  const current = getState()
  if (current.warnings.length === 0) return
  state = { ...current, warnings: [] }
  emit()
}

export function createProject(draft: ProjectDraft): MutationResult<Project> {
  const current = getState()
  const validation = validateProjectInput(draft, current.document.projects)
  if (!validation.ok) return { ok: false, errors: validation.errors }

  const now = nowIso()
  const project: Project = {
    id: createId("prj"),
    name: validation.value.name,
    rootPath: validation.value.rootPath,
    description: validation.value.description,
    createdAt: now,
    updatedAt: now,
    paths: [],
  }

  commit({
    ...current.document,
    projects: [...current.document.projects, project],
    activeProjectId: project.id,
    updatedAt: now,
  })
  return { ok: true, value: project }
}

/**
 * 新建项目并原子写入初始路径。
 *
 * 项目与路径必须一起成功：如果先建项目再逐条加路径，第二条失败时用户会得到
 * 一个“建了一半”的项目。这里先完整校验，再把项目与路径一次性提交。
 *
 * 路径错误以 `paths.<kind>.<field>` 返回，创建弹窗可以定位到具体行。
 */
export function createProjectWithPaths(
  draft: ProjectDraft,
  pathDrafts: readonly ProjectPathDraft[]
): MutationResult<ProjectCreationResult> {
  const current = getState()
  const validation = validateProjectInput(draft, current.document.projects)
  if (!validation.ok) return { ok: false, errors: validation.errors }

  const now = nowIso()
  const projectId = createId("prj")
  const project: Project = {
    id: projectId,
    name: validation.value.name,
    rootPath: validation.value.rootPath,
    description: validation.value.description,
    createdAt: now,
    updatedAt: now,
    paths: [],
  }

  const errors: FieldErrors = {}
  const paths: ProjectPath[] = []

  for (const pathDraft of pathDrafts) {
    const pathValidation = validatePathInput(pathDraft, project)
    if (!pathValidation.ok) {
      for (const [field, message] of Object.entries(pathValidation.errors)) {
        if (field === "_form") errors._form = message
        else errors[`paths.${pathDraft.kind}.${field}`] = message
      }
      continue
    }

    const path = buildPath(pathValidation.value, projectId, now)
    // 先放进临时项目，后续行才能对名称 / 路径做同类型查重。
    project.paths.push(path)
    paths.push(path)
  }

  if (Object.keys(errors).length > 0) return { ok: false, errors }

  commit({
    ...current.document,
    projects: [...current.document.projects, project],
    activeProjectId: project.id,
    updatedAt: now,
  })
  return { ok: true, value: { project, paths } }
}

export function updateProject(
  projectId: string,
  draft: ProjectDraft
): MutationResult<Project> {
  const current = getState()
  const project = findProject(current.document, projectId)
  if (!project) {
    return { ok: false, errors: { _form: "项目不存在或已被删除" } }
  }

  const validation = validateProjectInput(
    draft,
    current.document.projects,
    projectId
  )
  if (!validation.ok) return { ok: false, errors: validation.errors }

  const now = nowIso()
  const nextProject: Project = {
    ...project,
    name: validation.value.name,
    rootPath: validation.value.rootPath,
    description: validation.value.description,
    updatedAt: now,
  }
  // 根路径变了，之前扫描的目录已经不代表这个项目，全部作废重扫。
  const rootChanged = project.rootPath !== nextProject.rootPath

  commit(
    {
      ...current.document,
      projects: current.document.projects.map((item) =>
        item.id === projectId ? nextProject : item
      ),
      updatedAt: now,
    },
    rootChanged ? project.paths.map((path) => path.id) : []
  )
  return { ok: true, value: nextProject }
}

export function deleteProject(projectId: string): MutationResult<Project> {
  const current = getState()
  const project = findProject(current.document, projectId)
  if (!project) {
    return { ok: false, errors: { _form: "项目不存在或已被删除" } }
  }

  const now = nowIso()
  const projects = current.document.projects.filter(
    (item) => item.id !== projectId
  )
  const activeProjectId =
    current.document.activeProjectId === projectId
      ? (projects[0]?.id ?? null)
      : current.document.activeProjectId

  commit(
    {
      ...current.document,
      projects,
      activeProjectId,
      updatedAt: now,
    },
    project.paths.map((path) => path.id)
  )
  return { ok: true, value: project }
}

export function setActiveProject(projectId: string): MutationResult<Project> {
  const current = getState()
  const project = findProject(current.document, projectId)
  if (!project) {
    return { ok: false, errors: { _form: "项目不存在或已被删除" } }
  }
  if (current.document.activeProjectId === projectId) {
    return { ok: true, value: project }
  }

  const now = nowIso()
  commit({
    ...current.document,
    activeProjectId: projectId,
    updatedAt: now,
  })
  return { ok: true, value: project }
}

export function addPath(
  projectId: string,
  draft: ProjectPathDraft
): MutationResult<ProjectPath> {
  const current = getState()
  const project = findProject(current.document, projectId)
  if (!project) {
    return { ok: false, errors: { _form: "项目不存在或已被删除" } }
  }

  const validation = validatePathInput(draft, project)
  if (!validation.ok) return { ok: false, errors: validation.errors }

  const now = nowIso()
  const path = buildPath(validation.value, projectId, now)
  const nextProject: Project = {
    ...project,
    paths: [...project.paths, path],
    updatedAt: now,
  }

  commit({
    ...current.document,
    projects: current.document.projects.map((item) =>
      item.id === projectId ? nextProject : item
    ),
    updatedAt: now,
  })
  return { ok: true, value: path }
}

/**
 * 批量添加路径（例如“扫描项目根目录后一键采纳”）。
 *
 * 与 `createProjectWithPaths` 一样先整体校验再提交：一条非法就不写入任何路径，
 * 避免推荐列表只落进去一半。
 */
export function addPaths(
  projectId: string,
  drafts: readonly ProjectPathDraft[]
): MutationResult<ProjectPath[]> {
  const current = getState()
  const project = findProject(current.document, projectId)
  if (!project) {
    return { ok: false, errors: { _form: "项目不存在或已被删除" } }
  }

  const now = nowIso()
  const nextProject: Project = {
    ...project,
    paths: [...project.paths],
  }
  const errors: FieldErrors = {}
  const paths: ProjectPath[] = []

  drafts.forEach((draft, index) => {
    const validation = validatePathInput(draft, nextProject)
    if (!validation.ok) {
      for (const [field, message] of Object.entries(validation.errors)) {
        errors[`paths.${index}.${field}`] = message
      }
      return
    }
    const path = buildPath(validation.value, projectId, now)
    nextProject.paths.push(path)
    paths.push(path)
  })

  if (Object.keys(errors).length > 0) return { ok: false, errors }
  if (paths.length === 0) return { ok: true, value: [] }

  nextProject.updatedAt = now
  commit({
    ...current.document,
    projects: current.document.projects.map((item) =>
      item.id === projectId ? nextProject : item
    ),
    updatedAt: now,
  })
  return { ok: true, value: paths }
}

export function updatePath(
  projectId: string,
  pathId: string,
  draft: ProjectPathDraft
): MutationResult<ProjectPath> {
  const current = getState()
  const project = findProject(current.document, projectId)
  if (!project) {
    return { ok: false, errors: { _form: "项目不存在或已被删除" } }
  }

  const existing = project.paths.find((path) => path.id === pathId)
  if (!existing) {
    return { ok: false, errors: { _form: "路径不存在或已被删除" } }
  }

  const validation = validatePathInput(draft, project, pathId)
  if (!validation.ok) return { ok: false, errors: validation.errors }

  const now = nowIso()
  const nextPath = buildPath(validation.value, projectId, now, existing)
  const nextProject: Project = {
    ...project,
    paths: project.paths.map((path) => (path.id === pathId ? nextPath : path)),
    updatedAt: now,
  }
  // 路径值 / 基准变了，旧识别结果不再对应这个目录；名称 / 说明变化则保留。
  const pathChanged =
    existing.path !== nextPath.path || existing.basePath !== nextPath.basePath

  commit(
    {
      ...current.document,
      projects: current.document.projects.map((item) =>
        item.id === projectId ? nextProject : item
      ),
      updatedAt: now,
    },
    pathChanged ? [pathId] : []
  )
  return { ok: true, value: nextPath }
}

export function deletePath(
  projectId: string,
  pathId: string
): MutationResult<ProjectPath> {
  const current = getState()
  const project = findProject(current.document, projectId)
  if (!project) {
    return { ok: false, errors: { _form: "项目不存在或已被删除" } }
  }

  const existing = project.paths.find((path) => path.id === pathId)
  if (!existing) {
    return { ok: false, errors: { _form: "路径不存在或已被删除" } }
  }

  const now = nowIso()
  const nextProject: Project = {
    ...project,
    paths: project.paths.filter((path) => path.id !== pathId),
    updatedAt: now,
  }

  commit(
    {
      ...current.document,
      projects: current.document.projects.map((item) =>
        item.id === projectId ? nextProject : item
      ),
      updatedAt: now,
    },
    [pathId]
  )
  return { ok: true, value: existing }
}

export function setPathEnabled(
  projectId: string,
  pathId: string,
  enabled: boolean
): MutationResult<ProjectPath> {
  const current = getState()
  const project = findProject(current.document, projectId)
  if (!project) {
    return { ok: false, errors: { _form: "项目不存在或已被删除" } }
  }

  const existing = project.paths.find((path) => path.id === pathId)
  if (!existing) {
    return { ok: false, errors: { _form: "路径不存在或已被删除" } }
  }
  if (existing.enabled === enabled) {
    return { ok: true, value: existing }
  }

  const now = nowIso()
  const nextPath: ProjectPath = { ...existing, enabled, updatedAt: now }
  const nextProject: Project = {
    ...project,
    paths: project.paths.map((path) => (path.id === pathId ? nextPath : path)),
    updatedAt: now,
  }

  commit(
    {
      ...current.document,
      projects: current.document.projects.map((item) =>
        item.id === projectId ? nextProject : item
      ),
      updatedAt: now,
    },
    // 停用期间目录可能已经变了；重新启用时作废旧结果，让页面立即重扫。
    enabled ? [pathId] : []
  )
  return { ok: true, value: nextPath }
}

function setInspecting(pathId: string, pending: boolean): void {
  const current = getState()
  const has = current.inspecting.includes(pathId)
  if (pending === has) return
  state = {
    ...current,
    inspecting: pending
      ? [...current.inspecting, pathId]
      : current.inspecting.filter((id) => id !== pathId),
  }
  emit()
}

/** 提交识别结果；提交前确认项目根、基准目录、路径值都没有在扫描期间被改掉。 */
function storeInspection(
  projectId: string,
  pathId: string,
  expectedRoot: string,
  expectedBase: string,
  expectedPath: string,
  inspection: PathInspection
): PathInspection | null {
  const current = getState()
  const project = findProject(current.document, projectId)
  const path = project?.paths.find((item) => item.id === pathId)
  if (
    !project ||
    project.rootPath !== expectedRoot ||
    !path ||
    path.basePath !== expectedBase ||
    path.path !== expectedPath
  ) {
    return null
  }

  state = {
    ...current,
    inspections: { ...current.inspections, [pathId]: inspection },
  }
  emit()
  return inspection
}

function failureInspection(error: unknown): PathInspection {
  const message =
    error instanceof InspectionError
      ? error.message
      : error instanceof Error && error.message
        ? error.message
        : "自动识别失败"
  return {
    status: "error",
    checkedAt: nowIso(),
    resolvedPath: "",
    exists: false,
    isDirectory: false,
    fileCount: 0,
    truncated: false,
    languages: [],
    frameworks: [],
    dataFormats: [],
    warnings: [],
    message,
  }
}

async function runInspection(
  projectId: string,
  rootPath: string,
  path: ProjectPath
): Promise<PathInspection | null> {
  const expectedPath = path.path
  const expectedBase = path.basePath
  let result: PathInspection | null = null
  try {
    const inspection = await inspectProjectPath({
      rootPath,
      basePath: expectedBase,
      path: expectedPath,
      kind: path.kind,
    })
    result = storeInspection(
      projectId,
      path.id,
      rootPath,
      expectedBase,
      expectedPath,
      inspection
    )
  } catch (error) {
    result = storeInspection(
      projectId,
      path.id,
      rootPath,
      expectedBase,
      expectedPath,
      failureInspection(error)
    )
  } finally {
    setInspecting(path.id, false)
  }
  return result
}

/**
 * 扫描一条路径。
 *
 * 已有结果且未传 `force` 时直接复用；同一路径的并发调用共享一个 Promise。
 * 扫描期间路径 / 项目根被改掉时不采用旧结果；签名不同则等旧任务结束后重扫。
 */
export function refreshPathInspection(
  projectId: string,
  pathId: string,
  options: { force?: boolean } = {}
): Promise<PathInspection | null> {
  const current = getState()
  const project = findProject(current.document, projectId)
  const path = project?.paths.find((item) => item.id === pathId)
  if (!project || !path) return Promise.resolve(null)

  if (!options.force) {
    const cached = current.inspections[pathId]
    if (cached) return Promise.resolve(cached)
  }

  const signature = `${project.rootPath}\u0000${path.basePath}\u0000${path.path}`
  const running = inflight.get(pathId)
  if (running) {
    if (running.signature === signature) return running.promise
    // 路径刚被编辑过：旧扫描结果已经无效，等它结束后再按新路径扫一次。
    return running.promise
      .catch(() => null)
      .then(() => refreshPathInspection(projectId, pathId, options))
  }

  setInspecting(pathId, true)
  const task = runInspection(projectId, project.rootPath, path)
  let tracked: Promise<PathInspection | null>
  tracked = task.finally(() => {
    if (inflight.get(pathId)?.promise === tracked) inflight.delete(pathId)
  })
  inflight.set(pathId, { signature, promise: tracked })
  return tracked
}

/** 限制并发：50 条路径同时扫盘会把磁盘打满，3 条一组足够快。 */
const INSPECTION_CONCURRENCY = 3

async function runLimited<T>(
  items: readonly T[],
  limit: number,
  worker: (item: T) => Promise<void>
): Promise<void> {
  let index = 0
  const size = Math.min(limit, items.length)
  const runners = Array.from({ length: size }, async () => {
    while (true) {
      const current = index
      index += 1
      if (current >= items.length) return
      await worker(items[current])
    }
  })
  await Promise.all(runners)
}

/**
 * 扫描一个项目下的路径。
 *
 * 默认只扫描已启用的路径，且只补缺失的结果；`force` 用于「全部重新检测」。
 * 返回本次真正得到的结果（含失败的 error 结果）。
 */
export async function refreshProjectInspections(
  projectId: string,
  options: { force?: boolean; includeDisabled?: boolean } = {}
): Promise<PathInspection[]> {
  const current = getState()
  const project = findProject(current.document, projectId)
  if (!project) return []

  const targets = project.paths.filter(
    (path) =>
      (options.includeDisabled || path.enabled) &&
      (options.force || !current.inspections[path.id])
  )
  const results: PathInspection[] = []

  await runLimited(targets, INSPECTION_CONCURRENCY, async (path) => {
    const inspection = await refreshPathInspection(projectId, path.id, {
      force: options.force,
    })
    if (inspection) results.push(inspection)
  })
  return results
}

/** 供页面统计 / 测试使用：各类型路径数量。 */
export function countPaths(
  project: Project
): Record<PathKind, { total: number; enabled: number }> {
  const counts: Record<PathKind, { total: number; enabled: number }> = {
    code: { total: 0, enabled: 0 },
    testData: { total: 0, enabled: 0 },
    testCase: { total: 0, enabled: 0 },
  }
  for (const path of project.paths) {
    counts[path.kind].total += 1
    if (path.enabled) counts[path.kind].enabled += 1
  }
  return counts
}

/** 每种类型最多允许的路径条数，页面提示用。 */
export const PATH_LIMIT_PER_KIND = MAX_PATHS_PER_KIND

/** 类型顺序固定，页面按它渲染三个分区。 */
export const PROJECT_PATH_KIND_ORDER = PATH_KINDS

if (typeof window !== "undefined") {
  const legacyKeys: readonly string[] = LEGACY_PROJECT_CONFIG_STORAGE_KEYS
  window.addEventListener("storage", (event) => {
    if (
      event.key !== null &&
      event.key !== PROJECT_CONFIG_STORAGE_KEY &&
      !legacyKeys.includes(event.key)
    ) {
      return
    }
    // 另一个窗口改了文档：旧识别结果可能对应已删除的路径，整体丢弃。
    state = loadState()
    emit()
  })
}
