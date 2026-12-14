/** 新建用例表单的纯逻辑测试（不渲染组件）。 */

import assert from "node:assert/strict"
import test from "node:test"

import type { CreateTemplate } from "../src/features/editing/client.ts"
import {
  defaultRoot,
  fieldLabel,
  initialValues,
  missingRequired,
  previewTarget,
} from "../src/features/cases/lib/create-form.ts"

function template(overrides: Partial<CreateTemplate> = {}): CreateTemplate {
  return {
    id: "pytest-case",
    name: "pytest 用例",
    template: "templates/case.py.tmpl",
    target: "tests/{module}/test_{name}.py",
    rootKind: "testCase",
    roots: [{ id: "cases", path: "tests", writable: true }],
    fields: [
      { name: "module", type: "string", required: true },
      {
        name: "name",
        type: "string",
        required: true,
        label: "用例名",
        help: "用于文件名和函数名",
      },
      { name: "title", type: "string", required: false, default: "未命名" },
    ],
    ...overrides,
  }
}

test("initialValues pre-fills defaults only", () => {
  assert.deepEqual(initialValues(template()), {
    module: "",
    name: "",
    title: "未命名",
  })
})

test("missingRequired follows the declaration order", () => {
  assert.deepEqual(missingRequired(template(), { module: "", name: " " }), [
    "module",
    "name",
  ])
  assert.deepEqual(missingRequired(template(), { module: "api", name: "add" }), [])
})

test("previewTarget substitutes values and keeps pending placeholders", () => {
  assert.equal(
    previewTarget(template(), { module: "api", name: "" }),
    "tests/api/test_{name}.py"
  )
  assert.equal(
    previewTarget(template(), { module: "api", name: "add_user" }),
    "tests/api/test_add_user.py"
  )
})

test("defaultRoot only picks a unique writable root", () => {
  assert.equal(defaultRoot(template()), "cases")
  assert.equal(
    defaultRoot(
      template({
        roots: [
          { id: "cases", path: "tests", writable: true },
          { id: "more", path: "tests2", writable: true },
        ],
      })
    ),
    null
  )
  assert.equal(
    defaultRoot(
      template({ roots: [{ id: "cases", path: "tests", writable: false }] })
    ),
    null
  )
})

test("fieldLabel prefers the manifest label and falls back to the field name", () => {
  const caseTemplate = template()
  assert.equal(fieldLabel(caseTemplate.fields[1]), "用例名")
  assert.equal(fieldLabel(caseTemplate.fields[0]), "module")
})
