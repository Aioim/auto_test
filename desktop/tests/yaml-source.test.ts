/**
 * YAML 源的工具函数：group 行范围、凭据遮罩、是否有明文凭据。
 *
 * 高亮已改由 CodeMirror 的语言包负责，这里不再有 tokenizer——也就不存在
 * 「token 拼回去和原文不一致」导致光标与字形错位的问题。
 *
 * 运行：`npm run test:catalog`。
 */

import assert from "node:assert/strict"
import test from "node:test"

import {
  findGroupRange,
  hasPlaintextSecrets,
  maskYamlSource,
} from "../src/features/catalog/lib/yaml-source.ts"

test("hasPlaintextSecrets only flags values that masking would rewrite", () => {
  assert.equal(
    hasPlaintextSecrets("create_user:\n  - username: demo\n  - desc: ok\n"),
    false
  )
  assert.equal(
    hasPlaintextSecrets('create_user:\n  - password: "p@ss"\n'),
    true
  )
  assert.equal(
    hasPlaintextSecrets(
      'create_user:\n  - request_data: { username: demo, token: "t" }\n'
    ),
    true
  )
  // 空值与注释不会被遮罩改写，编辑器也不该把它们当成必须显示原文的理由。
  assert.equal(hasPlaintextSecrets("create_user:\n  - password:\n"), false)
  assert.equal(hasPlaintextSecrets("# password: not-data\n"), false)
})

test("maskYamlSource masks quoted keys too", () => {
  // YAML 允许 `"password": x`。旧的裸词正则会整行放过，等于默认视图里
  // 摊开明文，而且 hasPlaintextSecrets 也说“没有凭据”，连眼睛按钮都不给。
  assert.equal(
    maskYamlSource('"password": hunter2\n', false),
    '"password": "••••••"\n'
  )
  assert.equal(
    maskYamlSource('- "token": abc\n', false),
    '- "token": "••••••"\n'
  )
  assert.equal(
    maskYamlSource('- request_data: { "api_key": x }\n', false),
    '- request_data: { "api_key": "••••••" }\n'
  )
  assert.equal(hasPlaintextSecrets('"password": hunter2\n'), true)
})

test("maskYamlSource masks block scalar bodies", () => {
  const source = "create_user:\n  - password: |\n      hunter2\n      second\n  - desc: ok\n"
  const masked = maskYamlSource(source, false)
  assert.equal(
    masked,
    'create_user:\n  - password: "••••••"\n      ••••••\n      ••••••\n  - desc: ok\n'
  )
  // 行数必须保持不变：只读视图的行号、findGroupRange 的高亮都建立在行号上。
  assert.equal(masked.split("\n").length, source.split("\n").length)
  assert.equal(hasPlaintextSecrets(source), true)
})

test("maskYamlSource keeps CRLF and non-secret block scalars intact", () => {
  const source = "password: |\r\n  hunter2\r\nnext: 1\r\n"
  assert.equal(maskYamlSource(source, false), 'password: "••••••"\r\n  ••••••\r\nnext: 1\r\n')
  assert.equal(
    maskYamlSource("desc: |\n  hello\n", false),
    "desc: |\n  hello\n"
  )
})

test("findGroupRange does not swallow the next group's header comment", () => {
  const source = "users:\n  - name: a\n# 订单组\norders:\n  - id: 1\n"
  assert.deepEqual(findGroupRange(source, "users"), { start: 1, end: 2 })
  assert.deepEqual(findGroupRange(source, "orders"), { start: 4, end: 5 })
})

test("findGroupRange keeps comments that belong to the group", () => {
  // 顶格注释后面不是下一个组（是参数行），仍然算组内容。
  const source = "users:\n# 用户列表\n  - name: a\norders:\n  - id: 1\n"
  assert.deepEqual(findGroupRange(source, "users"), { start: 1, end: 3 })
  // 文件末尾的注释没有「下一个组」，也保留。
  assert.deepEqual(findGroupRange("users:\n  - name: a\n# 说明\n", "users"), {
    start: 1,
    end: 3,
  })
})
