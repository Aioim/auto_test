import type { ElementType } from "react"
import {
  Code2Icon,
  DatabaseIcon,
  FlaskConicalIcon,
} from "lucide-react"

import type { PathKind } from "../types"

/** 三种路径类型的图标；列表与统计卡共用。 */
const PATH_KIND_ICON: Record<PathKind, ElementType> = {
  code: Code2Icon,
  testData: DatabaseIcon,
  testCase: FlaskConicalIcon,
}

export function PathKindIcon({
  kind,
  className,
}: {
  kind: PathKind
  className?: string
}) {
  const Icon = PATH_KIND_ICON[kind]
  return <Icon className={className} aria-hidden="true" />
}
