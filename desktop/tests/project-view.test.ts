/**
 * 项目配置页展示逻辑的单测。
 *
 * 覆盖几类容易出错、又不需要渲染就能验证的行为：`project.validate` 的检查项
 * 分组与结论、根按用途分组、引擎绑定状态判别、时间文案，以及项目配置编辑器的
 * 草稿校验 / 脏检查（规则与 sidecar 的 `normalize_roots` 一一对应）。
 */

import assert from "node:assert/strict"
import test from "node:test"

import {
  checkKindOf,
  configRootDrafts,
  draftErrorsByKey,
  draftRoots,
  draftsDirty,
  engineBindingState,
  formatOpenedAt,
  groupChecks,
  groupRoots,
  newRootDraft,
  normalizeChecks,
  normalizeDraftPath,
  rootRelativeLabel,
  rootTone,
  summarizeChecks,
  validateRootDrafts,
  type ConfigRootDraft,
} from "../src/features/projects/lib/project-view.ts"

// ---------------------------------------------------------------- 检查项

test("normalizeChecks 按 name 前缀分组并保留顺序", () => {
  const checks = normalizeChecks([
    { name: "root", status: "ok", message: "项目目录存在", detail: "E:/proj" },
    { name: "projectFile", status: "warn", message: "缺少 autotest.project.yaml" },
    { name: "engine", status: "ok", message: "引擎 builtin-pytest 2.0.0" },
    { name: "tool:python", status: "ok", message: "python 3.13" },
    { name: "root:cases", status: "error", message: "根 cases 不存在" },
    { name: "roots", status: "warn", message: "项目没有声明任何根" },
    { name: "git", status: "ok", message: "Git 仓库可读" },
  ])
  assert.deepEqual(
    checks.map((check) => check.name),
    ["root", "projectFile", "engine", "tool:python", "root:cases", "roots", "git"]
  )
  assert.equal(checks[3].kind, "tool")
  assert.equal(checks[4].kind, "root")
  assert.equal(checks[4].rootId, "cases")
  // 复数 roots 是「没有声明任何根」的整体提示，不属于某个根。
  assert.equal(checks[5].kind, "project")
  assert.equal(checks[5].rootId, null)
  assert.equal(checks[0].detail, "E:/proj")
  assert.equal(checks[1].detail, null)
})

test("normalizeChecks 兼容只有 ok 字段、丢弃无名项与非数组", () => {
  const checks = normalizeChecks([
    { name: "tool:java", ok: false, message: "缺少 java" },
    { name: "tool:node", ok: true },
    { message: "没有名字" },
    { name: "   " },
    null,
  ])
  assert.equal(checks.length, 2)
  assert.equal(checks[0].tone, "error")
  assert.equal(checks[1].tone, "ok")
  assert.deepEqual(normalizeChecks(null), [])
  assert.deepEqual(normalizeChecks(undefined), [])
  assert.deepEqual(normalizeChecks([] as never), [])
})

test("checkKindOf 覆盖稳定检查名", () => {
  assert.equal(checkKindOf("root"), "project")
  assert.equal(checkKindOf("roots"), "project")
  assert.equal(checkKindOf("projectFile"), "project")
  assert.equal(checkKindOf("engine"), "engine")
  assert.equal(checkKindOf("git"), "git")
  assert.equal(checkKindOf("tool:python"), "tool")
  assert.equal(checkKindOf("root:cases"), "root")
  assert.equal(checkKindOf("something-new"), "other")
})

test("summarizeChecks 让错误压过提示", () => {
  const checks = normalizeChecks([
    { name: "root", status: "ok" },
    { name: "engine", status: "warn" },
    { name: "root:cases", status: "error" },
  ])
  const summary = summarizeChecks(checks)
  assert.deepEqual(summary, { total: 3, ok: 1, warn: 1, error: 1, tone: "error" })

  const warned = summarizeChecks(normalizeChecks([{ name: "engine", status: "warn" }]))
  assert.equal(warned.tone, "warn")

  const clean = summarizeChecks(normalizeChecks([{ name: "root", status: "ok" }]))
  assert.equal(clean.tone, "ok")

  assert.equal(summarizeChecks([]).tone, "ok")
})

