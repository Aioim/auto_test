/**
 * AI 面板的内容。
 *
 * 回答里的每个数字都来自索引统计（CaseAiFacts），不再是写死的演示值；
 * 面板只解释"索引里发生了什么"，不虚构执行结果。
 */

import { SKIP_KIND_LABEL } from "./case-labels"
import type { AiMessage, CaseIndexMeta, CaseItem } from "../types"

export interface CaseAiFacts {
  total: number
  files: number
  ready: number
  skipped: number
  failed: number
  noMeta: number
  bound: number
  env: string
  generatedAt: string
  command: string
  skipKinds: { label: string; count: number }[]
  skipSamples: { caseId: string; name: string; meta: string }[]
  noMetaSamples: { caseId: string; name: string; meta: string }[]
  markerCount: number
}

export const AI_PROMPTS = [
  "哪些用例会被跳过",
  "待完善是什么意思",
  "怎么重跑失败的用例",
]

function refsOf(
  items: CaseItem[],
  limit: number
): { caseId: string; name: string; meta: string }[] {
  return items.slice(0, limit).map((item) => ({
    caseId: item.id,
    name: item.displayTitle,
    meta: `${item.file.split("/").pop()}:${item.line}`,
  }))
}

export function buildFacts(items: CaseItem[], meta: CaseIndexMeta): CaseAiFacts {
  const skipped = items.filter((item) => item.skipInfo)
  const noMeta = items.filter(
    (item) => !item.markers.length && !item.feature && !item.story
  )
  const kinds = new Map<string, number>()
  for (const item of skipped) {
    const label = item.skipInfo ? SKIP_KIND_LABEL[item.skipInfo.kind] : "其他"
    kinds.set(label, (kinds.get(label) ?? 0) + 1)
  }

  return {
    total: items.length,
    files: new Set(items.map((item) => item.file)).size,
    ready: items.filter((item) => !item.skipInfo).length,
    skipped: skipped.length,
    failed: items.filter(
      (item) => item.lastRun?.state === "failed" || item.lastRun?.state === "error"
    ).length,
    noMeta: noMeta.length,
    bound: items.filter((item) => item.data).length,
    env: meta.env,
    generatedAt: meta.generatedAt,
    command: meta.command,
    skipKinds: [...kinds]
      .sort(([, left], [, right]) => right - left)
      .map(([label, count]) => ({ label, count })),
    skipSamples: refsOf(skipped, 2),
    noMetaSamples: refsOf(noMeta, 2),
    markerCount: new Set(items.flatMap((item) => item.markers)).size,
  }
}

export function createSeedMessages(facts: CaseAiFacts): AiMessage[] {
  return [
    {
      id: 1,
      role: "ai",
      paragraphs: [
        [
          "已索引 ",
          { strong: String(facts.total) },
          " 个执行实例（",
          { strong: String(facts.files) },
          " 个文件）：无跳过条件 ",
          { strong: String(facts.ready) },
          "、跳过 ",
          { strong: String(facts.skipped) },
          "、待完善 ",
          { strong: String(facts.noMeta) },
          "。可以问我跳过原因、元数据缺口，或要一条能直接粘到终端的命令。",
        ],
      ],
      source: `实时数据 · ${facts.env} · ${facts.generatedAt}`,
    },
    {
      id: 2,
      role: "me",
      text: "哪些用例会被跳过？",
    },
    {
      id: 3,
      role: "ai",
      paragraphs: [
        [
          "会跳过 ",
          { strong: String(facts.skipped) },
          " 条：",
          ...(facts.skipKinds.length
            ? facts.skipKinds.map((entry) => ({
                code: `${entry.label} ${entry.count}`,
              }))
            : [{ strong: "当前没有跳过用例" }]),
          "。跳过判定来自收集期的 skipif 与最近一次运行结果，不是估算。",
        ],
      ],
      refs: facts.skipSamples,
      actions: [{ id: "open-source", label: "打开其中一条" }],
      source: "pytest skipif / junit 结果",
    },
  ]
}

interface AnswerInput {
  prompt: string
  contextLabel: string
  id: number
  facts: CaseAiFacts
}

export function createAnswer({
  prompt,
  contextLabel,
  id,
  facts,
}: AnswerInput): AiMessage {
  const query = prompt.toLowerCase()
  const source = `实时数据 · ${facts.env} · ${facts.generatedAt} · 上下文：${contextLabel}`

  if (/跳过|skip/.test(query)) {
    return {
      id,
      role: "ai",
      paragraphs: [
        [
          "共 ",
          { strong: String(facts.skipped) },
          " 条会跳过",
          ...(facts.skipKinds.length
            ? [
                "：",
                ...facts.skipKinds.flatMap((entry) => [
                  { code: `${entry.label}` },
                  ` ${entry.count} 条　`,
                ]),
              ]
            : "。"),
        ],
        [
          "静态 skipif 是「收集期就能判定」的条件；运行期跳过（fixture 里 pytest.skip）只能从运行结果看到，两者这里合并展示。",
        ],
      ],
      refs: facts.skipSamples,
      actions: [{ id: "open-source", label: "打开其中一条" }],
      source,
    }
  }

  if (/元数据|marker|标记|-m|待完善/.test(query)) {
    return {
      id,
      role: "ai",
      paragraphs: [
        [
          { strong: String(facts.noMeta) },
          " 条用例没有任何 marker，也没有 allure 的 feature/story。后果是 ",
          { code: "-m smoke" },
          " 之类只能选中 ",
          { strong: String(facts.total - facts.noMeta) },
          " 条有标记的用例，报告里也只剩函数名。",
        ],
        [
          "索引里实际出现的 marker 只有 ",
          { strong: String(facts.markerCount) },
          " 种；建议先给 unit 套件补 ",
          { code: "smoke" },
          " / ",
          { code: "db" },
          " 这类分类标记。",
        ],
      ],
      refs: facts.noMetaSamples,
      source,
    }
  }

  if (/失败|重跑|fail|--lf|error/.test(query)) {
    return {
      id,
      role: "ai",
      paragraphs: [
        [
          "最近一次运行有 ",
          { strong: String(facts.failed) },
          " 条失败/错误",
          facts.failed ? "。" : "（当前数据里是干净的）。",
          "失败用例可以用 ",
          { code: "--lf" },
          " 只重跑上次失败的，比整目录重跑快很多。",
        ],
      ],
      actions: [
        {
          id: "copy-command",
          label: "复制 --lf 命令",
          payload: "cd engine\n.venv\\Scripts\\python -m pytest --lf",
        },
      ],
      source,
    }
  }

  if (/数据|yaml|绑定/.test(query)) {
    return {
      id,
      role: "ai",
      paragraphs: [
        [
          "有 ",
          { strong: String(facts.bound) },
          " 条用例通过 ",
          { code: "yaml_data" },
          " 绑定到 YAML 数据组；其余用例的数据写在代码里。绑定关系可以在详情页「数据」里一键跳到测试数据页。",
        ],
      ],
      source,
    }
  }

  return {
    id,
    role: "ai",
    paragraphs: [
      [
        "我基于当前实时数据回答（",
        { strong: String(facts.total) },
        " 个执行实例 / ",
        { strong: String(facts.files) },
        " 个文件），当前上下文是 ",
        { strong: contextLabel },
        "。",
      ],
      ["可以问：哪些会跳过、为什么没有 marker、怎么重跑失败的用例、数据绑定在哪。"],
    ],
    source,
  }
}
