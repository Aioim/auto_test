/** v2 载荷 → 页面形状的纯函数测试。 */

import assert from "node:assert/strict"
import test from "node:test"

import { casesFromV2, dataFromV2, gitFromV2 } from "../src/features/workspace/v2.ts"

test("casesFromV2 restores file-level dedupe", () => {
  const projection = casesFromV2({
    version: "v3",
    available: true,
    units: [
      {
        uri: "file:tests/user_test.py",
        keyPrefix: "tests/user_test.py::",
        payload: {
          cases: [
            {
              key: "TestUsers.test_create",
              line: 12,
              endLine: 15,
              tags: ["smoke"],
              feature: "登录",
              story: "账号",
              severity: "critical",
              doc: "创建用户",
              skip: { reason: "缺少 API 环境", source: "skipif" },
              fixtures: ["client", "db"],
            },
            { key: "test_add", line: 1, title: "新增用户" },
          ],
        },
      },
    ],
  })
  assert.equal(projection.version, "v3")
  assert.deepEqual(projection.fileOrder, ["tests/user_test.py"])
  assert.equal(projection.meta.caseCount, 2)
  const rows = projection.files["tests/user_test.py"].rows
  assert.equal(rows[0].id, "tests/user_test.py::TestUsers.test_create")
  assert.equal(rows[0].className, "TestUsers")
  assert.equal(rows[0].func, "test_create")
  assert.equal(rows[0].title, "test_create")
  assert.equal(rows[0].line, 12)
  assert.equal(rows[0].feature, "登录")
  assert.equal(rows[0].story, "账号")
  assert.equal(rows[0].severity, "critical")
  assert.equal(rows[0].doc, "创建用户")
  assert.deepEqual(rows[0].skip, { reason: "缺少 API 环境", source: "skipif" })
  assert.deepEqual(rows[0].fixtures, ["client", "db"])
  assert.deepEqual(rows[0].markers, ["smoke"])
  assert.equal(rows[0].lastRun, null)
  assert.deepEqual(projection.files["tests/user_test.py"].ranges, {
    "tests/user_test.py::TestUsers::test_create": [12, 15],
  })
  assert.equal(rows[1].id, "tests/user_test.py::test_add")
  assert.equal(rows[1].className, null)
  assert.equal(rows[1].func, "test_add")
  assert.equal(rows[1].title, "新增用户")
  assert.equal(rows[1].line, 1)
})

test("casesFromV2 works without a key prefix", () => {
  const projection = casesFromV2({
    version: "v1",
    available: true,
    units: [
      {
        uri: "file:tests/a.py",
        payload: { cases: [{ key: "tests/a.py::test_one" }] },
      },
    ],
  })
  const row = projection.files["tests/a.py"].rows[0]
  assert.equal(row.id, "tests/a.py::test_one")
  assert.equal(row.line, 0)
  assert.deepEqual(row.markers, [])
})

test("dataFromV2 flattens groups and labels", () => {
  const projection = dataFromV2({
    version: "v2",
    available: true,
    units: [
      {
        uri: "file:testdata/users.csv",
        version: "v1",
        payload: {
          groups: [
            {
              id: "testdata/users.csv#create",
              name: "create",
              source: { uri: "file:testdata/users.csv", format: "csv" },
              columns: [
                { name: "role", type: "string" },
                { name: "token", type: "string", secret: true },
              ],
              rowCount: 3,
              labels: { env: "beta" },
              issues: [{ code: "E_X", level: "warn", message: "dup" }],
            },
          ],
        },
      },
    ],
  })
  assert.equal(projection.meta.groupCount, 1)
  assert.equal(projection.meta.rowCount, 3)
  const group = projection.groups[0]
  assert.equal(group.file, "testdata/users.csv")
  assert.equal(group.group, "create")
  assert.deepEqual(group.labels, ["env:beta"])
  assert.deepEqual(group.secretPaths, ["token"])
  assert.deepEqual(group.fields, ["role", "token"])
  assert.deepEqual(group.sources, ["beta"])
  assert.equal(group.issues[0].code, "E_X")
})

test("dataFromV2 reads compact groups whose defaults and UI-unused fields are omitted", () => {
  const projection = dataFromV2({
    version: "v2",
    available: true,
    dataRoot: "test_data/test_cases",
    units: [
      {
        uri: "file:test_data/test_cases/users.yaml",
        version: "v1",
        payload: {
          groups: [
            {
              name: "empty",
              columns: [{ name: "role" }],
              bindings: [],
            },
            {
              name: "rich",
              columns: [{ name: "count", type: "integer" }, { name: "token", secret: true }],
              rowCount: 2,
              labels: { env: "beta" },
              issues: [{ code: "plaintext-secret", level: "warn", message: "明文凭据" }],
              desc: "创建用户",
              form: "list",
              bindings: [
                { testFile: "tests/test_user.py", testName: "test_create" },
              ],
            },
          ],
        },
      },
    ],
  })

  const [empty, rich] = projection.groups
  assert.deepEqual(empty, {
    file: "users.yaml",
    group: "empty",
    position: 1,
    form: "mapping",
    desc: "",
    rowCount: 0,
    labels: [],
    secretPaths: [],
    issues: [],
    fields: ["role"],
    bindings: [],
    bindingsKnown: true,
    sources: [],
  })
  assert.equal(rich.form, "list")
  assert.equal(rich.rowCount, 2)
  assert.deepEqual(rich.fields, ["count", "token"])
  assert.deepEqual(rich.secretPaths, ["token"])
  assert.deepEqual(rich.sources, ["beta"])
  assert.equal(rich.issues[0].code, "plaintext-secret")
  assert.deepEqual(rich.bindings, [
    {
      testFile: "tests/test_user.py",
      className: "",
      testName: "test_create",
      markerLine: 0,
      params: [],
      fixtures: [],
    },
  ])
  assert.equal(rich.bindingsKnown, true)
})

