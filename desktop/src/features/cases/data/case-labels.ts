/** 用例管理页的全部展示文案与色调映射。集中一处，避免组件里散落中文字面量。 */

import type {
  CaseAsset,
  CaseQuickFilter,
  CaseState,
  CaseSuite,
  CaseTab,
  SkipKind,
  SortKey,
} from "../types"

export const SUITE_LABEL: Record<CaseSuite, string> = {
  api: "API",
  e2e: "E2E",
  unit: "单元",
}

export const ASSET_LABEL: Record<CaseAsset, string> = {
  business: "业务标签",
  sample: "示例",
  framework: "框架自测",
}

/** marker 的中文说明；未登记的自定义 marker 直接显示原名。 */
export const MARKER_LABEL: Record<string, string> = {
  api: "API",
  e2e: "E2E",
  network: "公网",
  smoke: "冒烟",
  regression: "回归",
  db: "数据库",
  env: "环境",
}

export const SKIP_KIND_LABEL: Record<SkipKind, string> = {
  browser: "浏览器不可用",
  "api-env": "API 环境未配置",
  network: "公网不可达",
  db: "数据库未配置",
  visual: "视觉栈未安装",
  env: "环境标记限制",
  other: "其他跳过",
}

export const STATE_LABEL: Record<CaseState, string> = {
  passed: "通过",
  failed: "失败",
  skipped: "跳过",
  error: "错误",
}

export const TAB_META: {
  key: CaseTab
  label: string
  hint: string
  tone?: "warn" | "bad"
}[] = [
  {
    key: "all",
    label: "全部",
    hint: "索引里的全部用例（461 个定义 / 539 个执行实例）",
  },
  {
    key: "business",
    label: "业务标签",
    hint: "有 allure feature/story 的用例；不等于已验证业务覆盖",
  },
  {
    key: "sample",
    label: "示例",
    hint: "e2e 示例/演示资产",
  },
  {
    key: "framework",
    label: "框架自测",
    hint: "unit + API Client 离线测试",
  },
]

/** 智能视图：与资产 tab 正交，计数可重叠。 */
export const QUICK_META: {
  key: CaseQuickFilter
  label: string
  hint: string
  tone?: "warn" | "bad"
}[] = [
  {
    key: "ready",
    label: "无跳过条件",
    hint: "未发现静态 skip，上次快照也没跳过；不代表目标环境一定能跑",
  },
  {
    key: "skipped",
    label: "跳过",
    hint: "静态 skipif 命中，或上次运行被跳过",
    tone: "warn",
  },
  {
    key: "unrun",
    label: "未运行",
    hint: "索引快照没有这条用例的结果；e2e 默认不执行",
  },
  {
    key: "failed",
    label: "失败",
    hint: "上次快照失败或报错",
    tone: "bad",
  },
  {
    key: "needsMeta",
    label: "待完善",
    hint: "没有 marker，也没有 allure feature/story",
  },
  {
    key: "attention",
    label: "需关注",
    hint: "跳过 + 失败 + 未运行",
    tone: "warn",
  },
]

export const SORT_LABEL: Record<SortKey, string> = {
  order: "文件顺序",
  title: "名称 A–Z",
  file: "文件:行",
  duration: "耗时从长到短",
  commit: "最近提交",
}

export const SORT_ORDER: SortKey[] = [
  "order",
  "title",
  "file",
  "duration",
  "commit",
]

export const BOUND_LABEL: Record<"any" | "bound" | "unbound", string> = {
  any: "全部",
  bound: "已绑定",
  unbound: "未绑定",
}

/** marker → 徽标色调（沿用主题里的语义色变量）。 */
export const MARKER_TONE: Record<string, string> = {
  smoke: "border-warning-border bg-warning-soft text-warning",
  regression: "border-info-border bg-info-soft text-info",
  api: "border-info-border bg-info-soft text-info",
  e2e: "border-violet-border bg-violet-soft text-violet",
  network: "border-info-border bg-info-soft text-info",
  db: "border-success-border bg-success-soft text-success",
  env: "border-warning-border bg-warning-soft text-warning",
}

export const DEFAULT_MARKER_TONE =
  "border-border bg-muted/50 text-muted-foreground"
