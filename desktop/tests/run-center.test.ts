/**
 * 运行中心纯逻辑单测（筛选、分页、格式化、重跑命令）。
 *
 * 运行：`npm run test:runs`（Node 24 原生类型剥离，不启动 React / 浏览器 / Tauri）。
 * 数据是手写的最小 fixture，不依赖 `data/run-index.ts` 的生成内容。
 */

import assert from "node:assert/strict"
import test from "node:test"

import {
  CASE_PAGE_SIZE,
  caseTabCounts,
  filterCases,
  filterRuns,
  pageCount,
  pageSlice,
  rangeText,
  runTabCounts,
  sortRuns,
} from "../src/features/runs/lib/run-filters.ts"
import {
  formatBytes,
  formatDuration,
  formatPassRate,
  formatRunTime,
  rerunCommand,
  runSummaryLine,
  skipGroups,
  skipReason,
  slowestCases,
  countSteps,
} from "../src/features/runs/lib/run-format.ts"
import type { Run, RunCase, RunStep } from "../src/features/runs/types.ts"

function makeCase(overrides: Partial<RunCase> & { id: string }): RunCase {
  return {
    id: overrides.id,
    name: overrides.name ?? overrides.id,
    title: overrides.title ?? overrides.id,
    fullName: overrides.fullName ?? overrides.id,
    file: overrides.file ?? "tests/unit/test_demo.py",
    suite: overrides.suite ?? "test_demo",
    parentSuite: overrides.parentSuite ?? null,
    subSuite: overrides.subSuite ?? null,
    status: overrides.status ?? "passed",
    severity: overrides.severity ?? null,
    owner: overrides.owner ?? null,
    epic: overrides.epic ?? null,
    description: overrides.description ?? null,
    durationMs: overrides.durationMs ?? 1,
    startedAt: overrides.startedAt ?? "2026-12-06T19:16:48+08:00",
    message: overrides.message ?? null,
    messageTruncated: overrides.messageTruncated ?? false,
    trace: overrides.trace ?? null,
    traceTruncated: overrides.traceTruncated ?? false,
    stdout: overrides.stdout ?? null,
    stdoutTruncated: overrides.stdoutTruncated ?? false,
    attachments: overrides.attachments ?? [],
    steps: overrides.steps ?? [],
    fixtures: overrides.fixtures ?? [],
    params: overrides.params ?? [],
    links: overrides.links ?? [],
    tags: overrides.tags ?? [],
    feature: overrides.feature ?? null,
    story: overrides.story ?? null,
    layer: overrides.layer ?? null,
  }
}

function makeRun(overrides: Partial<Run> = {}): Run {
  return {
    id: overrides.id ?? "run-a",
    index: overrides.index ?? 1,
    label: overrides.label ?? "tests/unit",
    status: overrides.status ?? "passed",
    startedAt: overrides.startedAt ?? "2026-12-06T19:16:48+08:00",
    finishedAt: overrides.finishedAt ?? "2026-12-06T19:17:06+08:00",
    durationMs: overrides.durationMs ?? 18_564,
    env: overrides.env ?? null,
    command: overrides.command ?? null,
    git: overrides.git ?? null,
    passRate: overrides.passRate ?? 100,
    counts:
      overrides.counts ?? { total: 3, passed: 3, failed: 0, skipped: 0, unknown: 0 },
    suites: overrides.suites ?? [],
    cases: overrides.cases ?? [],
    artifacts: overrides.artifacts ?? { text: 2, image: 0, other: 0, bytes: 100 },
    source: overrides.source ?? {
      kind: "allure",
      dir: "engine/output/allure-results",
      resultFiles: 3,
    },
  }
}

const PASSED = makeCase({ id: "tests/unit/test_demo.py::test_ok", durationMs: 20 })
const FAILED = makeCase({
  id: "tests/unit/test_demo.py::test_bad",
  name: "失败用例",
  status: "failed",
  durationMs: 300,
  message: "AssertionError: boom",
})
const SKIPPED = makeCase({
  id: "tests/api/test_example.py::test_skip",
  name: "未配置 API",
  file: "tests/api/test_example.py",
  suite: "test_example",
  status: "skipped",
  durationMs: 0,
  message: "Skipped: 未配置真实 API 环境",
})

test("运行筛选按状态、搜索与排序工作", () => {
  const runs = [
    makeRun({ id: "old", startedAt: "2026-12-06T10:00:00+08:00", durationMs: 100 }),
    makeRun({
      id: "new",
      startedAt: "2026-12-07T10:00:00+08:00",
      status: "failed",
      durationMs: 900,
      counts: { total: 3, passed: 2, failed: 1, skipped: 0, unknown: 0 },
    }),
  ]

  assert.deepEqual(runTabCounts(runs), { all: 2, passed: 1, failed: 1, running: 0 })
  assert.equal(filterRuns(runs, { tab: "failed", q: "", sort: "recent" }).length, 1)
  assert.equal(filterRuns(runs, { tab: "all", q: "new", sort: "recent" })[0].id, "new")
  assert.equal(filterRuns(runs, { tab: "all", q: "", sort: "duration" })[0].id, "new")
  assert.deepEqual(
    sortRuns(runs, "recent").map((run) => run.id),
    ["new", "old"]
  )
})

