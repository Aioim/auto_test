/**
 * 选中数据组的跟随规则。
 *
 * 覆盖 YAML 面板编辑时最容易撞上的两种投影变化：改 group 名（id 变了）
 * 和整份文件暂时解析失败（文件从投影消失）。
 */

import assert from "node:assert/strict"
import test from "node:test"

import { resolveActiveGroup } from "../src/features/catalog/lib/active-group.ts"
import type { DataGroup } from "../src/features/catalog/types.ts"

function group(file: string, name: string, position: number): DataGroup {
  return {
    id: `${file}#${name}`,
    file,
    path: `test_data/${file}`,
    group: name,
    position,
  } as DataGroup
}

const USERS = group("users.yaml", "create", 1)
const ORDERS = group("orders.yaml", "checkout", 1)
const MEMORY = { id: USERS.id, group: USERS }

test("uses the group the id points at", () => {
  assert.equal(
    resolveActiveGroup([USERS, ORDERS], USERS.id, MEMORY, ORDERS).id,
    USERS.id
  )
})

test("follows a renamed group in the same file and position", () => {
  const renamed = group("users.yaml", "create_user", 1)
  assert.equal(
    resolveActiveGroup([renamed, ORDERS], USERS.id, MEMORY, ORDERS).id,
    renamed.id
  )
})

test("keeps following across repeated renames", () => {
  // activeId 一直停在最初的 id，但记忆里的对象已经换过一次：第二次改名
  // 仍然要跟得上，否则编辑中的面板会被踢到别的文件。
  const once = group("users.yaml", "create_user", 1)
  const twice = group("users.yaml", "create_account", 1)
  const afterFirst = resolveActiveGroup([once, ORDERS], USERS.id, MEMORY, ORDERS)
  const afterSecond = resolveActiveGroup(
    [twice, ORDERS],
    USERS.id,
    { id: USERS.id, group: afterFirst },
    ORDERS
  )
  assert.equal(afterSecond.id, twice.id)
})

test("keeps the last group when its file drops out of the projection", () => {
  // 例如刚写坏的 YAML 解析失败：整份文件不再有 group。退回列表首条会把
  // 正在编辑的 YAML 面板换到别的文件、卸载编辑器，用户就没法修回来了。
  assert.equal(
    resolveActiveGroup([ORDERS], USERS.id, MEMORY, ORDERS).id,
    USERS.id
  )
})

test("falls back when the file still has groups but this one is gone", () => {
  const other = group("users.yaml", "list", 2)
  assert.equal(
    resolveActiveGroup([other, ORDERS], USERS.id, MEMORY, ORDERS).id,
    ORDERS.id
  )
})

test("never resurrects a group after the selection was cleared", () => {
  assert.equal(resolveActiveGroup([ORDERS], null, MEMORY, ORDERS).id, ORDERS.id)
  assert.equal(resolveActiveGroup([], null, MEMORY, null), null)
})

test("does not follow when the memory belongs to a different id", () => {
  // 例如刚刷新后 activeId 还停在旧组、页面已经换了选中对象：不能凭 last 复活。
  const renamed = group("users.yaml", "create_user", 1)
  assert.equal(
    resolveActiveGroup(
      [renamed],
      "elsewhere.yaml#x",
      MEMORY,
      renamed
    ).id,
    renamed.id
  )
})
