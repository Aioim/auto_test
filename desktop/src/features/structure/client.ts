/**
 * V5 workspace IPC client.
 *
 * Only the new `host_v5_workspace_*` commands are used here. The old
 * project/engine RPC surface is intentionally not imported.
 */

import { invoke, isTauri } from "@tauri-apps/api/core"
import { listen, type UnlistenFn } from "@tauri-apps/api/event"

export type Role =
  | "business"
  | "test-project"
  | "test-framework"
  | "shared"
  | "infra"
  | "container"
  | "unknown"

export type Side =
  | "frontend"
  | "backend"
  | "desktop"
  | "mobile"
  | "fullstack"
  | "shared"
  | "unknown"

export type ItemStatus = "present" | "missing"
export type GitKind = "none" | "directory" | "file"

export interface Evidence {
  file: string
  signal: string
  weight: number
}

export interface ManifestInfo {
  path: string
  ecosystem: string
  name?: string | null
}

export interface VcsInfo {
  root: string
  kind: GitKind
}

export interface ScopeVariant {
  id: string
  args: string[]
  env?: Record<string, string>
}

export interface TestScope {
  id: string
  componentId: string
  status: ItemStatus
  name: string
  runner: string
  root: string
  configPath?: string | null
  configKind?: string | null
  configFiles: string[]
  testPaths: string[]
  testFileCount: number
  supported: boolean
  unsupportedReason?: string | null
  dataRoots: string[]
  codeRoots: string[]
  externalPaths: string[]
  variants: ScopeVariant[]
  command?: string[] | null
  allowCodeEdits: boolean
  overrideSource: boolean
}

export interface Component {
  id: string
  name: string
  path: string
  role: Role
  sides: Side[]
  languages: string[]
  stacks: string[]
  manifests: ManifestInfo[]
  vcs: VcsInfo
  testScopes: TestScope[]
  confidence: number
  evidence: Evidence[]
  status: ItemStatus
  overrideSource: boolean
  packageName?: string | null
  version?: string | null
}

export interface WorkspaceWarning {
  code: string
  message: string
  path?: string | null
}

export interface ScanStats {
  files: number
  dirs: number
  truncated: boolean
  scanDurationMs: number
}

export interface Workspace {
  schemaVersion: number
  id: string
  name: string
  root: string
  scanRoot: string
  gitRoot?: string | null
  gitKind: GitKind
  addedAt: string
  scannedAt: string
  scannerVersion: string
  status: ItemStatus
  stale: boolean
  envRoot: string
  components: Component[]
  warnings: WorkspaceWarning[]
  stats: ScanStats
}

export interface WorkspaceSummary {
  schemaVersion: number
  id: string
  name: string
  root: string
  gitRoot?: string | null
  gitKind: GitKind
  addedAt: string
  scannedAt: string
  scannerVersion: string
  status: ItemStatus
  componentCount: number
  testScopeCount: number
  roleCounts: Record<string, number>
  runners: Record<string, number>
}

export interface WorkspaceList {
  current: string | null
  workspaces: WorkspaceSummary[]
}

export interface NestedLocation {
  workspaceId: string
  path: string
}

export interface AddOutcome {
  workspace: Workspace
  created: boolean
  nested?: NestedLocation | null
}

export interface ProjectInitRequest {
  parentDir: string
  name: string
  template?: string | null
  python?: string | null
  gitInit?: boolean
}

export interface ProjectInitOutcome {
  root: string
  name: string
  template: string
  files: string[]
  gitInitialized: boolean
  warnings: string[]
}

export interface RemoveOutcome {
  removed: boolean
  workspaceId: string
  current: string | null
}

export interface RelocateOutcome {
  workspace: Workspace
  current: string | null
}

export type RuntimeState =
  | "ready"
  | "missing"
  | "explicit-invalid"
  | "project-incompatible"

