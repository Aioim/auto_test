import type { DataSort, DataTab, IssueCode } from "../types"

export const TABS: { key: DataTab; label: string; tone?: "bad" }[] = [
  { key: "all", label: "全部" },
  { key: "bound", label: "已绑定" },
  { key: "orphan", label: "未绑定" },
  { key: "issue", label: "有校验问题", tone: "bad" },
]

/** 状态筛选的文案：筛选弹层与已生效 chips 共用，避免两处各写一份。 */
export const TAB_LABEL: Record<DataTab, string> = {
  all: "全部",
  bound: "已绑定",
  orphan: "未绑定",
  issue: "有校验问题",
}

export const SORT_LABEL: Record<DataSort, string> = {
  file: "文件顺序",
  name: "名称 A–Z",
  rows: "参数条数",
  issues: "问题数",
  updated: "最近提交",
}

export const ISSUE_LABEL: Record<IssueCode, string> = {
  "yaml-syntax": "YAML 语法",
  "duplicate-key": "重复键",
  "empty-group": "空 group",
  "field-mismatch": "字段不一致",
  "param-mismatch": "参数不匹配",
  "plaintext-secret": "明文凭据",
  "missing-identity": "缺 desc/id",
  "unknown-group": "未知 group",
}
