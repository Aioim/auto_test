/**
 * 「添加项目」表单的纯逻辑。
 *
 * 重点：三类路径都是多值、自动 id 一定能通过宿主的 `is_valid_root_id`、
 * 错误必须指回用户能改的那一行，原生选择器的绝对路径能安全折回项目相对路径。
 *
 * 运行：`npm run test:projects`。
 */

import assert from "node:assert/strict"
import test from "node:test"

import {
  addErrorsByField,
  addFormConfigured,
  addFormDrafts,
  addFormRoots,
  addPath,
  emptyAddForm,
  idFromPath,
  relativePathInRoot,
  removePath,
  rootIdFor,
  setPath,
  setPaths,
  validateAddForm,
  type AddProjectForm,
} from "../src/features/projects/lib/add-project-form.ts"
import {
  normalizeNativePath,
  sameProjectRoot,
} from "../src/features/projects/lib/project-view.ts"

const ROOT_ID_RE = /^[a-z][a-z0-9._-]{0,31}$/

function form(overrides: Partial<AddProjectForm> = {}): AddProjectForm {
  return { ...emptyAddForm(), ...overrides }
}

test("emptyAddForm starts with one empty row per path kind", () => {
  const value = emptyAddForm()

  assert.equal(value.root, "")
  assert.deepEqual(value.casePaths, [""])
  assert.deepEqual(value.dataPaths, [""])
  assert.deepEqual(value.codePaths, [""])
  assert.deepEqual(value.pagePaths, [""])
})

test("setPath only touches the addressed row", () => {
  const next = setPath(form({ codePaths: ["a", "b"] }), "codePath", 1, "c")

  assert.deepEqual(next.codePaths, ["a", "c"])
  assert.deepEqual(next.casePaths, [""])
})

test("addPath appends and removePath keeps one empty row", () => {
  const added = addPath(form(), "dataPath")
  assert.deepEqual(added.dataPaths, ["", ""])

  const removed = removePath(form({ dataPaths: ["qa/data"] }), "dataPath", 0)
  assert.deepEqual(removed.dataPaths, [""])
})

test("setPaths replaces a whole group and keeps one row when emptied", () => {
  const filled = setPaths(form(), "pagePath", ["pages", "qa/pages"])
  assert.deepEqual(filled.pagePaths, ["pages", "qa/pages"])

  const emptied = setPaths(filled, "pagePath", [])
  assert.deepEqual(emptied.pagePaths, [""])
})

test("idFromPath takes the last segment and makes it id-safe", () => {
  assert.equal(idFromPath("qa/tests"), "tests")
  assert.equal(idFromPath("qa/My Tests"), "my-tests")
  assert.equal(idFromPath("services/api/v2"), "v2")
  assert.equal(idFromPath("./qa//data/"), "data")
  // 数字开头与空路径没有可用的 id，交给 kind 的默认名。
  assert.equal(idFromPath("2fa"), null)
  assert.equal(idFromPath("."), null)
  assert.equal(idFromPath(""), null)
})

test("idFromPath caps long names at 32 chars", () => {
  const id = idFromPath("a/" + "x".repeat(64))

  assert.ok(id)
  assert.ok(id.length <= 32)
  assert.match(id, ROOT_ID_RE)
})

test("rootIdFor dedupes across kinds with numeric suffixes", () => {
  const taken = new Set<string>()

  const first = rootIdFor("testCase", "qa/tests", taken)
  taken.add(first)
  const second = rootIdFor("code", "services/tests", taken)
  taken.add(second)

  assert.equal(first, "tests")
  assert.equal(second, "tests-2")
  for (const id of [first, second]) assert.match(id, ROOT_ID_RE)
})