test("groupChecks 按固定顺序分组且丢掉空分组", () => {
  const checks = normalizeChecks([
    { name: "resource", status: "ok" },
    { name: "git", status: "ok" },
    { name: "tool:python", status: "ok" },
    { name: "projectFile", status: "ok" },
    { name: "engine", status: "ok" },
    { name: "root:cases", status: "ok" },
  ])
  assert.deepEqual(
    groupChecks(checks).map((group) => group.kind),
    ["project", "engine", "tool", "root", "git", "other"]
  )
})

test("rootTone 只认对应的 root:<id>", () => {
  const checks = normalizeChecks([
    { name: "root:cases", status: "error" },
    { name: "root:data", status: "ok" },
    { name: "root", status: "ok" },
  ])
  assert.equal(rootTone(checks, "cases"), "error")
  assert.equal(rootTone(checks, "data"), "ok")
  assert.equal(rootTone(checks, "missing"), null)
})

// ---------------------------------------------------------------- 根分组

test("groupRoots 固定 代码 → 用例 → 数据 顺序，未知用途排最后", () => {
  const groups = groupRoots([
    { id: "d", kind: "testData" },
    { id: "c", kind: "code" },
    { id: "w", kind: "screenshots" },
    { id: "t", kind: "testCase" },
  ])
  assert.deepEqual(
    groups.map((group) => group.kind),
    ["code", "testCase", "testData", "screenshots"]
  )
  assert.equal(groups[0].label, "代码")
  assert.equal(groups[3].label, "screenshots")
  assert.deepEqual(
    groups[1].roots.map((root) => root.id),
    ["t"]
  )
  assert.deepEqual(groupRoots([]), [])
})

test("rootRelativeLabel 把项目根写成 .", () => {
  assert.equal(rootRelativeLabel(""), ".")
  assert.equal(rootRelativeLabel("   "), ".")
  assert.equal(rootRelativeLabel(null), ".")
  assert.equal(rootRelativeLabel("tests/unit"), "tests/unit")
})

// ---------------------------------------------------------------- 引擎绑定

test("engineBindingState 区分五种绑定状态", () => {
  assert.equal(engineBindingState(null), "no-project")
  assert.equal(
    engineBindingState({ engine: null, projectFileV2: null }),
    "no-file"
  )
  assert.equal(
    engineBindingState({ engine: null, projectFileV2: { engine: null } }),
    "unbound"
  )
  // 项目文件写了引擎，但本地解析不到：这是配置错误，不是「没绑定」。
  assert.equal(
    engineBindingState({ engine: null, projectFileV2: { engine: { id: "gone" } } }),
    "unresolved"
  )
  assert.equal(
    engineBindingState({
      engine: { id: "builtin-pytest" },
      projectFileV2: { engine: null },
    }),
    "bound"
  )
})

// ---------------------------------------------------------------- 时间

test("formatOpenedAt 分今天 / 昨天 / N 天前 / 日期", () => {
  const now = new Date(2026, 11, 12, 10, 44)
  const at = (year: number, month: number, day: number, hour: number, minute: number) =>
    new Date(year, month - 1, day, hour, minute).toISOString()

  assert.equal(formatOpenedAt(at(2026, 12, 12, 9, 5), now), "今天 09:05")
  assert.equal(formatOpenedAt(at(2026, 12, 11, 23, 59), now), "昨天 23:59")
  assert.equal(formatOpenedAt(at(2026, 12, 9, 8, 0), now), "3 天前")
  assert.equal(formatOpenedAt(at(2026, 12, 2, 8, 0), now), "2026-12-02")
  assert.equal(formatOpenedAt("", now), "")
  assert.equal(formatOpenedAt("not-a-date", now), "")
  assert.equal(formatOpenedAt(null, now), "")
})

// ---------------------------------------------------------------- 配置编辑器

const SAVED_CONFIG = {
  roots: [
    { id: "cases", kind: "testCase", path: "qa/tests" },
    { id: "data", kind: "testData", path: "." },
  ],
}

test("configRootDrafts 把已保存配置摊平成编辑行", () => {
  const drafts = configRootDrafts(SAVED_CONFIG)
  assert.deepEqual(
    drafts.map((draft) => [draft.id, draft.kind, draft.path]),
    [
      ["cases", "testCase", "qa/tests"],
      ["data", "testData", "."],
    ]
  )
  assert.deepEqual(configRootDrafts(null), [])
})

