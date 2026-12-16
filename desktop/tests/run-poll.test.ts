/**
 * Run-status polling policy (no React/DOM).
 *
 * 运行：`npm run test:runs`。
 */

import assert from "node:assert/strict"
import test from "node:test"

import {
  POLL_MS,
  isTerminalPollFailure,
  pollRetryDelay,
} from "../src/features/runs/lib/run-poll.ts"

test("status-read retries back off and then stay capped", () => {
  assert.equal(pollRetryDelay(1), POLL_MS)
  assert.equal(pollRetryDelay(2), POLL_MS * 2)
  assert.equal(pollRetryDelay(3), POLL_MS * 4)
  assert.equal(pollRetryDelay(4), POLL_MS * 8)
  assert.equal(pollRetryDelay(5), 10_000)
  assert.equal(pollRetryDelay(20), 10_000)
})

test("only a missing run stops polling immediately", () => {
  assert.equal(isTerminalPollFailure("E_RUN_NOT_FOUND"), true)
  assert.equal(isTerminalPollFailure("E_NO_PROVIDER"), false)
  assert.equal(isTerminalPollFailure("E_UNKNOWN"), false)
})