test("addFormRoots maps every row onto the right kind", () => {
  const roots = addFormRoots(
    form({
      root: "E:/qa/demo",
      casePaths: ["qa/api", "qa/e2e"],
      dataPaths: ["qa/data"],
      codePaths: ["services/api", "", "packages/sdk"],
    })
  )

  assert.deepEqual(
    roots.map((root) => [root.kind, root.path]),
    [
      ["testCase", "qa/api"],
      ["testCase", "qa/e2e"],
      ["testData", "qa/data"],
      ["code", "services/api"],
      ["code", "packages/sdk"],
    ]
  )
  for (const root of roots) assert.match(root.id, ROOT_ID_RE)
  assert.equal(new Set(roots.map((root) => root.id)).size, roots.length)
})

test("addFormRoots saves Page directories as code roots", () => {
  const roots = addFormRoots(
    form({
      root: "E:/qa/demo",
      codePaths: ["src"],
      pagePaths: ["pages", "qa/pages"],
    })
  )

  assert.deepEqual(
    roots.map((root) => [root.kind, root.path]),
    [
      ["code", "src"],
      ["code", "pages"],
      ["code", "qa/pages"],
    ]
  )
  assert.deepEqual(
    roots.map((root) => root.id),
    ["src", "pages", "pages-2"]
  )
})

test("addFormRoots normalises pasted paths and ignores blank rows", () => {
  const roots = addFormRoots(
    form({
      casePaths: [".\\qa\\tests\\", "  "],
      dataPaths: [""],
      codePaths: ["  "],
    })
  )

  assert.deepEqual(roots, [{ id: "tests", kind: "testCase", path: "qa/tests" }])
})

test("addFormDrafts keys stay stable per kind and row", () => {
  const drafts = addFormDrafts(
    form({ casePaths: ["tests", "e2e"], codePaths: ["", "lib"] })
  )

  assert.deepEqual(
    drafts.map((draft) => draft.key),
    ["add-casePath-0", "add-casePath-1", "add-codePath-1"]
  )
})

test("validateAddForm requires an absolute project root", () => {
  assert.deepEqual(
    validateAddForm(form()).map((error) => error.field),
    ["root"]
  )

  const relative = validateAddForm(form({ root: "qa/demo" }))
  assert.equal(relative.length, 1)
  assert.match(relative[0].message, /绝对路径/)

  for (const root of ["E:/qa/demo", "e:\\qa\\demo", "/home/me/demo"]) {
    assert.deepEqual(validateAddForm(form({ root })), [], root)
  }
})

test("validateAddForm reuses the project-relative path rules", () => {
  const absoluteCase = validateAddForm(
    form({ root: "E:/qa/demo", casePaths: ["E:/qa/tests"] })
  )
  assert.equal(absoluteCase[0].field, "casePath")
  assert.equal(absoluteCase[0].index, 0)
  assert.match(absoluteCase[0].message, /项目相对路径/)

  const dotDot = validateAddForm(
    form({ root: "E:/qa/demo", dataPaths: ["qa/../data"] })
  )
  assert.equal(dotDot[0].field, "dataPath")
  assert.match(dotDot[0].message, /\.\./)

  const absolutePage = validateAddForm(
    form({ root: "E:/qa/demo", pagePaths: ["E:/qa/pages"] })
  )
  assert.equal(absolutePage[0].field, "pagePath")
  assert.equal(absolutePage[0].index, 0)
  assert.match(absolutePage[0].message, /项目相对路径/)
})

test("validateAddForm flags a duplicate inside one kind only", () => {
  const errors = validateAddForm(
    form({
      root: "E:/qa/demo",
      casePaths: ["qa/tests", "qa/tests", "qa/e2e"],
      dataPaths: ["qa/tests"],
    })
  )

  assert.equal(errors.length, 1)
  assert.equal(errors[0].field, "casePath")
  assert.equal(errors[0].index, 1)
  assert.match(errors[0].message, /第 1 条/)
})