test("casesFromV2 splits pytest class segments and parameter ids", () => {
  const projection = casesFromV2({
    version: "v1",
    available: true,
    units: [
      {
        uri: "file:tests/api/test_example.py",
        payload: {
          cases: [
            {
              key: "tests/api/test_example.py::TestCreateUserDataDriven::test_create_user_from_yaml[create_user_0]",
              title: "create",
            },
          ],
        },
      },
    ],
  })
  const row = projection.files["tests/api/test_example.py"].rows[0]
  // ``::`` separates the class; the ``[id]`` suffix is the parametrized instance.
  assert.equal(row.className, "TestCreateUserDataDriven")
  assert.equal(row.func, "test_create_user_from_yaml")
  assert.equal(row.param, "create_user_0")
  assert.equal(row.title, "create")
})

test("dataFromV2 keeps data-root-relative files and group bindings", () => {
  const projection = dataFromV2({
    version: "v2",
    available: true,
    dataRoot: "test_data/test_cases",
    units: [
      {
        uri: "file:test_data/test_cases/users.yaml",
        version: "v1",
        payload: {
          groups: [
            {
              id: "test_data/test_cases/users.yaml#create",
              name: "create",
              source: { uri: "file:test_data/test_cases/users.yaml", format: "yaml" },
              columns: [{ name: "role" }],
              rowCount: 1,
              bindings: [
                {
                  testFile: "tests/api/test_user.py",
                  className: "TestUser",
                  testName: "test_create",
                  markerLine: 3,
                  params: ["role"],
                  fixtures: ["client"],
                },
              ],
            },
          ],
        },
      },
    ],
  })
  assert.equal(projection.meta.dataRoot, "test_data/test_cases")
  const group = projection.groups[0]
  assert.equal(group.file, "users.yaml")
  assert.equal(group.bindingsKnown, true)
  assert.equal(group.bindings[0].testName, "test_create")
  assert.deepEqual(group.bindings[0].params, ["role"])
  assert.deepEqual(group.bindings[0].fixtures, ["client"])
})

test("virtual data uri is preserved", () => {
  const projection = dataFromV2({
    version: "v1",
    available: true,
    units: [
      {
        uri: "virtual:db#users",
        version: "v1",
        payload: { groups: [{ id: "db#users", name: "users", rowCount: 0 }] },
      },
    ],
  })
  assert.equal(projection.fileOrder[0], "virtual:db#users")
})

test("gitFromV2 maps host status to repo facts and file lifecycles", () => {
  const projection = gitFromV2({
    available: true,
    root: "E:\\Code\\auto_test",
    branch: "main",
    head: "0123456789abcdef",
    upstream: "origin/main",
    ahead: 1,
    behind: 2,
    dirty: true,
    files: [
      { path: "tests/a.py", index: "M", worktree: ".", status: "staged" },
      { path: "tests/b.py", index: ".", worktree: "M", status: "modified" },
      { path: "tests/c.py", index: ".", worktree: "D", status: "modified" },
      { path: "new.py", index: "?", worktree: "?", status: "untracked" },
    ],
  })
  assert.equal(projection.repo.available, true)
  assert.equal(projection.repo.name, "auto_test")
  assert.equal(projection.repo.branch, "main")
  assert.equal(projection.repo.head?.short, "0123456")
  assert.equal(projection.repo.upstream, "origin/main")
  assert.equal(projection.repo.ahead, 1)
  assert.equal(projection.repo.behind, 2)
  assert.equal(projection.repo.dirty, true)
  assert.equal(projection.files["tests/a.py"].lifecycle, "staged")
  assert.equal(projection.files["tests/a.py"].staged, true)
  assert.equal(projection.files["tests/a.py"].status, "M.")
  // 删除只体现在行列里：宿主的标签仍是 modified。
  assert.equal(projection.files["tests/c.py"].lifecycle, "deleted")
  assert.equal(projection.files["tests/b.py"].lifecycle, "modified")
  assert.equal(projection.files["tests/b.py"].status, ".M")
  assert.equal(projection.files["new.py"].lifecycle, "untracked")
  assert.equal(projection.files["new.py"].tracked, false)
  assert.equal(projection.version, "git-4-main-0123456")
})

test("gitFromV2 maps repo-relative paths into the project root and flags truncation", () => {
  const projection = gitFromV2(
    {
      available: true,
      root: "E:\\Code\\auto_test",
      branch: "main",
      head: "0123456789abcdef",
      truncated: true,
      files: [
        { path: "engine/tests/a.py", index: ".", worktree: "M", status: "modified" },
        { path: ".gitignore", index: ".", worktree: "M", status: "modified" },
      ],
    },
    "E:\\Code\\auto_test\\engine"
  )
  // 项目根是仓库子目录：只保留项目内的文件，且 key 变成项目相对路径。
  assert.deepEqual(Object.keys(projection.files), ["tests/a.py"])
  assert.equal(projection.files["tests/a.py"].lifecycle, "modified")
  assert.equal(projection.truncated, true)
  assert.equal(projection.repo.truncated, true)
  assert.equal(projection.warnings.length, 1)
})

test("gitFromV2 reports a missing repository as an empty projection", () => {
  const projection = gitFromV2({ available: false, reason: "不是 Git 仓库" })
  assert.equal(projection.repo.available, false)
  assert.equal(projection.repo.error, "不是 Git 仓库")
  assert.deepEqual(projection.files, {})
  assert.equal(projection.version, "git-unavailable")
  assert.equal(projection.warnings.length, 0)
})