export interface RuntimeCandidate {
  path: string
  source: string
  kind: string
  pythonVersion?: string | null
  pytestVersion?: string | null
  usable: boolean
  reason?: string | null
  checkedAt: string
}

export interface RuntimeReport {
  schemaVersion: number
  workspaceId: string
  componentId: string
  language: string
  configRoot: string
  envRoot: string
  state: RuntimeState
  selected?: RuntimeCandidate | null
  candidates: RuntimeCandidate[]
  requirement: string
  message?: string | null
  checkedAt: string
}

export interface RuntimeBootstrapOptions {
  indexUrl?: string | null
  offlineWheels?: string | null
  upgrade?: boolean
}

export type RuntimeJobState =
  | "queued"
  | "running"
  | "done"
  | "failed"
  | "canceled"
  | "timed-out"

export interface RuntimeBootstrapJob {
  schemaVersion: number
  id: string
  kind: string
  state: RuntimeJobState
  phase: string
  message: string
  percent?: number | null
  workspaceId: string
  componentId: string
  language: string
  logs: string[]
  report?: RuntimeReport | null
  error?: ScanJobError | null
  createdAt: string
  startedAt?: string | null
  finishedAt?: string | null
}

export type ResolveState = "resolved" | "failed"

export interface ResolveError {
  code: string
  message: string
  detail?: string | null
}

export interface MarkerInfo {
  name: string
  description: string
}

export interface InputFingerprint {
  path: string
  sha256?: string | null
}

export interface ProvenanceEntry {
  field: string
  source: string
  value: string
}

export interface ResolvedExecution {
  schemaVersion: number
  adapterVersion: string
  state: ResolveState
  workspaceId: string
  componentId: string
  scopeId: string
  runner: string
  scopeRoot: string
  cwd: string
  runtime?: RuntimeCandidate | null
  runtimeState?: RuntimeState | null
  rootdir?: string | null
  rootdirRelative?: string | null
  inipath?: string | null
  inipathRelative?: string | null
  testpathsNative: string[]
  testpaths: string[]
  addopts: string[]
  pythonFiles: string[]
  pythonClasses: string[]
  pythonFunctions: string[]
  markers: MarkerInfo[]
  plugins: string[]
  runnerArgs: string[]
  provenance: ProvenanceEntry[]
  inputs: InputFingerprint[]
  fingerprint: string
  stale: boolean
  staleReason?: string | null
  error?: ResolveError | null
  resolvedAt: string
}

export type RunState =
  | "queued"
  | "running"
  | "passed"
  | "failed"
  | "no-tests"
  | "canceled"
  | "timed-out"
  | "interrupted"
  | "error"

export type CaseState =
  | "passed"
  | "failed"
  | "skipped"
  | "xfailed"
  | "xpassed"
  | "error"
  | "unknown"

export type ResultSource = "pending" | "events" | "junit" | "none"

export interface RunCounts {
  total: number
  passed: number
  failed: number
  skipped: number
  xfailed: number
  xpassed: number
  errors: number
}

export interface RunOutputSection {
  title: string
  content: string
}

export interface RunCase {
  nodeid: string
  state: CaseState
  durationMs: number
  setupOutcome?: string | null
  callOutcome?: string | null
  teardownOutcome?: string | null
  message?: string | null
  stdout: string
  stderr: string
  sections: RunOutputSection[]
  resultKeys: string[]
  wasXfail: boolean
}

export interface RunAttachment {
  name: string
  size: number
  mime: string
}

export interface RunAttachmentContent {
  name: string
  size: number
  mime: string
  encoding: "utf8" | "base64" | "none" | string
  data?: string | null
  truncated: boolean
}

