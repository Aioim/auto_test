/**
 * 编辑器配置里的纯函数：按文件猜缩进单位。
 *
 * Tab 语义现在由 CodeMirror 的 `indentUnit` facet 提供，但「一级缩进是多少」
 * 仍要按文件判断：YAML 常见 2 空格，Python 常见 4 空格，直接写死 4 会把
 * 2 空格缩进的 YAML 越缩越乱。
 *
 * 运行：`npm run test:editing`。
 */

import assert from "node:assert/strict"
import test from "node:test"

import { detectIndentUnit } from "../src/features/editing/lib/editor-setup.ts"

test("uses the smallest positive indentation", () => {
  assert.equal(detectIndentUnit("a:\n  b: 1\n    c: 2\n"), "  ")
  assert.equal(detectIndentUnit("def f():\n    return 1\n"), "    ")
})

test("falls back to four spaces for flat or empty files", () => {
  assert.equal(detectIndentUnit(""), "    ")
  assert.equal(detectIndentUnit("a: 1\nb: 2\n"), "    ")
})

test("prefers tabs when the file is tab-indented", () => {
  assert.equal(detectIndentUnit("a:\n\tb: 1\n\t\tc: 2\n"), "\t")
})

test("ignores CRLF carriage returns and blank lines", () => {
  assert.equal(detectIndentUnit("a:\r\n  b: 1\r\n\r\n  c: 2\r\n"), "  ")
})
