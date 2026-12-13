/**
 * 保存队列：串行写、只保留最新一版、被顶掉/失败的等待者都要有结果。
 *
 * 运行：`npm run test:editing`。
 */

import assert from "node:assert/strict"
import test from "node:test"

import { SaveQueue, type SaveJob } from "../src/features/editing/lib/save-queue.ts"

const job = (text: string, done?: (ok: boolean) => void): SaveJob => ({
  path: "tests/a.py",
  text,
  force: false,
  clearReadOnly: false,
  done,
})

const tick = () => new Promise<void>((resolve) => setTimeout(resolve, 0))

test("same time only keeps the latest queued job", async () => {
  const written: string[] = []
  const releases: Array<() => void> = []
  const queue = new SaveQueue(
    (next) =>
      new Promise<void>((resolve) => {
        written.push(next.text)
        releases.push(resolve)
      }),
    () => {}
  )

  queue.enqueue(job("first"))
  queue.enqueue(job("second"))
  queue.enqueue(job("third"))
  assert.deepEqual(written, ["first"], "同一时刻只允许一个在途写请求")

  releases.shift()?.()
  await tick()
  assert.deepEqual(written, ["first", "third"], "排队时被顶掉的 second 不写盘")

  releases.shift()?.()
  await tick()
  assert.equal(queue.busy, false)
})

test("a dropped waiter resolves false and the winner resolves true", async () => {
  const results: Array<[string, boolean]> = []
  const releases: Array<() => void> = []
  const queue = new SaveQueue(
    () => new Promise<void>((resolve) => releases.push(resolve)),
    () => {}
  )

  queue.enqueue(job("running", (ok) => results.push(["running", ok])))
  queue.enqueue(job("dropped", (ok) => results.push(["dropped", ok])))
  queue.enqueue(job("latest", (ok) => results.push(["latest", ok])))
  assert.deepEqual(results, [["dropped", false]])

  releases.shift()?.()
  await tick()
  releases.shift()?.()
  await tick()
  assert.deepEqual(results, [
    ["dropped", false],
    ["running", true],
    ["latest", true],
  ])
})

test("a failed write reports the error, resolves false and stops the queue", async () => {
  const errors: string[] = []
  const results: Array<[string, boolean]> = []
  const written: string[] = []
  const queue = new SaveQueue(
    async (next) => {
      written.push(next.text)
      if (next.text === "bad") throw new Error("boom")
    },
    (error, next) => errors.push(`${next.text}:${(error as Error).message}`)
  )

  queue.enqueue(job("bad", (ok) => results.push(["bad", ok])))
  queue.enqueue(job("after", (ok) => results.push(["after", ok])))
  await tick()

  assert.deepEqual(written, ["bad"], "冲突/失败后丢掉排队的旧内容")
  assert.deepEqual(errors, ["bad:boom"])
  assert.deepEqual(results, [
    ["bad", false],
    ["after", false],
  ])
  assert.equal(queue.busy, false)
})

test("busy reflects running and pending work", async () => {
  let release: () => void = () => {}
  const queue = new SaveQueue(
    () => new Promise<void>((resolve) => (release = resolve)),
    () => {}
  )
  assert.equal(queue.busy, false)
  queue.enqueue(job("a"))
  assert.equal(queue.busy, true)
  release()
  await tick()
  assert.equal(queue.busy, false)
})