test("validateAddForm flags a path repeated across code and Page roots", () => {
  const errors = validateAddForm(
    form({
      root: "E:/qa/demo",
      codePaths: ["pages"],
      pagePaths: ["pages"],
    })
  )

  assert.equal(errors.length, 1)
  assert.equal(errors[0].field, "pagePath")
  assert.equal(errors[0].index, 0)
  assert.match(errors[0].message, /代码路径/)
})

test("validateAddForm accepts a multi-root business layout", () => {
  const errors = validateAddForm(
    form({
      root: "E:/qa/demo",
      casePaths: ["qa/api", "qa/e2e", "qa/unit"],
      dataPaths: ["qa/data/cases", "qa/data/visual"],
      codePaths: ["services/api", "packages/sdk"],
    })
  )

  assert.deepEqual(errors, [])
})

test("addFormConfigured is false only when nothing would be saved", () => {
  assert.equal(addFormConfigured(form()), false)
  assert.equal(addFormConfigured(form({ root: "E:/qa/demo" })), false)
  assert.equal(addFormConfigured(form({ casePaths: ["tests"] })), true)
  assert.equal(addFormConfigured(form({ pagePaths: ["pages"] })), true)
})

test("addErrorsByField routes errors to their rows", () => {
  const byField = addErrorsByField(
    validateAddForm(
      form({
        root: "qa/demo",
        casePaths: ["E:/qa/tests"],
        dataPaths: ["qa/data", "qa/data"],
      })
    )
  )

  assert.match(byField.root ?? "", /绝对路径/)
  assert.match(byField.casePaths[0] ?? "", /项目相对路径/)
  assert.match(byField.dataPaths[1] ?? "", /重复/)
  assert.equal(byField.dataPaths[0], undefined)
  assert.equal(byField.codePaths[0], undefined)
  assert.equal(byField.pagePaths[0], undefined)
})

test("relativePathInRoot folds the native picker result back", () => {
  assert.equal(relativePathInRoot("E:/qa/demo", "E:/qa/demo"), ".")
  assert.equal(relativePathInRoot("E:/qa/demo/", "E:\\qa\\demo\\qa\\tests"), "qa/tests")
  // 盘符大小写不敏感，但保留用户实际路径的大小写。
  assert.equal(relativePathInRoot("e:/qa/demo", "E:/qa/Demo/qa/Tests"), "qa/Tests")
  assert.equal(relativePathInRoot("/home/me/demo", "/home/me/demo/tests"), "tests")
})

test("relativePathInRoot rejects directories outside the root", () => {
  assert.equal(relativePathInRoot("E:/qa/demo", "E:/qa/demo2/tests"), null)
  assert.equal(relativePathInRoot("E:/qa/demo", "E:/other/tests"), null)
  assert.equal(relativePathInRoot("", "E:/qa/demo"), null)
})

test("normalizeNativePath drops the Windows verbatim prefix", () => {
  assert.equal(normalizeNativePath("\\\\?\\E:\\qa\\demo"), "E:\\qa\\demo")
  assert.equal(normalizeNativePath("\\\\?\\UNC\\server\\share\\qa"), "\\\\server\\share\\qa")
  assert.equal(normalizeNativePath("E:\\qa\\demo"), "E:\\qa\\demo")
  assert.equal(normalizeNativePath("/home/me/demo"), "/home/me/demo")
})

test("sameProjectRoot ignores verbatim prefixes and Windows case", () => {
  assert.equal(sameProjectRoot("\\\\?\\E:\\Code\\engine_bak", "E:\\Code\\engine_bak"), true)
  assert.equal(sameProjectRoot("e:/code/engine_bak/", "E:\\Code\\engine_bak"), true)
  assert.equal(sameProjectRoot("E:\\Code\\engine_bak", "E:\\Code\\engine_bak2"), false)
  assert.equal(sameProjectRoot("/home/me/demo", "/home/me/demo/"), true)
  assert.equal(sameProjectRoot(null, "E:\\Code\\engine_bak"), false)
})
