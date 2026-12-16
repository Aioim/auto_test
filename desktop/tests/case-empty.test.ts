/**
 * 用例页空态的文案与出口。
 *
 * 重点不是逐字对比中文，而是：不同原因必须给出不同的出口，且不能把
 * 「没有可用引擎」误报成「引擎不提供用例」。
 *
 * 运行：`npm run test:catalog`。
 */

import assert from "node:assert/strict"
import test from "node:test"

import {
  caseGateNotice,
  caseListEmpty,
  describeCaseRoots,
} from "../src/features/cases/lib/case-empty.ts"

test("no-engine points at project configuration instead of blaming case analysis", () => {
  const notice = caseGateNotice({ mode: "no-engine" })

  assert.match(notice.title, /引擎/)
  assert.doesNotMatch(notice.body, /analysis\.provides/)
  assert.match(notice.note ?? "", /项目配置/)
  assert.deepEqual(
    notice.actions.map((action) => action.kind),
    ["projects"]
  )
})

test("no-cases explains the interpreter/roots check, not a manifest edit", () => {
  const notice = caseGateNotice({
    mode: "no-cases",
    engineId: "acme",
  })

  assert.match(notice.body, /pytest/)
  assert.match(notice.note ?? "", /解释器/)
  assert.deepEqual(
    notice.actions.map((action) => action.kind),
    ["projects"]
  )
})

test("failed keeps the host message and offers a retry only", () => {
  const notice = caseGateNotice({ mode: "failed", errorMessage: "分析进程超时" })

  assert.equal(notice.body, "分析进程超时")
  assert.deepEqual(
    notice.actions.map((action) => action.kind),
    ["retry"]
  )

  const fallback = caseGateNotice({ mode: "failed" })
  assert.match(fallback.body, /重新收集/)
})

test("pending explains that data is already usable", () => {
  const notice = caseGateNotice({ mode: "pending" })

  assert.match(notice.body, /测试数据/)
  assert.deepEqual(notice.actions, [])
})

test("describeCaseRoots labels the project root and caps the list", () => {
  assert.equal(describeCaseRoots(["."]), "项目根")
  assert.equal(describeCaseRoots(["qa/tests", "qa/more"]), "qa/tests、qa/more")
  assert.equal(
    describeCaseRoots(["qa/a", "qa/b", "qa/c", "qa/d"]),
    "qa/a、qa/b、qa/c 等 4 条"
  )
})

test("caseListEmpty stays out of the way when there are rows", () => {
  assert.equal(caseListEmpty({ total: 12, caseRoots: ["qa/tests"] }), null)
})

test("caseListEmpty without a case root sends the user to project configuration", () => {
  const empty = caseListEmpty({ total: 0, caseRoots: [] })

  assert.ok(empty)
  assert.match(empty.title, /用例根/)
  assert.match(empty.hint, /项目配置/)
  assert.equal(empty.action, "projects")
  assert.equal(empty.actionLabel, "去项目配置")
})

test("caseListEmpty with a case root offers creating a case in that root", () => {
  const empty = caseListEmpty({ total: 0, caseRoots: ["qa/tests"] })

  assert.ok(empty)
  assert.match(empty.hint, /qa\/tests/)
  // 误删的场景要有恢复路径，不能只说“没有匹配”。
  assert.match(empty.hint, /Git/)
  assert.equal(empty.action, "create")
  assert.equal(empty.actionLabel, "新建用例")
})