export interface RunRecord {
  schemaVersion: number
  id: string
  workspaceId: string
  componentId: string
  scopeId: string
  runner: string
  adapterVersion: string
  profile?: string | null
  targets: string[]
  markers?: string | null
  keyword?: string | null
  timeoutSecs?: number | null
  state: RunState
  exitCode?: number | null
  reason?: string | null
  command: string[]
  cwd: string
  runtime?: RuntimeCandidate | null
  configFingerprint?: string | null
  startedAt: string
  finishedAt?: string | null
  durationMs: number
  counts: RunCounts
  cases: RunCase[]
  attachments?: RunAttachment[]
  resultSource: ResultSource
  detailUnavailable: string[]
  logPath: string
  junitPath: string
  eventsPath: string
}

export interface RunSummary {
  schemaVersion: number
  id: string
  workspaceId: string
  componentId: string
  scopeId: string
  runner: string
  profile?: string | null
  targets: string[]
  markers?: string | null
  keyword?: string | null
  state: RunState
  exitCode?: number | null
  reason?: string | null
  startedAt: string
  finishedAt?: string | null
  durationMs: number
  counts: RunCounts
  resultSource: ResultSource
  detailUnavailable: string[]
  runtime?: RuntimeCandidate | null
}

export interface RunRequest {
  targets?: string[]
  markers?: string | null
  keyword?: string | null
  timeoutSecs?: number | null
  profile?: string | null
}

export type ScanJobState =
  | "queued"
  | "running"
  | "done"
  | "failed"
  | "canceled"
  | "timed-out"

export interface ScanJobError {
  code: string
  message: string
  detail?: string | null
}

export interface ScanJob {
  schemaVersion: number
  id: string
  kind: "add" | "rescan" | "init" | string
  state: ScanJobState
  phase: string
  message: string
  percent?: number | null
  path: string
  workspaceId?: string | null
  nestedPath?: string | null
  created?: boolean | null
  error?: ScanJobError | null
  createdAt: string
  startedAt?: string | null
  finishedAt?: string | null
}

export interface SemanticDiagnostic {
  uri: string
  line: number
  column: number
  severity: string
  code: string
  message: string
}

export interface SemanticSummary {
  schemaVersion: number
  workspaceId: string
  scopeId: string
  adapterVersion: string
  projectRoot: string
  casePaths: string[]
  dataRoot: string
  metaFile: string
  caseCount: number
  caseFileCount: number
  dataGroupCount: number
  dataRowCount: number
  pytestVersion?: string | null
  env?: string | null
  diagnostics: SemanticDiagnostic[]
  runtime?: RuntimeCandidate | null
  resolvedFingerprint?: string | null
  inputFiles: string[]
  inputFingerprint?: string | null
  analyzedAt: string
  durationMs: number
  stale: boolean
  staleReason?: string | null
}

export interface SemanticCaseFile {
  uri: string
  version: string
  inputs: string[]
  cases: Array<Record<string, unknown>>
  bindings?: unknown[]
}

export interface SemanticDataBinding {
  testFile: string
  className: string
  testName: string
  markerLine: number
  params: string[]
  fixtures: string[]
  unusedFields?: string[]
}

export interface SemanticDataIssue {
  code: string
  level: string
  message: string
  row?: number
}

export interface SemanticRows {
  columns: Array<{ name: string; type: string; secret: boolean }>
  rows: unknown[][]
  total: number
}

export interface SemanticDataGroup {
  id: string
  name: string
  source: { uri: string; format: string }
  columns: Array<{ name: string; type: string; secret: boolean }>
  rowCount: number
  labels: Record<string, string>
  desc: string
  form: string
  bindings: SemanticDataBinding[]
  issues?: SemanticDataIssue[]
  issuesReady?: boolean
  secretPaths?: string[]
}

export interface SemanticDataFile {
  uri: string
  version: string
  inputs: string[]
  groups: SemanticDataGroup[]
}

export interface SemanticAnalysis {
  schemaVersion: number
  generatedAt: string
  projectRoot: string
  paths: string[]
  dataRoot: string
  metaFile: string
  pytestVersion?: string | null
  env?: string | null
  providerVersions?: Record<string, number>
  caseFiles: SemanticCaseFile[]
  dataFiles: SemanticDataFile[]
  rows: Record<string, SemanticRows>
  diagnostics: SemanticDiagnostic[]
}

