/**
 * 编辑器纯逻辑单测：脏判定、冲突判定、运行时三选、只读兜底。
 *
 * 运行方式与其它测试一致：`node --experimental-strip-types`。
 */

import assert from "node:assert/strict"

import {
  allowedActions,
  isDirty,
  needsConflictDialog,
  runIntent,
} from "../src/features/editing/lib/edit-state.ts"

const snapshot = { version: "v1", text: "a = 1\n" }

assert.equal(isDirty(snapshot, "a = 1\n"), false, "内容相同不算脏")
assert.equal(isDirty(snapshot, "a = 2\n"), true, "内容不同算脏")

assert.equal(needsConflictDialog("v1", "v1"), false, "版本相同无冲突")
assert.equal(needsConflictDialog("v1", "v2"), true, "版本不同要弹对比")
assert.equal(needsConflictDialog(null, "v2"), false, "新文件不算冲突")

assert.equal(runIntent(false), null, "不脏时直接运行")
const prompt = runIntent(true)
assert.ok(prompt)
assert.equal(prompt.default, "save", "默认保存并运行")
assert.deepEqual(prompt.choices, ["save", "disk", "cancel"])
assert.ok(prompt.message.includes("未保存"))

assert.deepEqual(allowedActions("full"), { save: true, create: true, run: true, undo: true })
assert.deepEqual(allowedActions("runner"), { save: false, create: false, run: true, undo: false })
assert.deepEqual(allowedActions("authoring"), { save: true, create: true, run: false, undo: true })
assert.deepEqual(allowedActions("readonly"), { save: false, create: false, run: false, undo: false })
assert.deepEqual(allowedActions(null), { save: false, create: false, run: false, undo: false })

console.log("edit-state.test.ts: ok")
