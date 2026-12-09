/**
 * 项目路径配置的公开类型入口。
 *
 * 实际规则与常量在 `lib/project-path-rules.ts`：那一层不依赖 React，
 * 方便单测；页面、仓库层统一从这里取类型，避免两套定义漂移。
 */

export type {
  DetectionTag,
  DocumentLoadResult,
  FieldErrors,
  InspectionStatus,
  PathFilterOptions,
  PathInspection,
  PathKind,
  PathStatusFilter,
  Project,
  ProjectConfigDocument,
  ProjectDraft,
  ProjectInput,
  ProjectPath,
  ProjectPathDraft,
  ProjectPathInput,
  ValidationResult,
} from "./lib/project-path-rules"

export {
  DESCRIPTION_MAX,
  INSPECTION_STATUSES,
  MAX_DETECTION_TAGS,
  MAX_EVIDENCE_ITEMS,
  MAX_INSPECTION_WARNINGS,
  MAX_PATHS_PER_KIND,
  MAX_PROJECTS,
  PATH_KINDS,
  PATH_KIND_DESCRIPTION,
  PATH_KIND_LABEL,
  PATH_NAME_MAX,
  PATH_STATUS_FILTERS,
  PATH_STATUS_FILTER_LABEL,
  PATH_VALUE_MAX,
  PROJECT_CONFIG_SCHEMA_VERSION,
  PROJECT_NAME_MAX,
  PROJECT_ROOT_MAX,
  filterProjectPaths,
  isAbsolutePathValue,
  isInspectionStatus,
  isPathKind,
  normalizeInspection,
  normalizePathValue,
  normalizeProjectRootValue,
  pathIdentity,
  pathValueError,
  primaryDetectionTags,
  resolvePathIdentity,
  sanitizeDocument,
  validatePathInput,
  validateProjectInput,
} from "./lib/project-path-rules"