export interface SourceFile {
  path: string
  text: string
  version: string
  size: number
  eol: "lf" | "crlf" | "cr" | string
  bom: boolean
  writable: boolean
  readOnlyReason?: string | null
}

export interface SnapshotEntry {
  id: string
  savedAt: string
  size: number
}

export interface GitStatus {
  available: boolean
  root?: string | null
  reason?: string | null
  branch?: string
  head?: string
  headShort?: string
  upstream?: string | null
  ahead?: number
  behind?: number
  dirty?: boolean
  truncated?: boolean
  counts?: {
    staged: number
    modified: number
    untracked: number
    conflicted: number
  }
  files?: unknown[]
  generatedAt?: string
}

export interface GitDiff {
  available: boolean
  root?: string
  path?: string | null
  patch: string
  tracked?: boolean
  truncated?: boolean
  reason?: string | null
}

export interface DraftRecord {
  schemaVersion: number
  workspaceId: string
  scopeId: string
  path: string
  text: string
  baseVersion?: string | null
  updatedAt: string
}

export interface FileValidationDiagnostic {
  line: number
  column: number
  severity: string
  code: string
  message: string
}

export interface FileValidation {
  schemaVersion: number
  path: string
  kind: "python" | "yaml" | "json" | "text" | string
  version: string
  diagnostics: FileValidationDiagnostic[]
  checkedAt: string
}

export interface CaseTemplateField {
  name: string
  label: string
  help: string
  required: boolean
}

export interface CaseTemplate {
  id: string
  name: string
  description: string
  runner: string
  fields: CaseTemplateField[]
  targetPattern: string
  capabilities?: string[]
}

export interface CaseCreateOutcome {
  path: string
  testName: string
  title: string
  version: string
  dataPath?: string
  dataGroup?: string
}

export interface BuiltinCapabilities {
  runner: string
  markers: string[]
  yamlDataMarker: string
  yamlDataFormat: string
  placeholders: string[]
  rowOptions: string[]
  templates: string[]
  notes: string[]
  testPaths: string[]
  dataRoots: string[]
}

export interface FileChange {
  path: string
  action?: "create" | "replace"
  content: string
  expectedVersion?: string
}

export interface ApplyOptions {
  allowConfigEdits?: boolean
}

export interface AppliedChange {
  path: string
  action: string
  version: string
  size: number
  snapshot?: string
}

export interface ApplyOutcome {
  applied: AppliedChange[]
  totalBytes: number
}

export interface DataTemplate {
  id: string
  name: string
  description: string
  format: string
  fields: CaseTemplateField[]
  targetPattern: string
}

export interface DataCreateOutcome {
  path: string
  groupId: string
  group: string
  desc: string
  version: string
}

export class StructureError extends Error {
  readonly code: string
  readonly data?: unknown

  constructor(code: string, message: string, data?: unknown) {
    super(message)
    this.name = "StructureError"
    this.code = code
    this.data = data
  }
}

export function hasStructureChannel(): boolean {
  return isTauri()
}

async function call<T>(
  command: string,
  args?: Record<string, unknown>
): Promise<T> {
  if (!isTauri()) {
    throw new StructureError(
      "E_NO_PROVIDER",
      "当前为浏览器预览，没有宿主通道；请在 AutoTest 桌面窗口中使用工作区。"
    )
  }
  try {
    return args ? await invoke<T>(command, args) : await invoke<T>(command)
  } catch (raw) {
    if (raw && typeof raw === "object") {
      const failure = raw as { code?: unknown; message?: unknown; data?: unknown }
      throw new StructureError(
        typeof failure.code === "string" ? failure.code : "E_UNKNOWN",
        typeof failure.message === "string" ? failure.message : "工作区操作失败",
        failure.data
      )
    }
    throw new StructureError(
      "E_UNKNOWN",
      typeof raw === "string" ? raw : "工作区操作失败"
    )
  }
}

