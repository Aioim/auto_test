/**
 * 项目配置仓库的 CRUD 与自动识别缓存测试。
 *
 * 用内存 localStorage + 全局 window 让仓库层在 Node 里跑起来；
 * 不渲染 React，只验证「校验 → 写入 → 持久化」这条链路。
 * Node 环境没有 Tauri IPC，自动识别会走 E_NO_PROVIDER 分支，正好验证降级结果。
 */

import assert from "node:assert/strict"
import test from "node:test"

const storage = new Map<string, string>()
const fakeWindow = {
  localStorage: {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => {
      storage.set(key, value)
    },
    removeItem: (key: string) => {
      storage.delete(key)
    },
  },
  addEventListener: () => {},
}

Object.defineProperty(globalThis, "window", {
  value: fakeWindow,
  configurable: true,
})

const store = await import("../src/features/projects/lib/project-store.ts")

function storedDocument(): {
  schemaVersion: number
  activeProjectId: string | null
  projects: {
    id: string
    name: string
    paths: { id: string; kind: string }[]
  }[]
} {
  const raw = storage.get(store.PROJECT_CONFIG_STORAGE_KEY)
  assert.ok(raw, "配置应写入 localStorage")
  return JSON.parse(raw)
}

test("首次加载写入 v2 示例项目，路径不带手工语言字段", () => {
  const snapshot = store.getProjectConfigSnapshot()
  assert.equal(snapshot.persistError, null)
  const document = storedDocument()
  assert.equal(document.schemaVersion, 2)
  assert.equal(document.projects.length, 1)
  assert.equal(document.projects[0].name, "auto_test")
  assert.equal(document.projects[0].paths.length, 5)
  assert.equal(document.activeProjectId, document.projects[0].id)

  const rawPath = document.projects[0].paths[0] as Record<string, unknown>
  assert.ok(!("language" in rawPath))
  assert.ok(!("format" in rawPath))
  assert.ok(!("framework" in rawPath))
})

test("创建项目后自动成为当前项目，并写入存储", () => {
  const created = store.createProject({
    name: "支付网关",
    rootPath: "C:/repo/pay",
    description: "测试项目",
  })
  assert.equal(created.ok, true)
  if (!created.ok) return

  const document = storedDocument()
  assert.equal(document.projects.length, 2)
  assert.equal(document.activeProjectId, created.value.id)
  assert.equal(document.projects[1].name, "支付网关")
  assert.equal(document.projects[1].paths.length, 0)
})

test("路径支持新增、编辑、启停与删除", () => {
  const project = storedDocument().projects[1]
  const added = store.addPath(project.id, {
    kind: "code",
    name: "后端源码",
    path: "src",
  })
  assert.equal(added.ok, true)
  if (!added.ok) return
  assert.equal(added.value.projectId, project.id)
  assert.equal(added.value.kind, "code")

  // 同类型重复路径（大小写不同）被拒绝，且不会落盘。
  const duplicate = store.addPath(project.id, {
    kind: "code",
    name: "另一个名字",
    path: "SRC",
  })
  assert.equal(duplicate.ok, false)
  if (!duplicate.ok) assert.match(duplicate.errors.path, /相同/)

  const updated = store.updatePath(project.id, added.value.id, {
    kind: "code",
    name: "后端源码",
    path: "server",
    enabled: false,
  })
  assert.equal(updated.ok, true)
  if (!updated.ok) return
  assert.equal(updated.value.path, "server")
  assert.equal(updated.value.enabled, false)
  assert.equal(updated.value.id, added.value.id)

  const toggled = store.setPathEnabled(project.id, added.value.id, true)
  assert.equal(toggled.ok, true)
  if (!toggled.ok) return
  assert.equal(toggled.value.enabled, true)

  const deletedPath = store.deletePath(project.id, added.value.id)
  assert.equal(deletedPath.ok, true)
  assert.equal(storedDocument().projects[1].paths.length, 0)
})

