import type { RunIndex } from "../types"

/**
 * 运行账本尚未读取时的占位索引。
 *
 * 只用于 `runs === null` 的加载态；真实的空账本由 sidecar 返回（它带
 * `kind: "ledger"` 与自己的说明），这里不得伪造 v1 的 Allure 目录。
 */
export const EMPTY_RUN_INDEX: RunIndex = {
  generatedAt: "",
  source: {
    kind: "ledger",
    dir: "",
    resultFiles: 0,
    containerFiles: 0,
    results: 0,
    runs: 0,
    gapSeconds: 600,
    maxRuns: 50,
  },
  repo: { branch: null, commit: null, generatedAt: null },
  runs: [],
  notes: [],
}