export function listWorkspaces(): Promise<WorkspaceList> {
  return call<WorkspaceList>("host_v5_workspace_list")
}

export function getWorkspace(id?: string | null): Promise<Workspace | null> {
  return call<Workspace | null>("host_v5_workspace_get", {
    id: id ?? null,
  })
}

export function addWorkspace(path: string): Promise<AddOutcome> {
  return call<AddOutcome>("host_v5_workspace_add", { path })
}

export function selectWorkspace(id: string): Promise<WorkspaceList> {
  return call<WorkspaceList>("host_v5_workspace_select", { id })
}

export function rescanWorkspace(id: string): Promise<Workspace> {
  return call<Workspace>("host_v5_workspace_rescan", { id })
}

export function removeWorkspace(id: string): Promise<RemoveOutcome> {
  return call<RemoveOutcome>("host_v5_workspace_remove", { id })
}

export function relocateWorkspace(
  id: string,
  path: string
): Promise<RelocateOutcome> {
  return call<RelocateOutcome>("host_v5_workspace_relocate", { id, path })
}

/**
 * Explicitly write one component's label correction to `autotest.toml`.
 * `remove` clears the component's role/sides override.
 */
export function setComponentOverride(
  id: string,
  path: string,
  role: Role | null,
  sides: Side[] | null,
  remove = false
): Promise<Workspace> {
  return call<Workspace>("host_v5_component_override_set", {
    id,
    path,
    role,
    sides,
    remove,
  })
}

export function resolveScope(
  id: string,
  scopeId: string
): Promise<ResolvedExecution> {
  return call<ResolvedExecution>("host_v5_scope_resolve", {
    id,
    scopeId,
  })
}

export function getResolved(
  id: string,
  scopeId: string
): Promise<ResolvedExecution | null> {
  return call<ResolvedExecution | null>("host_v5_scope_resolved", {
    id,
    scopeId,
  })
}

export function startRun(
  id: string,
  scopeId: string,
  request: RunRequest = {}
): Promise<RunRecord> {
  return call<RunRecord>("host_v5_run_start", {
    id,
    scopeId,
    targets: request.targets ?? [],
    markers: request.markers ?? null,
    keyword: request.keyword ?? null,
    timeoutSecs: request.timeoutSecs ?? null,
    profile: request.profile ?? null,
  })
}

export function cancelRun(
  workspaceId: string,
  scopeId: string,
  runId: string
): Promise<boolean> {
  return call<boolean>("host_v5_run_cancel", {
    id: workspaceId,
    scopeId,
    runId,
  })
}

export function getRun(
  id: string,
  scopeId: string,
  runId: string
): Promise<RunRecord | null> {
  return call<RunRecord | null>("host_v5_run_get", { id, scopeId, runId })
}

export function listRuns(
  id: string,
  scopeId: string,
  limit = 10
): Promise<RunSummary[]> {
  return call<RunSummary[]>("host_v5_run_list", { id, scopeId, limit })
}

export function listWorkspaceRuns(
  id: string,
  limit = 200
): Promise<RunSummary[]> {
  return call<RunSummary[]>("host_v5_run_index", { id, limit })
}

export function readRunLog(
  id: string,
  scopeId: string,
  runId: string
): Promise<string | null> {
  return call<string | null>("host_v5_run_log", { id, scopeId, runId })
}

export function getRunAttachment(
  workspaceId: string,
  scopeId: string,
  runId: string,
  name: string
): Promise<RunAttachmentContent> {
  return call<RunAttachmentContent>("host_v5_run_attachment", {
    id: workspaceId,
    scopeId,
    runId,
    name,
  })
}

export function detectRuntime(
  id: string,
  componentId: string,
  configRoot?: string | null
): Promise<RuntimeReport> {
  return call<RuntimeReport>("host_v5_runtime_detect", {
    id,
    componentId,
    configRoot: configRoot ?? null,
  })
}

