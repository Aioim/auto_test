import {
  Loader2Icon,
  PencilIcon,
  PlusIcon,
  RefreshCwIcon,
  SparklesIcon,
  Trash2Icon,
  TriangleAlertIcon,
} from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { cn } from "cn"

import {
  PATH_KIND_DESCRIPTION,
  PATH_KIND_LABEL,
  primaryDetectionTags,
} from "../types"
import type {
  DetectionTag,
  PathInspection,
  PathKind,
  ProjectPath,
} from "../types"
import { PathKindIcon } from "./kind-icon"

export type PathListProps = {
  kind: PathKind
  paths: ProjectPath[]
  /** 该类型全部路径数；筛选时用于显示“显示 x / 总数”。 */
  totalCount?: number
  /** 是否处于搜索 / 状态筛选。 */
  filtering?: boolean
  inspections: Readonly<Record<string, PathInspection>>
  /** 正在扫描的 pathId。 */
  inspecting: readonly string[]
  /** 桌面端才有文件系统访问权限；浏览器预览显示降级文案。 */
  detectionAvailable: boolean
  onAdd: () => void
  onEdit: (path: ProjectPath) => void
  onDelete: (path: ProjectPath) => void
  onToggle: (path: ProjectPath) => void
  onInspect: (path: ProjectPath) => void
}

function tagTitle(tag: DetectionTag): string {
  const lines = [`${tag.label}：命中 ${tag.fileCount} 个文件`]
  if (tag.evidence.length > 0) {
    lines.push("证据：", ...tag.evidence)
  }
  return lines.join("\n")
}

function inspectionTitle(inspection: PathInspection): string {
  const lines = [`检测时间：${new Date(inspection.checkedAt).toLocaleString()}`]
  if (inspection.resolvedPath) lines.push(`扫描目录：${inspection.resolvedPath}`)
  if (inspection.warnings.length > 0) lines.push(...inspection.warnings)
  return lines.join("\n")
}

function DetectionTags({ tags }: { tags: DetectionTag[] }) {
  return (
    <>
      {tags.map((tag) => (
        <Badge
          key={tag.id}
          variant="outline"
          className="pc-detect-tag"
          title={tagTitle(tag)}
        >
          {tag.label}
          {tag.fileCount > 1 ? (
            <span className="pc-detect-count">{tag.fileCount}</span>
          ) : null}
        </Badge>
      ))}
    </>
  )
}

/**
 * 单一类型（代码 / 数据 / 用例）的路径分区。
 *
 * 列表行承担展示、开关与自动识别结果；编辑、删除、重新检测各自是独立按钮，
 * 避免整行可点导致误触。识别结果来自桌面端扫描，不落库。
 */