test("自动识别在无 IPC 环境下给出可展示的失败结果，且不写回配置", async () => {
  const project = storedDocument().projects[1]
  const added = store.addPath(project.id, {
    kind: "testCase",
    name: "接口用例",
    path: "tests",
  })
  assert.equal(added.ok, true)
  if (!added.ok) return

  const pending = store.refreshPathInspection(project.id, added.value.id, {
    force: true,
  })
  assert.equal(
    store.getProjectConfigSnapshot().inspecting.includes(added.value.id),
    true
  )

  const inspection = await pending
  assert.ok(inspection)
  assert.equal(inspection.status, "error")
  assert.match(inspection.message, /桌面端/)
  assert.equal(store.getPathInspection(added.value.id)?.status, "error")
  assert.equal(store.getProjectConfigSnapshot().inspecting.length, 0)

  // 识别结果只存在内存里：重新解析存储不会看到它。
  const document = storedDocument()
  assert.ok(!("inspection" in document.projects[1].paths[0]))
})

test("删除当前项目后回退到剩余第一个项目，并清掉识别缓存", () => {
  const document = storedDocument()
  const target = document.projects[1]
  const pathId = target.paths[0].id
  const deleted = store.deleteProject(target.id)
  assert.equal(deleted.ok, true)

  const after = storedDocument()
  assert.equal(after.projects.length, 1)
  assert.equal(after.activeProjectId, after.projects[0].id)
  assert.equal(store.getPathInspection(pathId), null)
})

test("创建项目时可原子写入初始测试路径", () => {
  const created = store.createProjectWithPaths(
    { name: "带测试路径", rootPath: "." },
    [
      { kind: "code", name: "源码", path: "src" },
      { kind: "testData", name: "数据", path: "data" },
      { kind: "testCase", name: "用例", path: "tests" },
    ]
  )
  assert.equal(created.ok, true)
  if (!created.ok) return

  assert.equal(created.value.project.paths.length, 3)
  assert.equal(created.value.paths.length, 3)
  assert.equal(created.value.project.id, created.value.paths[0].projectId)

  const document = storedDocument()
  assert.equal(document.projects.length, 2)
  assert.equal(document.activeProjectId, created.value.project.id)
  assert.equal(document.projects[1].paths.length, 3)

  // 任意一条路径非法就整体回滚，不留下“建了一半”的项目。
  const invalid = store.createProjectWithPaths(
    { name: "坏路径", rootPath: "." },
    [{ kind: "code", name: "越界", path: "../outside" }]
  )
  assert.equal(invalid.ok, false)
  assert.equal(storedDocument().projects.length, 2)
})

test("批量添加路径遇到非法项整体回滚", () => {
  const project = storedDocument().projects[1]
  const before = project.paths.length

  const invalid = store.addPaths(project.id, [
    { kind: "code", name: "新源码", path: "server" },
    { kind: "code", name: "越界", path: "../outside" },
  ])
  assert.equal(invalid.ok, false)
  assert.equal(storedDocument().projects[1].paths.length, before)

  const added = store.addPaths(project.id, [
    { kind: "code", name: "新源码", path: "server" },
    { kind: "testData", name: "新数据", path: "data2" },
  ])
  assert.equal(added.ok, true)
  if (!added.ok) return
  assert.equal(added.value.length, 2)
  assert.equal(storedDocument().projects[1].paths.length, before + 2)
})

test("v2 键为空时读取 v1 并迁移，旧键保留", async () => {
  storage.clear()
  storage.set(
    "autotest.project-config.v1",
    JSON.stringify({
      schemaVersion: 1,
      activeProjectId: "prj_legacy",
      projects: [
        {
          id: "prj_legacy",
          name: "legacy",
          rootPath: ".",
          description: "",
          paths: [
            {
              id: "path_legacy",
              projectId: "prj_legacy",
              kind: "code",
              name: "旧源码",
              path: "src",
              language: "python",
              format: "yaml",
              framework: "pytest",
            },
          ],
        },
      ],
    })
  )

  const migrated = await import(
    "../src/features/projects/lib/project-store.ts?migration=1"
  )
  const snapshot = migrated.getProjectConfigSnapshot()
  assert.equal(snapshot.document.schemaVersion, 2)
  assert.equal(snapshot.document.projects[0].name, "legacy")
  assert.equal(snapshot.document.projects[0].paths.length, 1)
  assert.ok(snapshot.warnings.some((warning) => /v1/.test(warning)))

  const raw = storage.get(migrated.PROJECT_CONFIG_STORAGE_KEY)
  assert.ok(raw, "迁移后应写入 v2 键")
  assert.equal(JSON.parse(raw).schemaVersion, 2)
  assert.ok(storage.has("autotest.project-config.v1"), "旧键应保留为备份")
})