export function selectRuntime(
  id: string,
  componentId: string,
  language: string,
  path: string | null,
  configRoot?: string | null
): Promise<RuntimeReport> {
  return call<RuntimeReport>("host_v5_runtime_select", {
    id,
    componentId,
    language,
    path,
    configRoot: configRoot ?? null,
  })
}

export function startRuntimeBootstrap(
  id: string,
  componentId: string,
  options: RuntimeBootstrapOptions = {},
  configRoot?: string | null
): Promise<RuntimeBootstrapJob> {
  return call<RuntimeBootstrapJob>("host_v5_runtime_bootstrap", {
    id,
    componentId,
    configRoot: configRoot ?? null,
    indexUrl: options.indexUrl ?? null,
    offlineWheels: options.offlineWheels ?? null,
    upgrade: options.upgrade ?? false,
  })
}

export function getRuntimeBootstrapJob(
  jobId: string
): Promise<RuntimeBootstrapJob | null> {
  return call<RuntimeBootstrapJob | null>("host_v5_runtime_bootstrap_status", {
    jobId,
  })
}

export function cancelRuntimeBootstrap(jobId: string): Promise<boolean> {
  return call<boolean>("host_v5_runtime_bootstrap_cancel", { jobId })
}

export function onRuntimeBootstrapEvent(
  event: "runtime.bootstrap.progress" | "runtime.bootstrap.done",
  listener: (job: RuntimeBootstrapJob) => void
): Promise<UnlistenFn> {
  if (!isTauri()) return Promise.resolve(() => {})
  return listen<RuntimeBootstrapJob>(event, (payload) => listener(payload.payload))
}

export function startAddWorkspaceJob(path: string): Promise<ScanJob> {
  return call<ScanJob>("host_v5_workspace_add_async", { path })
}

export function startProjectInitJob(
  request: ProjectInitRequest
): Promise<ScanJob> {
  return call<ScanJob>("host_v5_project_init", {
    parentDir: request.parentDir,
    name: request.name,
    template: request.template ?? null,
    python: request.python ?? null,
    gitInit: request.gitInit ?? false,
  })
}

export function startRescanWorkspaceJob(id: string): Promise<ScanJob> {
  return call<ScanJob>("host_v5_workspace_rescan_async", { id })
}

export function getScanJob(jobId: string): Promise<ScanJob | null> {
  return call<ScanJob | null>("host_v5_scan_status", { jobId })
}

export function cancelScanJob(jobId: string): Promise<boolean> {
  return call<boolean>("host_v5_scan_cancel", { jobId })
}

export function onScanJobEvent(
  event: "workspace.scan.progress" | "workspace.scan.done",
  listener: (job: ScanJob) => void
): Promise<UnlistenFn> {
  if (!isTauri()) return Promise.resolve(() => {})
  return listen<ScanJob>(event, (payload) => listener(payload.payload))
}

export function analyzeScopeSemantic(
  id: string,
  scopeId: string
): Promise<SemanticSummary> {
  return call<SemanticSummary>("host_v5_scope_analyze", { id, scopeId })
}

export function getScopeSemantic(
  id: string,
  scopeId: string
): Promise<SemanticSummary | null> {
  return call<SemanticSummary | null>("host_v5_scope_semantic", {
    id,
    scopeId,
  })
}

export function getScopeAnalysis(
  id: string,
  scopeId: string
): Promise<SemanticAnalysis | null> {
  return call<SemanticAnalysis | null>("host_v5_scope_analysis", {
    id,
    scopeId,
  })
}

export function readSourceFile(
  id: string,
  scopeId: string,
  path: string
): Promise<SourceFile> {
  return call<SourceFile>("host_v5_file_read", { id, scopeId, path })
}

export function writeSourceFile(
  id: string,
  scopeId: string,
  path: string,
  text: string,
  expectedVersion?: string
): Promise<SourceFile> {
  return call<SourceFile>("host_v5_file_write", {
    id,
    scopeId,
    path,
    text,
    expectedVersion,
  })
}