export function PathList({
  kind,
  paths,
  totalCount,
  filtering = false,
  inspections,
  inspecting,
  detectionAvailable,
  onAdd,
  onEdit,
  onDelete,
  onToggle,
  onInspect,
}: PathListProps) {
  const label = PATH_KIND_LABEL[kind]
  const enabledCount = paths.filter((path) => path.enabled).length

  return (
    <section className="pc-section" aria-label={label}>
      <header className="pc-section-head">
        <span className="pc-section-icon" data-kind={kind}>
          <PathKindIcon kind={kind} className="size-4" />
        </span>
        <div className="pc-section-copy">
          <div className="pc-section-title">
            <h3>{label}</h3>
            <span className="pc-section-count">
              {filtering
                ? `显示 ${paths.length}/${totalCount ?? paths.length}`
                : `${enabledCount}/${paths.length} 启用`}
            </span>
          </div>
          <p>{PATH_KIND_DESCRIPTION[kind]}</p>
        </div>
        <Button
          type="button"
          variant="outline"
          size="xs"
          onClick={onAdd}
          className="pc-section-add"
        >
          <PlusIcon data-icon="inline-start" aria-hidden="true" />
          新增
        </Button>
      </header>

      {paths.length > 0 ? (
        <ul className="pc-path-list">
          {paths.map((path) => {
            const inspection = inspections[path.id] ?? null
            const detecting = inspecting.includes(path.id)
            const tags = primaryDetectionTags(kind, inspection)
            const status = inspection?.status ?? null

            return (
              <li
                key={path.id}
                className={cn("pc-path-row", !path.enabled && "is-disabled")}
                data-path-id={path.id}
              >
                <button
                  type="button"
                  role="switch"
                  aria-checked={path.enabled}
                  aria-label={`${path.enabled ? "停用" : "启用"} ${path.name}`}
                  title={`${path.enabled ? "停用" : "启用"} ${path.name}`}
                  className={cn("pc-switch", path.enabled && "is-on")}
                  onClick={() => onToggle(path)}
                >
                  <span className="pc-switch-thumb" aria-hidden="true" />
                </button>

                <div className="pc-path-main">
                  <div className="pc-path-heading">
                    <span className="pc-path-name">{path.name}</span>
                    {path.enabled ? null : (
                      <Badge variant="secondary" className="pc-path-badge">
                        已停用
                      </Badge>
                    )}
                  </div>
                  <code className="pc-path-value">{path.path}</code>
                  {path.basePath ? (
                    <span className="pc-path-base" title="相对路径的解析基准">
                      基准：{path.basePath}
                    </span>
                  ) : null}

                  <div
                    className="pc-path-detection"
                    data-status={detecting ? "pending" : (status ?? "idle")}
                    title={inspection ? inspectionTitle(inspection) : undefined}
                  >
                    {detecting ? (
                      <span className="pc-detect-pending">
                        <Loader2Icon className="pc-spin" aria-hidden="true" />
                        正在扫描目录…
                      </span>
                    ) : inspection ? (
                      status === "ok" && tags.length > 0 ? (
                        <>
                          <SparklesIcon
                            className="pc-detect-icon"
                            aria-hidden="true"
                          />
                          <DetectionTags tags={tags} />
                          {inspection.truncated ? (
                            <span className="pc-detect-note">结果已截断</span>
                          ) : null}
                        </>
                      ) : status === "error" ? (
                        <span className="pc-detect-error">
                          <TriangleAlertIcon aria-hidden="true" />
                          {inspection.message}
                        </span>
                      ) : (
                        <span className="pc-detect-warning">
                          <TriangleAlertIcon aria-hidden="true" />
                          {inspection.message}
                        </span>
                      )
                    ) : !path.enabled ? (
                      <span className="pc-detect-idle">
                        <SparklesIcon aria-hidden="true" />
                        已停用，不参与自动识别
                      </span>
                    ) : detectionAvailable ? (
                      <span className="pc-detect-idle">
                        <SparklesIcon aria-hidden="true" />
                        等待自动检测
                      </span>
                    ) : (
                      <span className="pc-detect-idle">
                        <SparklesIcon aria-hidden="true" />
                        自动检测需在桌面端运行
                      </span>
                    )}
                  </div>

                  {status === "ok" && inspection?.warnings.length ? (
                    <p className="pc-path-desc">{inspection.warnings[0]}</p>
                  ) : null}
                  {path.description ? (
                    <p className="pc-path-desc">{path.description}</p>
                  ) : null}
                </div>

                <div className="pc-path-actions">
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-xs"
                    disabled={!detectionAvailable || detecting}
                    aria-label={`重新检测 ${path.name}`}
                    title={
                      detectionAvailable
                        ? `重新检测 ${path.name}`
                        : "自动检测需在桌面端运行"
                    }
                    onClick={() => onInspect(path)}
                  >
                    <RefreshCwIcon
                      className={cn(detecting && "pc-spin")}
                      aria-hidden="true"
                    />
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-xs"
                    aria-label={`编辑 ${path.name}`}
                    title={`编辑 ${path.name}`}
                    onClick={() => onEdit(path)}
                  >
                    <PencilIcon aria-hidden="true" />
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-xs"
                    className="pc-danger-action"
                    aria-label={`删除 ${path.name}`}
                    title={`删除 ${path.name}`}
                    onClick={() => onDelete(path)}
                  >
                    <Trash2Icon aria-hidden="true" />
                  </Button>
                </div>
              </li>
            )
          })}
        </ul>
      ) : (
        <div className="pc-path-empty">
          <p>
            {filtering ? `没有匹配的${label}。` : `还没有${label}。`}
          </p>
          {filtering ? null : (
            <button type="button" className="pc-link-button" onClick={onAdd}>
              添加第一条{label}
            </button>
          )}
        </div>
      )}
    </section>
  )
}