test("newRootDraft 生成不冲突的默认 id", () => {
  const first = newRootDraft([])
  assert.equal(first.id, "root1")
  assert.equal(first.path, "")
  const second = newRootDraft([first])
  assert.equal(second.id, "root2")
  // 已有 root2 时继续往后找。
  const taken: ConfigRootDraft[] = [
    { key: "a", id: "root1", kind: "testCase", path: "a" },
    { key: "b", id: "root2", kind: "testCase", path: "b" },
    { key: "c", id: "root3", kind: "testCase", path: "c" },
  ]
  assert.equal(newRootDraft(taken).id, "root4")
  assert.notEqual(newRootDraft([first]).key, first.key)
})

test("normalizeDraftPath 只修正常见的粘贴形式", () => {
  assert.equal(normalizeDraftPath("  qa\\tests  "), "qa/tests")
  assert.equal(normalizeDraftPath("./qa//tests/"), "qa/tests")
  assert.equal(normalizeDraftPath(""), "")
  // 写成 . 或 ./ 表示项目根，与 sidecar 的规范化结果一致。
  assert.equal(normalizeDraftPath("."), ".")
  assert.equal(normalizeDraftPath("./"), ".")
  // `..` 不折叠：越界要明确报错，而不是变成“看着在项目内”的路径。
  assert.equal(normalizeDraftPath("qa/../etc"), "qa/../etc")
})

test("validateRootDrafts 接受合法配置", () => {
  assert.deepEqual(validateRootDrafts(configRootDrafts(SAVED_CONFIG)), [])
})

test("validateRootDrafts 逐字段报错", () => {
  const drafts: ConfigRootDraft[] = [
    { key: "k1", id: "Cases", kind: "testCase", path: "tests" },
    { key: "k2", id: "cases", kind: "nope", path: "" },
    { key: "k3", id: "cases", kind: "code", path: "../x" },
    { key: "k4", id: "src", kind: "code", path: "C:/repo" },
    { key: "k5", id: "lib", kind: "code", path: "a\\b" },
  ]
  const errors = validateRootDrafts(drafts)
  const byKey = draftErrorsByKey(errors)
  assert.match(byKey.k1?.id ?? "", /小写字母开头/)
  assert.ok(byKey.k2?.kind)
  assert.match(byKey.k2?.path ?? "", /必填/)
  assert.match(byKey.k3?.id ?? "", /重复/)
  assert.match(byKey.k3?.path ?? "", /\.\./)
  assert.match(byKey.k4?.path ?? "", /项目相对路径/)
  assert.match(byKey.k5?.path ?? "", /不要用/)
})

test("validateRootDrafts 的 id 规则与 sidecar 一致", () => {
  const ok = ["cases", "a", "q1", "engine.src", "x_y-z", "a".repeat(32)]
  for (const id of ok) {
    assert.deepEqual(
      validateRootDrafts([{ key: "k", id, kind: "code", path: "p" }]),
      [],
      `id ${id} 应通过`
    )
  }
  const bad = ["1cases", "_cases", "Cases", "a".repeat(33), "cases/1", "ca ses"]
  for (const id of bad) {
    assert.equal(
      validateRootDrafts([{ key: "k", id, kind: "code", path: "p" }]).length,
      1,
      `id ${id} 应被拒绝`
    )
  }
})

test("draftRoots 提交前 trim 并归一化路径", () => {
  const roots = draftRoots([
    { key: "k", id: " cases ", kind: "testCase", path: "qa\\tests/" },
  ])
  assert.deepEqual(roots, [{ id: "cases", kind: "testCase", path: "qa/tests" }])
})

test("draftsDirty 只在实质变化时为真", () => {
  const saved = configRootDrafts(SAVED_CONFIG)
  assert.equal(draftsDirty(saved, SAVED_CONFIG), false)
  // 归一化后等价（反斜杠 / 末尾斜杠）不算改动。
  const samePath: ConfigRootDraft[] = saved.map((draft) =>
    draft.id === "cases" ? { ...draft, path: "qa\\tests/" } : draft
  )
  assert.equal(draftsDirty(samePath, SAVED_CONFIG), false)

  assert.equal(
    draftsDirty([...saved, newRootDraft(saved)], SAVED_CONFIG),
    true
  )
  assert.equal(draftsDirty([saved[1], saved[0]], SAVED_CONFIG), true)
  assert.equal(
    draftsDirty(
      saved.map((draft) => (draft.id === "data" ? { ...draft, kind: "code" } : draft)),
      SAVED_CONFIG
    ),
    true
  )
  // 没有已保存配置时，空编辑器不算改动，填了才算。
  assert.equal(draftsDirty([], null), false)
  assert.equal(draftsDirty([newRootDraft([])], null), true)
})
