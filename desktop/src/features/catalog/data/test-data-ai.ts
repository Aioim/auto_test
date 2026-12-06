import type {
  DataAiActionId,
  DataAiMessage,
  DataSourceFilter,
} from "../types"
import { SOURCE_LABEL } from "./data-sources"

export interface DataAiSummary {
  groups: number
  rows: number
  bound: number
  orphan: number
  issueGroups: number
  prodGroups: number
  orphanIds: string[]
  prodIds: string[]
}

export const DATA_AI_PROMPTS = [
  "哪些数据组没有测试引用？",
  "为什么要区分数据来源？",
  "登录相关数据有什么问题？",
]

const FIX_TEXT = `1. 给 login/login_cases.yaml#valid_login 补 @pytest.mark.yaml_data(file="login/login_cases.yaml", group="valid_login")
2. 把 password 改成 secret 引用
3. 补 desc / id，让 pytest case id 可读`

const YAML_TEXT = `valid_login:
  id: "happy_path"
  username: "alice"
  password: "••••••"
  expected: 200`

export const AI_COPY_TEXT: Record<DataAiActionId, string> = {
  "copy-fix": FIX_TEXT,
  "open-bindings": "",
  "copy-yaml": YAML_TEXT,
}

export const AI_COPY_MESSAGE: Record<DataAiActionId, string> = {
  "copy-fix": "已复制补齐建议",
  "open-bindings": "",
  "copy-yaml": "已复制脱敏后的 YAML 片段",
}

export function createDataAiSeed(summary: DataAiSummary): DataAiMessage[] {
  return [
    {
      id: 1,
      role: "ai",
      paragraphs: [
        [
          "已索引 ",
          { strong: String(summary.groups) },
          " 个数据组 / ",
          { strong: String(summary.rows) },
          " 条参数行：",
          { strong: String(summary.bound) },
          " 个已绑定测试，",
          { strong: String(summary.orphan) },
          " 个未绑定，",
          { strong: String(summary.issueGroups) },
          " 个有校验告警。可以问数据来源、未绑定数据、凭据脱敏或 pytest 引用方式。",
        ],
      ],
    },
    {
      id: 2,
      role: "me",
      text: "哪些数据组没有测试引用？",
    },
    {
      id: 3,
      role: "ai",
      paragraphs: [
        [
          "有 ",
          { strong: String(summary.orphan) },
          " 个 group 没有任何 ",
          { code: "@pytest.mark.yaml_data" },
          " 引用：",
        ],
      ],
      refs: summary.orphanIds.slice(0, 3).map((id) => ({
        name: id,
        meta: "未绑定",
      })),
      tail: [
        [
          "未绑定数据不会被执行，也不会被失败发现；要么补测试，要么归档删除。",
        ],
      ],
      actions: [
        { id: "open-bindings", label: "查看引用关系" },
        { id: "copy-fix", label: "复制补齐建议" },
      ],
      source: "test_data/test_cases/*.yaml · tests/**/test_*.py",
    },
  ]
}

export function createDataAiAnswer(
  prompt: string,
  summary: DataAiSummary,
  contextLabel: string,
  env: DataSourceFilter
): DataAiMessage {
  const q = prompt.toLowerCase()
  const source = `YAML 索引 · ${SOURCE_LABEL[env]} · 上下文：${contextLabel}`

  if (q.includes("未绑定") || q.includes("引用") || q.includes("孤儿")) {
    return {
      id: Date.now(),
      role: "ai",
      paragraphs: [
        [
          "共 ",
          { strong: String(summary.orphan) },
          " 个未绑定 group：",
          summary.orphanIds.join("、"),
          "。",
        ],
        ["已绑定的是 api_user_cases.yaml 的 create_user / get_user / update_user。"],
      ],
      actions: [
        { id: "open-bindings", label: "查看引用关系" },
        { id: "copy-fix", label: "复制补齐建议" },
      ],
      source,
    }
  }

  if (q.includes("来源") || q.includes("环境") || q.includes("生产")) {
    return {
      id: Date.now(),
      role: "ai",
      paragraphs: [
        [
          "数据来源保留多环境，是因为数据初始来源不同：",
          { strong: "beta / alpha" },
          " 可写，适合造数；",
          { strong: "prod" },
          " 只读，且有 ",
          { strong: String(summary.prodGroups) },
          " 个 group 需要读生产真实数据（",
          summary.prodIds.join("、"),
          "）。",
        ],
        [
          "prod 在 ",
          { code: "engine/environments/prod.yaml" },
          " 里禁止 UI 自动化，所以这些 group 只能走接口读取，页面也会默认遮住凭据。",
        ],
      ],
      source,
    }
  }

  if (q.includes("登录") || q.includes("凭据") || q.includes("脱敏")) {
    return {
      id: Date.now(),
      role: "ai",
      paragraphs: [
        [
          { code: "login/login_cases.yaml" },
          " 与 ",
          { code: "test_cases.yaml" },
          " 里 password 是明文（演示值），而且没有 desc / id；页面把它们标成「明文凭据」与「缺 desc/id」两个告警。",
        ],
        ["建议改成 secret 引用，并在引用测试后补 desc，让 pytest case id 可读。"],
      ],
      actions: [
        { id: "copy-yaml", label: "复制脱敏片段" },
        { id: "copy-fix", label: "复制补齐建议" },
      ],
      source,
    }
  }

  return {
    id: Date.now(),
    role: "ai",
    paragraphs: [
      [
        "我基于 ",
        { code: "test_data/test_cases/*.yaml" },
        " 与 ",
        { code: "tests/**/test_*.py" },
        " 的本地索引回答，当前上下文是 ",
        { strong: contextLabel },
        "。",
      ],
      ["可以问：未绑定数据、数据来源、字段契约、凭据脱敏、pytest 引用方式。"],
    ],
    source,
  }
}
