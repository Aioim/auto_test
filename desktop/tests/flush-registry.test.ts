/**
 * 关窗前的写回登记表：自动保存有 800ms 防抖，关窗时不能靠组件卸载兜底。
 */

import assert from "node:assert/strict"
import test from "node:test"

import {
  flushAllEditors,
  pendingEditors,
  registerEditFlusher,
} from "../src/features/editing/lib/flush-registry.ts"

test("flushAllEditors is a no-op when nothing is registered", async () => {
  assert.equal(pendingEditors(), 0)
  assert.equal(await flushAllEditors(50), "idle")
})

test("flushAllEditors waits for every flusher", async () => {
  const seen: string[] = []
  const offA = registerEditFlusher(async () => {
    seen.push("a")
    return true
  })
  const offB = registerEditFlusher(async () => {
    seen.push("b")
    return true
  })
  try {
    assert.equal(await flushAllEditors(200), "flushed")
    assert.deepEqual(seen.sort(), ["a", "b"])
  } finally {
    offA()
    offB()
  }
  assert.equal(pendingEditors(), 0)
})

test("a failing flusher is reported as blocked, not thrown", async () => {
  let ran = false
  const off = registerEditFlusher(async () => {
    ran = true
    throw new Error("磁盘只读")
  })
  try {
    assert.equal(await flushAllEditors(200), "blocked")
    assert.equal(ran, true)
  } finally {
    off()
  }
})

test("a flusher that could not save blocks the close", async () => {
  // 冲突时 flush() 返回 false：关窗要能拦住，让用户先处理。
  const off = registerEditFlusher(async () => false)
  try {
    assert.equal(await flushAllEditors(200), "blocked")
  } finally {
    off()
  }
})

test("flushAllEditors gives up after the timeout", async () => {
  const off = registerEditFlusher(() => new Promise<boolean>(() => {}))
  try {
    assert.equal(await flushAllEditors(20), "timeout")
  } finally {
    off()
  }
})

test("unregistering removes the flusher", async () => {
  let calls = 0
  const off = registerEditFlusher(async () => {
    calls += 1
    return true
  })
  off()
  assert.equal(await flushAllEditors(50), "idle")
  assert.equal(calls, 0)
})
