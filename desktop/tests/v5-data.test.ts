/**
 * V5 data browser helpers: binding nodeids, row search and group search.
 */

import assert from "node:assert/strict"
import test from "node:test"

import {
  bindingNodeId,
  dataCellText,
  dataGroupMatches,
  dataIssueLabel,
  dataRowsForQuery,
} from "../src/features/v5-data/lib/data.ts"

test("V5 data bindings build pytest nodeids", () => {
  assert.equal(
    bindingNodeId({
      testFile: "tests/test_login.py",
      className: "",
      testName: "test_ok",
      markerLine: 4,
      params: ["user"],
      fixtures: ["client"],
    }),
    "tests/test_login.py::test_ok"
  )
  assert.equal(
    bindingNodeId({
      testFile: "tests/test_login.py",
      className: "TestLogin",
      testName: "test_ok[a]",
      markerLine: 0,
      params: [],
      fixtures: [],
    }),
    "tests/test_login.py::TestLogin::test_ok[a]"
  )
  assert.equal(
    bindingNodeId({
      testFile: "",
      className: "",
      testName: "",
      markerLine: 0,
      params: [],
      fixtures: [],
    }),
    ""
  )
})

test("V5 data row and group search", () => {
  const rows = [
    ["alice", 3, true],
    ["bob", 10, false],
    [null, { nested: "x" }, "éclair"],
  ]
  assert.equal(dataRowsForQuery(rows, ""), rows)
  assert.equal(dataRowsForQuery(rows, "ALICE").length, 1)
  assert.equal(dataRowsForQuery(rows, "10").length, 1)
  assert.equal(dataRowsForQuery(rows, "nested").length, 1)
  assert.equal(dataRowsForQuery(rows, "no-match").length, 0)
  assert.equal(dataCellText(null), "")
  assert.equal(dataCellText(false), "false")
  assert.equal(dataCellText({ a: 1 }), '{"a":1}')

  const group = {
    id: "data/users.yaml#login",
    name: "login",
    source: { uri: "file:data/users.yaml", format: "yaml" },
    columns: [],
    rowCount: 2,
    labels: { env: "beta" },
    desc: "login accounts",
    form: "list",
    bindings: [],
    file: "data/users.yaml",
  }
  assert.equal(dataGroupMatches(group as never, "BETA"), true)
  assert.equal(dataGroupMatches(group as never, "login accounts"), true)
  assert.equal(dataGroupMatches(group as never, "missing"), false)
  assert.equal(dataGroupMatches(group as never, ""), true)
  assert.equal(dataIssueLabel("field-mismatch"), "字段不一致")
  assert.equal(dataIssueLabel("custom-code"), "custom-code")
})