test("用例筛选按状态与套件过滤，并在页内切片", () => {
  const cases = [PASSED, FAILED, SKIPPED]
  const counts = caseTabCounts(cases)
  assert.deepEqual(counts, { all: 3, passed: 1, failed: 1, skipped: 1 })

  const failed = filterCases(cases, {
    q: "",
    tab: "failed",
    suite: null,
    sort: "slowest",
  })
  assert.deepEqual(failed.map((item) => item.id), [FAILED.id])

  const suite = filterCases(cases, {
    q: "",
    tab: "all",
    suite: "test_example",
    sort: "default",
  })
  assert.deepEqual(suite.map((item) => item.id), [SKIPPED.id])

  assert.equal(pageCount(0), 1)
  assert.equal(pageCount(41), 2)
  assert.equal(pageSlice(cases, 0, 2).length, 2)
  assert.equal(pageSlice(cases, 5, 2).length, 0)
  assert.equal(rangeText(0, 0), "0 / 0")
  assert.equal(rangeText(0, 10), "1–10 / 10")
  assert.equal(CASE_PAGE_SIZE, 40)
})

test("时长 / 字节 / 时间格式化", () => {
  assert.equal(formatDuration(0), "0ms")
  assert.equal(formatDuration(820), "820ms")
  assert.equal(formatDuration(1400), "1.4s")
  assert.equal(formatDuration(65_000), "1m 05s")
  assert.equal(formatDuration(3_600_000), "1h 00m")
  assert.equal(formatDuration(null), "—")

  assert.equal(formatBytes(0), "0 B")
  assert.equal(formatBytes(1024), "1.0 KB")
  assert.equal(formatBytes(1024 * 1024 * 2), "2.0 MB")

  const now = new Date("2026-12-08T12:00:00+08:00")
  assert.equal(formatRunTime("2026-12-08T09:30:00+08:00", now), "今天 09:30")
  assert.equal(formatRunTime("2026-12-07T09:30:00+08:00", now), "昨天 09:30")
  assert.equal(formatRunTime("2026-12-06T19:16:00+08:00", now), "12-06 19:16")
})

test("通过率保留 2 位小数", () => {
  assert.equal(formatPassRate(66.66666666666667), "66.67")
  assert.equal(formatPassRate(33.33333333333333), "33.33")
  assert.equal(formatPassRate(85.71428571428571), "85.71")
  assert.equal(formatPassRate(100), "100.00")
  assert.equal(formatPassRate(0), "0.00")
  assert.equal(formatPassRate(null), "0.00")
  assert.equal(formatPassRate(Number.NaN), "0.00")
})

test("跳过原因分组与慢用例排序", () => {
  const run = makeRun({
    counts: { total: 3, passed: 1, failed: 0, skipped: 2, unknown: 0 },
    cases: [
      PASSED,
      SKIPPED,
      makeCase({
        id: "tests/api/test_example.py::test_skip_2",
        status: "skipped",
        message: "Skipped: 未配置真实 API 环境",
        durationMs: 0,
      }),
    ],
  })
  assert.equal(skipReason("Skipped: 未配置 API"), "未配置 API")
  assert.deepEqual(skipGroups(run), [{ message: "未配置真实 API 环境", count: 2 }])
  assert.deepEqual(slowestCases(run, 1).map((item) => item.id), [PASSED.id])
  assert.equal(runSummaryLine(run), "1/3 通过 · 18.6s")
})

test("重跑命令直接使用账本记录的 argv", () => {
  const recorded = "E:\\Code\\auto_test\\.venv\\Scripts\\python.exe -m pytest tests/unit"
  const run = makeRun({ cases: [PASSED, SKIPPED], command: recorded })
  assert.equal(rerunCommand(run), recorded)
})

test("没有记录命令时返回空串，页面显示未记录", () => {
  const run = makeRun({ cases: [PASSED], command: null })
  assert.equal(rerunCommand(run), "")
})

test("步骤计数包含嵌套步骤", () => {
  const step = (name: string, steps: RunStep[] = []): RunStep => ({
    name,
    status: "passed",
    startedAt: "2026-12-06T19:16:48+08:00",
    durationMs: 1,
    message: null,
    parameters: [],
    attachments: [],
    steps,
  })
  assert.equal(countSteps([]), 0)
  assert.equal(countSteps([step("a"), step("b", [step("c", [step("d")])])]), 4)
})