export function undoSourceFile(
  id: string,
  scopeId: string,
  path: string
): Promise<SourceFile> {
  return call<SourceFile>("host_v5_file_undo", { id, scopeId, path })
}

export function listSourceSnapshots(
  id: string,
  scopeId: string,
  path: string
): Promise<SnapshotEntry[]> {
  return call<SnapshotEntry[]>("host_v5_file_snapshots", {
    id,
    scopeId,
    path,
  })
}

export function restoreSourceSnapshot(
  id: string,
  scopeId: string,
  path: string,
  snapshotId: string
): Promise<SourceFile> {
  return call<SourceFile>("host_v5_file_restore_snapshot", {
    id,
    scopeId,
    path,
    snapshotId,
  })
}

export function validateSourceFile(
  id: string,
  scopeId: string,
  path: string,
  text?: string
): Promise<FileValidation> {
  return call<FileValidation>("host_v5_file_validate", {
    id,
    scopeId,
    path,
    text,
  })
}

export function validateSourceText(
  id: string,
  scopeId: string,
  path: string,
  text: string
): Promise<FileValidation> {
  return call<FileValidation>("host_v5_file_validate_text", {
    id,
    scopeId,
    path,
    text,
  })
}

export function applySourceChanges(
  id: string,
  scopeId: string,
  changes: FileChange[],
  options?: ApplyOptions
): Promise<ApplyOutcome> {
  return call<ApplyOutcome>("host_v5_file_apply", {
    id,
    scopeId,
    changes,
    options: options ?? {},
  })
}

export function getBuiltinCapabilities(
  id: string,
  scopeId: string
): Promise<BuiltinCapabilities> {
  return call<BuiltinCapabilities>("host_v5_builtin_capabilities", {
    id,
    scopeId,
  })
}

export function getCaseTemplates(
  id: string,
  scopeId: string
): Promise<CaseTemplate[]> {
  return call<CaseTemplate[]>("host_v5_case_templates", { id, scopeId })
}

export function createCase(
  id: string,
  scopeId: string,
  templateId: string,
  fields: Record<string, string>
): Promise<CaseCreateOutcome> {
  return call<CaseCreateOutcome>("host_v5_case_create", {
    id,
    scopeId,
    templateId,
    fields,
  })
}

export function getDataTemplates(
  id: string,
  scopeId: string
): Promise<DataTemplate[]> {
  return call<DataTemplate[]>("host_v5_data_templates", { id, scopeId })
}

export function createDataGroup(
  id: string,
  scopeId: string,
  templateId: string,
  fields: Record<string, string>
): Promise<DataCreateOutcome> {
  return call<DataCreateOutcome>("host_v5_data_create", {
    id,
    scopeId,
    templateId,
    fields,
  })
}

export function saveDraft(
  id: string,
  scopeId: string,
  path: string,
  text: string,
  baseVersion?: string
): Promise<DraftRecord> {
  return call<DraftRecord>("host_v5_draft_save", {
    id,
    scopeId,
    path,
    text,
    baseVersion,
  })
}

export function getDraft(
  id: string,
  scopeId: string,
  path: string
): Promise<DraftRecord | null> {
  return call<DraftRecord | null>("host_v5_draft_get", {
    id,
    scopeId,
    path,
  })
}

export function clearDraft(
  id: string,
  scopeId: string,
  path: string
): Promise<boolean> {
  return call<boolean>("host_v5_draft_clear", { id, scopeId, path })
}

export function getGitStatus(
  id: string,
  scopeId?: string
): Promise<GitStatus> {
  return call<GitStatus>("host_v5_git_status", { id, scopeId })
}

export function getGitDiff(
  id: string,
  scopeId: string,
  path: string
): Promise<GitDiff> {
  return call<GitDiff>("host_v5_git_diff", { id, scopeId, path })
}
