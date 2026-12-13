/**
 * 编辑器会话状态机：只测「文档与磁盘的关系」，不碰 DOM。
 *
 * 运行：`npm run test:editing`。
 */

import assert from "node:assert/strict"
import test from "node:test"

import {
  editorSessionReducer,
  initialEditorSession,
  type EditorSessionState,
} from "../src/features/editing/lib/session.ts"

function run(
  actions: Parameters<typeof editorSessionReducer>[1][]
): EditorSessionState {
  return actions.reduce(editorSessionReducer, initialEditorSession)
}

test("load → edit → save → conflict → overwrite", () => {
  const loaded = run([{ type: "loading" }, { type: "loaded" }])
  assert.equal(loaded.status, "ready")
  assert.equal(loaded.dirty, false)

  const dirty = editorSessionReducer(loaded, { type: "changed" })
  assert.equal(dirty.dirty, true)

  const saving = editorSessionReducer(dirty, { type: "saving" })
  assert.equal(saving.status, "saving")

  const saved = editorSessionReducer(saving, { type: "saved", dirty: false })
  assert.equal(saved.status, "ready")
  assert.equal(saved.dirty, false)

  const conflict = editorSessionReducer(saved, {
    type: "conflict",
    currentVersion: "v2",
  })
  assert.equal(conflict.status, "conflicted")
  assert.deepEqual(conflict.conflict, { currentVersion: "v2" })
  assert.equal(conflict.dirty, true)

  const overwrite = editorSessionReducer(conflict, { type: "retry" })
  assert.equal(overwrite.status, "saving")
  assert.equal(overwrite.conflict, null)
})

test("a save that lands while the user keeps typing stays dirty", () => {
  const dirty = run([
    { type: "loading" },
    { type: "loaded" },
    { type: "changed" },
    { type: "saving" },
    { type: "changed" },
  ])
  // 写成功的是旧文本：调用方按 doc 与写入内容比较后传 dirty=true。
  const saved = editorSessionReducer(dirty, { type: "saved", dirty: true })
  assert.equal(saved.status, "ready")
  assert.equal(saved.dirty, true)
})

test("read and write failures carry their own banner data", () => {
  const readFailed = run([
    { type: "loading" },
    { type: "read-failed", message: "文件不存在" },
  ])
  assert.equal(readFailed.status, "error")
  assert.deepEqual(readFailed.error, { message: "文件不存在", readOnly: false })
  assert.equal(readFailed.dirty, false)

  const writeFailed = run([
    { type: "loading" },
    { type: "loaded" },
    { type: "changed" },
    { type: "saving" },
    { type: "save-failed", message: "写入失败", readOnly: true },
  ])
  assert.equal(writeFailed.status, "error")
  assert.deepEqual(writeFailed.error, { message: "写入失败", readOnly: true })
  assert.equal(writeFailed.dirty, true)

  const retry = editorSessionReducer(writeFailed, { type: "retry" })
  assert.equal(retry.status, "saving")
  assert.equal(retry.error, null)
})

test("switching away resets the session", () => {
  const reset = run([
    { type: "loading" },
    { type: "loaded" },
    { type: "changed" },
    { type: "no-path" },
  ])
  assert.deepEqual(reset, initialEditorSession)

  const failed = run([
    { type: "loading" },
    { type: "read-failed", message: "x" },
    { type: "loaded" },
  ])
  assert.equal(failed.status, "ready")
  assert.equal(failed.error, null)
})
