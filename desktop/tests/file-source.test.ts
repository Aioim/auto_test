/**
 * 按需文件缓存单测（纯逻辑，不启动 React / Tauri）。
 */

import assert from "node:assert/strict"
import test from "node:test"

import { FileSourceCache } from "../src/features/workspace/file-source.ts"
import type { FileContent } from "../src/features/workspace/types.ts"

function content(path: string, version: string, text = "x"): FileContent {
  return {
    path,
    version,
    size: text.length,
    mtimeMs: 1,
    eol: "lf",
    text,
  }
}

test("loads once and serves the cached version", async () => {
  let calls = 0
  const cache = new FileSourceCache(async (_root, path) => {
    calls += 1
    return content(path, "v1")
  })
  const first = await cache.load("engine", "tests/a.py", "v1")
  const second = await cache.load("engine", "tests/a.py", "v1")
  assert.equal(first, second)
  assert.equal(calls, 1)
})

test("version mismatch refetches", async () => {
  let calls = 0
  const cache = new FileSourceCache(async (_root, path) => {
    calls += 1
    return content(path, `v${calls}`)
  })
  await cache.load("engine", "tests/a.py", "v1")
  const second = await cache.load("engine", "tests/a.py", "v2")
  assert.equal(second.version, "v2")
  assert.equal(calls, 2)
})

test("concurrent loads share one request", async () => {
  let calls = 0
  let release: (value: FileContent) => void = () => {}
  const cache = new FileSourceCache(
    () =>
      new Promise<FileContent>((resolve) => {
        calls += 1
        release = resolve
      })
  )
  const first = cache.load("engine", "tests/a.py")
  const second = cache.load("engine", "tests/a.py")
  release(content("tests/a.py", "v1"))
  const [a, b] = await Promise.all([first, second])
  assert.equal(a, b)
  assert.equal(calls, 1)
})

test("a newer version does not join an older in-flight read", async () => {
  let calls = 0
  const resolvers: Array<(value: FileContent) => void> = []
  const cache = new FileSourceCache((_root, _path) => {
    calls += 1
    return new Promise<FileContent>((resolve) => {
      resolvers.push(resolve)
    })
  })

  const first = cache.load("engine", "tests/a.py", "v1")
  const second = cache.load("engine", "tests/a.py", "v2")
  assert.equal(calls, 2)

  // Resolve the newer read first, then the older one: the old response must
  // not overwrite the v2 cache entry.
  resolvers[1](content("tests/a.py", "v2"))
  const secondContent = await second
  assert.equal(secondContent.version, "v2")
  resolvers[0](content("tests/a.py", "v1"))
  await first
  assert.equal(cache.peek("engine", "tests/a.py", "v2")?.version, "v2")
})

test("invalidate drops an in-flight read", async () => {
  let calls = 0
  const resolvers: Array<(value: FileContent) => void> = []
  const cache = new FileSourceCache(
    () =>
      new Promise<FileContent>((resolve) => {
        calls += 1
        resolvers.push(resolve)
      })
  )

  const pending = cache.load("engine", "tests/a.py", "v1")
  cache.invalidate("engine", "tests/a.py")
  const reloaded = cache.load("engine", "tests/a.py", "v2")
  assert.equal(calls, 2)

  resolvers[1](content("tests/a.py", "v2"))
  resolvers[0](content("tests/a.py", "v1"))
  await reloaded
  await pending
  assert.equal(cache.peek("engine", "tests/a.py", "v2")?.version, "v2")
})

test("invalidate forces a reload", async () => {
  let calls = 0
  const cache = new FileSourceCache(async (_root, path) => {
    calls += 1
    return content(path, `v${calls}`)
  })
  await cache.load("project", "a.txt", "v1")
  cache.invalidate("project", "a.txt")
  const next = await cache.load("project", "a.txt", "v2")
  assert.equal(next.version, "v2")
  assert.equal(calls, 2)
})

test("cache is bounded", async () => {
  const cache = new FileSourceCache(async (_root, path) => content(path, path))
  for (let index = 0; index < 70; index += 1) {
    await cache.load("engine", `f${index}.txt`)
  }
  assert.ok(cache.size() <= 64)
})
